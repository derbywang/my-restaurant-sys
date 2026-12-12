"""Tax Inclusive price mode (docs/design/tax-inclusive-mode.md): the prices of the menu are the prices the guest pays.

The calculation tests work on invoices in memory and write nothing. The flow tests (receipt, return, merge, the setting
itself) write data: run them on a trial site first (scripts/trial_run.sh).
"""

import random
from unittest import mock

import frappe

from ury.overrides.pos_invoice import TAX_EXCLUSIVE, TAX_INCLUSIVE, is_inclusive, price_mode_of
from ury.setup.test_site import (
	ABBR,
	ALCOHOL_ITEM,
	CASHIER,
	CUSTOMER,
	FOOD_ITEM,
	POS_PROFILE,
	PRICE_LIST,
	RESTAURANT,
	TABLES,
	URYFlowTestCase,
	also_with_remove_items_on,
	URYTestCase,
	open_pos,
	pay_order,
	place_order,
	print_bill,
)

TEMPLATE = f"消費税（日本） - {ABBR}"
SIX = (5000, 4800, 1000, 700, 3300, 8800)
PRICE_POOL = (5000, 4800, 1000, 700, 3300, 8800, 2100, 12000, 500, 3800, 9800, 6500)


def make(rates, mode, quantities=None, discount=None, untaxed=()):
	"""An invoice in memory with one line per rate (the price of the menu), calculated in `mode`. `untaxed`: positions of
	the lines that are not taxed (an item tax rate of 0)."""
	profile = frappe.get_doc("POS Profile", POS_PROFILE)
	template = frappe.get_doc("Sales Taxes and Charges Template", TEMPLATE)
	doc = frappe.new_doc("POS Invoice")
	doc.company, doc.currency, doc.conversion_rate = profile.company, "JPY", 1
	doc.selling_price_list, doc.price_list_currency, doc.plc_conversion_rate = profile.selling_price_list, "JPY", 1
	doc.pos_profile, doc.apply_discount_on, doc.taxes_and_charges = POS_PROFILE, "Net Total", TEMPLATE
	if discount:
		doc.additional_discount_percentage = discount
	for row in template.taxes:
		doc.append("taxes", {k: row.get(k) for k in ("charge_type", "account_head", "description", "rate", "included_in_print_rate", "cost_center")})
	ten = template.taxes[0].account_head
	for position, rate in enumerate(rates):
		doc.append(
			"items",
			{
				"item_code": "X",
				"item_name": "X",
				"qty": quantities[position] if quantities else 1,
				"rate": rate,
				"price_list_rate": rate,
				"uom": "Nos",
				"conversion_factor": 1,
				"item_tax_rate": '{"%s": 0}' % ten if position in untaxed else "",
			},
		)
	with mock.patch("ury.overrides.pos_invoice.price_mode_of", return_value=mode), mock.patch(
		# ERPNext fills item_tax_rate from the item tax template; the lines here have none, so keep what is set above
		"ury.overrides.pos_invoice.URYTaxesAndTotals.update_item_tax_map", lambda self: None
	):
		doc.calculate_taxes_and_totals()
	return doc


def tax_of(doc):
	return sum(row.tax_amount for row in doc.taxes)


class TestCalculation(URYTestCase):
	"""Both modes, the same invoices; nothing is written."""

	def test_single_items_tax_inclusive(self):
		# the total is the price; the tax in it is cut once (price x 10 / 110, down); the net amount is the rest
		expected = {5000: 454, 4800: 436, 1000: 90, 700: 63, 3300: 300, 8800: 800}
		for price, tax in expected.items():
			doc = make([price], TAX_INCLUSIVE)
			self.assertEqual((doc.grand_total, doc.rounded_total), (price, price), price)
			self.assertEqual((tax_of(doc), doc.net_total), (tax, price - tax), price)
			self.assertEqual(doc.items[0].net_amount, price - tax)

	def test_single_items_tax_exclusive_are_what_they_were(self):
		# the same numbers as tax-exclusive prices: the tax is added, cut down (current behaviour)
		expected = {5000: 500, 4800: 480, 1000: 100, 700: 70, 3300: 330, 8800: 880}
		for price, tax in expected.items():
			doc = make([price], TAX_EXCLUSIVE)
			self.assertEqual((doc.net_total, tax_of(doc), doc.grand_total), (price, tax, price + tax), price)
		self.assertEqual(make([4545], TAX_EXCLUSIVE).grand_total, 4999)  # the yen the inclusive mode no longer loses

	def test_three_hundred_mixed_bills(self):
		rng = random.Random(7)
		for _ in range(300):
			prices = [rng.choice(PRICE_POOL) for _ in range(rng.randint(3, 10))]
			quantities = [rng.randint(1, 3) for _ in prices]
			total = sum(p * q for p, q in zip(prices, quantities))
			doc = make(prices, TAX_INCLUSIVE, quantities)
			self.assertEqual(doc.grand_total, total)
			self.assertEqual(tax_of(doc), total * 10 // 110)  # once for the bill, cut down
			self.assertEqual(doc.net_total + tax_of(doc), doc.grand_total)  # always adds up
			self.assertEqual(sum(row.net_amount for row in doc.items), doc.net_total)  # the lines too
			self.assertTrue(all(row.net_amount > 0 for row in doc.items))

	def test_the_modes_do_not_affect_each_other(self):
		prices = [5000, 1000, 700, 3300]
		before = make(prices, TAX_EXCLUSIVE)
		for _ in range(3):
			make(prices, TAX_INCLUSIVE)
			after = make(prices, TAX_EXCLUSIVE)
			self.assertEqual((after.net_total, tax_of(after), after.grand_total), (before.net_total, tax_of(before), before.grand_total))
			self.assertFalse(is_inclusive(after))
		self.assertTrue(is_inclusive(make(prices, TAX_INCLUSIVE)))

	def test_discount(self):
		# 10% off the price the guest sees; the tax is cut once from what is left
		expected = {5000: 4500, 4800: 4320, 1000: 900, 700: 630, 3300: 2970}
		for price, total in expected.items():
			doc = make([price], TAX_INCLUSIVE, discount=10)
			self.assertEqual(doc.grand_total, total, price)
			self.assertEqual(doc.net_total + tax_of(doc), total, price)
			self.assertEqual(tax_of(doc), total * 10 // 110, price)

	def test_a_discount_is_cut_down_to_the_yen(self):
		doc = make([333], TAX_INCLUSIVE, discount=10)  # 299.7
		self.assertEqual(doc.grand_total, 299)
		self.assertEqual((tax_of(doc), doc.net_total), (27, 272))
		self.assertEqual(doc.net_total + tax_of(doc), doc.grand_total)

	def test_service_charge_as_an_item_taxable(self):
		# a 5% service charge entered as 1-yen items: 5,000 + 250 x 1 yen
		doc = make([5000, 1], TAX_INCLUSIVE, [1, 250])
		self.assertEqual((doc.grand_total, tax_of(doc), doc.net_total), (5250, 477, 4773))

	def test_service_charge_as_an_item_not_taxed(self):
		doc = make([5000, 1], TAX_INCLUSIVE, [1, 250], untaxed=(1,))
		self.assertEqual(doc.grand_total, 5250)
		self.assertEqual(tax_of(doc), 454)  # the tax of the 5,000 only
		self.assertEqual(doc.net_total, 5250 - 454)
		self.assertEqual(doc.items[1].net_amount, 250)

	def test_return_of_the_whole_and_a_part(self):
		doc = make([5000, 4800], TAX_INCLUSIVE, [-1, -1])
		doc.is_return = 1
		with mock.patch("ury.overrides.pos_invoice.price_mode_of", return_value=TAX_INCLUSIVE):
			doc.calculate_taxes_and_totals()
		self.assertEqual(doc.grand_total, -9800)
		self.assertEqual(tax_of(doc), -(9800 * 10 // 110))
		self.assertEqual(doc.net_total, -9800 - tax_of(doc))


class TestInTheShop(URYFlowTestCase):
	"""The setting of the restaurant and the flows that write data (trial site first)."""

	remove_items = 0

	def setUp(self):
		super().setUp()
		prices = frappe.get_all(
			"Item Price",
			filters={"price_list": PRICE_LIST, "item_code": ("in", (FOOD_ITEM, ALCOHOL_ITEM))},
			fields=["name", "item_code", "price_list_rate"],
		)
		self.addCleanup(self._restore, prices, frappe.db.get_value("URY Restaurant", RESTAURANT, "price_mode"))
		for price in prices:
			frappe.db.set_value("Item Price", price.name, "price_list_rate", 5000 if price.item_code == FOOD_ITEM else 1000)
		self._mode(TAX_INCLUSIVE)
		self.opening = open_pos(CASHIER)

	def _mode(self, mode):
		frappe.db.set_value("URY Restaurant", RESTAURANT, "price_mode", mode)
		frappe.db.commit()
		frappe.clear_document_cache("URY Restaurant", RESTAURANT)
		frappe.clear_cache()

	def _restore(self, prices, mode):
		for price in prices:
			frappe.db.set_value("Item Price", price.name, "price_list_rate", price.price_list_rate)
		self._mode(mode or TAX_EXCLUSIVE)

	def test_the_setting_decides(self):
		doc = frappe.get_doc({"doctype": "POS Invoice", "restaurant": RESTAURANT})
		self.assertEqual(price_mode_of(doc), TAX_INCLUSIVE)
		self._mode(TAX_EXCLUSIVE)
		self.assertEqual(price_mode_of(doc), TAX_EXCLUSIVE)
		self.assertEqual(price_mode_of(frappe.get_doc({"doctype": "POS Invoice"})), TAX_EXCLUSIVE)

	def test_menu_price_shown_to_the_guest(self):
		from ury.ury.api.order_totals import prices_incl_tax

		self.assertEqual(prices_incl_tax([FOOD_ITEM], POS_PROFILE, "Dine In")[FOOD_ITEM], 5000)
		self._mode(TAX_EXCLUSIVE)
		self.assertEqual(prices_incl_tax([FOOD_ITEM], POS_PROFILE, "Dine In")[FOOD_ITEM], 5500)

	def test_bill_and_receipt(self):
		from ury.ury.api.test_receipt import render, text

		order = place_order(CASHIER, [(FOOD_ITEM, 1), (ALCOHOL_ITEM, 1)], table=TABLES[0], customer=CUSTOMER)
		doc = frappe.get_doc("POS Invoice", order)
		self.assertEqual((doc.grand_total, tax_of(doc), doc.net_total), (6000, 545, 5455))
		out = text(render(order))
		self.assertIn("小計（税込）", out)
		self.assertIn("¥6,000", out)
		self.assertIn("（内）消費税等 10%", out)
		self.assertIn("¥545", out)
		self.assertNotIn("割引", out)
		self.assertNotIn("税抜", out)
		paid = pay_order(order)
		self.assertEqual(paid.grand_total, 6000)
		self.assertIn("領収書", text(render(order)))

	def test_a_merged_bill_before_payment(self):
		from ury.ury.api.test_receipt import render, text
		from ury.ury_pos.api import merge_bills

		first = place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[0], customer=CUSTOMER)
		second = place_order(CASHIER, [(ALCOHOL_ITEM, 1)], table=TABLES[1], customer=CUSTOMER)
		made = frappe.db.get_value("POS Invoice", first, "creation")
		frappe.db.set_value("POS Invoice", second, "creation", frappe.utils.add_to_date(made, seconds=1), update_modified=False)
		frappe.set_user(CASHIER)
		try:
			merge_bills(first, second)
		finally:
			frappe.set_user("Administrator")
		out = text(render(first))
		self.assertIn("合計（税込） | ¥6,000", out)  # not 5,999
		self.assertIn("¥545", out)  # the tax of 6,000, cut once: 545, not 454 + 90

	def test_return_of_a_paid_bill(self):
		from ury.overrides.test_return_tax import ReturnTaxCase

		case = ReturnTaxCase("sale")
		original = pay_order(place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[0], customer=CUSTOMER))
		ret = case.submit_return(original.name)
		self.assertEqual((ret.grand_total, tax_of(ret)), (-5000, -tax_of(original)))

	# --- returns: the sale is cancelled exactly, by the whole, by a part, and by parts that add up to the whole -------------

	def _sale_and_helper(self):
		from ury.overrides.test_return_tax import ReturnTaxCase

		original = pay_order(place_order(CASHIER, [(FOOD_ITEM, 1), (ALCOHOL_ITEM, 1)], table=TABLES[0], customer=CUSTOMER))
		self.assertEqual((original.grand_total, tax_of(original)), (6000, 545))
		return original, ReturnTaxCase("sale")

	def test_return_of_the_whole_is_saved_against_the_sale(self):
		original, case = self._sale_and_helper()
		ret = case.submit_return(original.name)
		self.assertEqual(ret.return_against, original.name)
		self.assertEqual((ret.grand_total, tax_of(ret), ret.net_total), (-6000, -545, -(6000 - 545)))
		self.assertEqual([(row.mode_of_payment, row.amount) for row in ret.payments], [("Cash", -6000)])
		self.assertTrue(ret.posting_date)
		self.assertEqual(ret.docstatus, 1)

	def test_return_of_a_part(self):
		original, case = self._sale_and_helper()
		ret = case.submit_return(original.name, {FOOD_ITEM: 1})
		self.assertEqual(ret.return_against, original.name)
		self.assertEqual((ret.grand_total, tax_of(ret)), (-5000, -454))
		self.assertEqual(ret.net_total, -5000 + 454)

	def test_a_second_return_of_the_same_sale_is_refused(self):
		# URY allows one return per sale (hooks/ury_pos_invoice_return.py), so there are no returns that add up
		original, case = self._sale_and_helper()
		case.submit_return(original.name, {ALCOHOL_ITEM: 1})
		with self.assertRaises(frappe.ValidationError):
			case.submit_return(original.name, {FOOD_ITEM: 1})

	# --- discount switched off ---------------------------------------------------------------------------------------------

	def test_a_discount_is_refused_when_the_profile_has_it_switched_off(self):
		fields = ("custom_enable_discount", "allow_discount_change")
		before = frappe.db.get_value("POS Profile", POS_PROFILE, fields, as_dict=True)
		self.addCleanup(self._profile, before)
		self._profile({"custom_enable_discount": 0, "allow_discount_change": 0})
		order = place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[0], customer=CUSTOMER)
		with self.assertRaises(Exception):
			pay_order(order, discount=10)
		self.assertEqual(frappe.db.get_value("POS Invoice", order, "docstatus"), 0)

	def _profile(self, values):
		for key, value in values.items():
			frappe.db.set_value("POS Profile", POS_PROFILE, key, value)
		frappe.db.commit()
		frappe.clear_document_cache("POS Profile", POS_PROFILE)
		frappe.clear_cache(doctype="POS Profile")

	# --- the price mode cannot be switched while there are open orders -----------------------------------------------------

	def test_the_price_mode_is_not_changed_while_an_order_is_open(self):
		place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[0], customer=CUSTOMER)
		doc = frappe.get_doc("URY Restaurant", RESTAURANT)
		doc.price_mode = TAX_EXCLUSIVE
		with self.assertRaises(frappe.ValidationError):
			doc.save(ignore_permissions=True)
		self.assertEqual(frappe.db.get_value("URY Restaurant", RESTAURANT, "price_mode"), TAX_INCLUSIVE)

	def test_the_price_mode_is_changed_when_nothing_is_open(self):
		reset = frappe.db.get_all("POS Invoice", filters={"restaurant": RESTAURANT, "docstatus": 0})
		self.assertEqual(reset, [])  # URYFlowTestCase starts clean
		doc = frappe.get_doc("URY Restaurant", RESTAURANT)
		doc.price_mode = TAX_EXCLUSIVE
		doc.save(ignore_permissions=True)
		self.assertEqual(frappe.db.get_value("URY Restaurant", RESTAURANT, "price_mode"), TAX_EXCLUSIVE)
		doc.reload()
		doc.price_mode = TAX_INCLUSIVE
		doc.save(ignore_permissions=True)

	def test_saving_the_restaurant_without_changing_the_mode_is_not_blocked(self):
		place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[0], customer=CUSTOMER)
		doc = frappe.get_doc("URY Restaurant", RESTAURANT)
		doc.save(ignore_permissions=True)


also_with_remove_items_on(globals())
