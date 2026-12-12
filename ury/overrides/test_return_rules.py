"""The rules of a return of a POS Invoice (ury/ury/hooks/ury_pos_invoice_return.py): once for each bill, and compared with
that one original.

These tests write data (orders, payments, returns, a closing): run them on a trial site first (scripts/trial_run.sh).
"""

import json
import unittest

import frappe

from ury.overrides.test_return_tax import EIGHT, PRICE, TEN, ReturnTaxCase, tax_by_account
from ury.setup.test_site import (
	ALCOHOL_ITEM,
	CASHIER,
	CUSTOMER,
	FOOD_ITEM,
	POS_PROFILE,
	TABLES,
	also_with_remove_items_on,
	as_user,
	open_pos,
	pay_order,
	place_order,
	print_bill,
	reset_transactions,
)
from ury.ury.hooks import ury_pos_invoice_return as rules

ONCE = "only once"
NOT_A_ROW = "not a row of the original"
# the words of ERPNext's own check, which comes first for some rows
NOT_OF_THIS_INVOICE = "does not exist in"
PRICE_OF_ORIGINAL = "unit and the price"
TOO_MANY = "more is returned than was sold"
DISCOUNT = "discount must be that of the original"


class ReturnRuleCase(ReturnTaxCase):
	def refund(self, ret):
		"""The payment of the return is set to its total."""
		ret.calculate_taxes_and_totals()
		ret.set("payments", [])
		amount = ret.rounded_total or ret.grand_total
		ret.append("payments", {"mode_of_payment": "Cash", "amount": amount})
		ret.paid_amount = ret.base_paid_amount = amount
		return ret

	def save_and_submit(self, ret):
		with as_user(CASHIER):
			ret.flags.ignore_permissions = True
			ret.insert(ignore_permissions=True)
			ret.submit()
		frappe.db.commit()
		ret.reload()
		return ret

	def assert_refused(self, ret, words):
		with self.assertRaises(frappe.ValidationError) as caught:
			self.save_and_submit(ret)
		self.assertIn(words, str(caught.exception))
		frappe.db.rollback()
		self.assertFalse(frappe.db.exists("POS Invoice", {"return_against": ret.return_against or "-", "docstatus": 1, "name": ret.name or "-"}))

	def changed(self, original, change, quantities=None):
		ret = self.build_return(original.name, quantities)
		change(ret)
		return self.refund(ret)


class TestOnceForEachBill(ReturnRuleCase):
	def test_a_bill_is_returned_once(self):
		original = self.sale([(FOOD_ITEM, 3)])
		self.submit_return(original.name, {FOOD_ITEM: 1})
		self.assert_refused(self.refund(self.build_return(original.name, {FOOD_ITEM: 1})), ONCE)

	def test_once_also_applies_when_a_draft_is_submitted(self):
		original = self.sale([(FOOD_ITEM, 2)])
		draft = self.refund(self.build_return(original.name, {FOOD_ITEM: 1}))
		with as_user(CASHIER):
			draft.flags.ignore_permissions = True
			draft.insert(ignore_permissions=True)
		frappe.db.commit()
		self.submit_return(original.name, {FOOD_ITEM: 1})
		with self.assertRaises(frappe.ValidationError) as caught, as_user(CASHIER):
			draft = frappe.get_doc("POS Invoice", draft.name)
			draft.flags.ignore_permissions = True
			draft.submit()
		self.assertIn(ONCE, str(caught.exception))
		frappe.db.rollback()

	def test_a_cancelled_return_does_not_count(self):
		original = self.sale([(FOOD_ITEM, 2)])
		wrong = self.submit_return(original.name, {FOOD_ITEM: 1})
		wrong.cancel()
		frappe.db.commit()
		again = self.submit_return(original.name)
		self.assertEqual((again.docstatus, again.grand_total), (1, -original.grand_total))


class TestWhatIsComparedWithTheOriginal(ReturnRuleCase):
	def test_a_return_must_name_its_original(self):
		original = self.sale([(FOOD_ITEM, 1)])
		ret = self.build_return(original.name)
		ret.return_against = None
		self.assert_refused(self.refund(ret), "from the original invoice")

	def test_a_row_must_be_a_row_of_the_original(self):
		original = self.sale([(FOOD_ITEM, 1)])
		other = self.sale([(FOOD_ITEM, 1)], table=1)
		for label, link in (("no link", None), ("a row of another invoice", other.items[0].name)):
			with self.subTest(label):
				words = NOT_A_ROW if link is None else NOT_OF_THIS_INVOICE
				self.assert_refused(self.changed(original, lambda ret: setattr(ret.items[0], "pos_invoice_item", link)), words)

	def test_the_item_of_a_row_is_the_item_of_the_row_it_gives_back(self):
		original = self.sale([(FOOD_ITEM, 1), (ALCOHOL_ITEM, 1)])
		rows = {row.item_code: row.name for row in original.items}

		def change(ret):
			for row in ret.items:
				if row.item_code == FOOD_ITEM:
					row.pos_invoice_item = rows[ALCOHOL_ITEM]

		self.assert_refused(self.changed(original, change), NOT_OF_THIS_INVOICE)

	def split_into_another_row(self, ret, quantity):
		row = ret.items[0].as_dict().copy()
		for key in ("name", "idx", "parent", "parenttype", "parentfield"):
			row.pop(key, None)
		row["qty"] = -quantity
		row["stock_qty"] = -quantity
		ret.append("items", row)

	def test_the_quantity_is_limited_to_what_was_sold(self):
		original = self.sale([(FOOD_ITEM, 1)])
		self.assert_refused(self.changed(original, lambda ret: self.split_into_another_row(ret, 1)), TOO_MANY)

	def test_a_quantity_within_what_was_sold_is_taken_in_two_rows(self):
		original = self.sale([(FOOD_ITEM, 2)])

		def change(ret):
			ret.items[0].qty = ret.items[0].stock_qty = -1
			self.split_into_another_row(ret, 1)

		ret = self.save_and_submit(self.changed(original, change))
		self.assertEqual(ret.grand_total, -original.grand_total)

	def test_the_price_is_that_of_the_original(self):
		original = self.sale([(FOOD_ITEM, 1)])
		for label, rate in (("higher", PRICE + 100), ("lower", PRICE - 100)):
			with self.subTest(label):
				self.assert_refused(self.changed(original, lambda ret: setattr(ret.items[0], "rate", rate)), PRICE_OF_ORIGINAL)

	def test_a_bill_without_a_discount_is_returned_without_one(self):
		original = self.sale([(FOOD_ITEM, 1)])
		self.assert_refused(self.changed(original, lambda ret: setattr(ret, "additional_discount_percentage", 10)), DISCOUNT)

	def test_the_tax_is_limited_to_that_of_the_original(self):
		original = self.sale([(FOOD_ITEM, 1)])

		def change(ret):
			ret.append("taxes", {"charge_type": "Actual", "account_head": TEN, "description": "extra", "tax_amount": -10})

		self.assert_refused(self.changed(original, change), "more than that of the original")


class TestADiscountedBill(ReturnRuleCase):
	def setUp(self):
		super().setUp()
		before = frappe.db.get_value("POS Profile", POS_PROFILE, ["apply_discount_on", "custom_enable_discount"])
		self.addCleanup(self._discount, *before)
		self._discount("Net Total", 1)

	def _discount(self, apply_on, enabled):
		frappe.db.set_value("POS Profile", POS_PROFILE, {"apply_discount_on": apply_on, "custom_enable_discount": enabled})
		frappe.db.commit()
		frappe.clear_document_cache("POS Profile", POS_PROFILE)
		frappe.clear_cache(doctype="POS Profile")

	def discounted_sale(self, items):
		order = place_order(CASHIER, items, table=TABLES[0], customer=CUSTOMER)
		return pay_order(order, discount=10)

	def test_a_part_of_a_discounted_bill(self):
		original = self.discounted_sale([(FOOD_ITEM, 2), (ALCOHOL_ITEM, 2)])
		ret = self.submit_return(original.name, {FOOD_ITEM: 1})
		self.assertEqual(ret.additional_discount_percentage, 10)
		# one dish of 1505 with 10% off, in whole yen
		self.assertIn(-ret.net_total, (1354, 1355))
		self.assertEqual(tax_by_account(ret), {TEN: -135})
		self.assertEqual(ret.grand_total, ret.net_total - 135)
		self.assertEqual(ret.paid_amount, ret.grand_total)
		self.tax_accounts_net()  # the shift with the sale and the part return closes

	def test_a_whole_discounted_bill(self):
		original = self.discounted_sale([(FOOD_ITEM, 1), (ALCOHOL_ITEM, 1)])
		ret = self.submit_return(original.name)
		self.assert_returns_what_was_paid(original, ret)
		self.assert_ledger_is_square()

	def test_a_discounted_bill_is_returned_with_its_discount(self):
		original = self.discounted_sale([(FOOD_ITEM, 2)])

		def change(ret):
			ret.additional_discount_percentage = 0
			ret.discount_amount = 0

		for quantities in (None, {FOOD_ITEM: 1}):
			with self.subTest(quantities=quantities):
				self.assert_refused(self.changed(original, change, quantities), DISCOUNT)

	def test_the_percentage_is_that_of_the_original(self):
		original = self.discounted_sale([(FOOD_ITEM, 2)])
		self.assert_refused(self.changed(original, lambda ret: setattr(ret, "additional_discount_percentage", 5)), DISCOUNT)


def desk_new_return(original):
	"""What the Desk button "Create > Return" asks the server for (an overridden method is resolved here)."""
	from frappe.model.mapper import make_mapped_doc

	return make_mapped_doc("erpnext.accounts.doctype.pos_invoice.pos_invoice.make_sales_return", original)


def desk_save(doc, action="Save"):
	"""What the buttons Save / Submit of a Desk form send to the server."""
	from frappe.desk.form.save import savedocs

	frappe.local.response = frappe._dict(docs=[])
	savedocs(json.dumps(doc, default=str), action)
	frappe.db.commit()
	return frappe.get_doc("POS Invoice", frappe.local.response.docs[0].name)


class TestAPrintedBill(ReturnRuleCase):
	"""Every bill of a table is printed before it is paid, and the return copies `invoice_printed`. The check "a printed
	bill keeps its dishes" looked the return up in the database before it was there ("not found"), whenever the switch
	`remove_items` was off."""

	def test_the_desk_saves_shortens_and_submits_the_return(self):
		original = self.sale([(FOOD_ITEM, 2), (ALCOHOL_ITEM, 1)])
		self.assertEqual(original.invoice_printed, 1)
		new = desk_new_return(original.name).as_dict()
		new.update(name="new-pos-invoice-test", __islocal=1, __unsaved=1)

		draft = desk_save(new)
		self.assertEqual((draft.docstatus, draft.invoice_printed, len(draft.items)), (0, 1, 2))
		self.assertEqual(draft.grand_total, -original.grand_total)

		changed = draft.as_dict()
		changed["items"] = [row for row in changed["items"] if row["item_code"] == FOOD_ITEM]
		# the Desk form moves the refund to the new total itself (ERPNext's set_total_amount_to_default_mop, in the
		# browser; the server does not do it for a POS Invoice)
		shorter = desk_save(self.refund(frappe.get_doc(changed)).as_dict())
		self.assertEqual([row.item_code for row in shorter.items], [FOOD_ITEM])
		self.assertEqual(shorter.paid_amount, shorter.grand_total)

		done = desk_save(shorter.as_dict(), "Submit")
		self.assertEqual(done.docstatus, 1)

	def test_a_printed_sale_keeps_its_dishes_as_before(self):
		"""Not a return: with the switch off nobody takes a dish off a printed bill; with it on the cashier does."""
		for label, change in (
			("fewer of a dish", lambda doc: setattr(doc.items[0], "qty", 1)),
			("a dish removed", lambda doc: doc.set("items", [doc.items[0]])),
		):
			with self.subTest(label):
				reset_transactions()
				open_pos(CASHIER)
				order = place_order(CASHIER, [(FOOD_ITEM, 2), (ALCOHOL_ITEM, 1)], table=TABLES[0], customer=CUSTOMER)
				print_bill(order)
				with as_user(CASHIER):
					doc = frappe.get_doc("POS Invoice", order)
					change(doc)
					if self.remove_items:
						doc.save()
					else:
						with self.assertRaises(frappe.ValidationError) as caught:
							doc.save()
						self.assertIn("Cannot modify items after invoice is printed", str(caught.exception))
				frappe.db.rollback()


class TestASecondReturnFromTheDesk(ReturnRuleCase):
	def assert_no_second_return(self, original, first):
		for language, words in (("en", "returned already"), ("ja", "すでに返品されています")):
			with self.subTest(language=language):
				before, frappe.local.lang = frappe.local.lang, language
				try:
					with self.assertRaises(frappe.ValidationError) as caught:
						desk_new_return(original.name)
				finally:
					frappe.local.lang = before
				message = str(caught.exception)
				self.assertIn(words, message)
				self.assertIn(original.name, message)
				self.assertIn(first.name, message)

	def test_it_is_refused_when_it_is_asked_for_after_a_part_or_the_whole(self):
		for label, quantities in (("a part", {FOOD_ITEM: 1}), ("the whole", None)):
			with self.subTest(label):
				reset_transactions()
				open_pos(CASHIER)
				original = self.sale([(FOOD_ITEM, 2)])
				self.assertEqual(desk_new_return(original.name).return_against, original.name)
				first = self.submit_return(original.name, quantities)
				self.assert_no_second_return(original, first)

	def test_a_cancelled_return_can_be_made_again(self):
		original = self.sale([(FOOD_ITEM, 1)])
		wrong = self.submit_return(original.name)
		wrong.cancel()
		frappe.db.commit()
		self.assertEqual(desk_new_return(original.name).return_against, original.name)


def invoice(rows, **fields):
	fields.setdefault("additional_discount_percentage", 0)
	fields.setdefault("discount_amount", 0)
	fields.setdefault("apply_discount_on", "Net Total")
	return frappe._dict(items=[frappe._dict(item_code=code, qty=qty) for code, qty in rows], **fields)


class TestADiscountGivenAsAnAmount(unittest.TestCase):
	"""A discount given as an amount (the register gives percentages). No site is needed."""

	original = invoice([("a", 2)], discount_amount=100)

	def test_the_whole_bill_is_taken(self):
		rules.check_discount(invoice([("a", -2)], discount_amount=-100), self.original)

	def test_a_part_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			rules.check_discount(invoice([("a", -1)], discount_amount=-100), self.original)


def row(name, item, qty, rate=100, uom="Nos", idx=1):
	return frappe._dict(name=name, item_code=item, item_name=item, qty=qty, rate=rate, uom=uom, idx=idx)


class TestTheCheckOfTheRows(unittest.TestCase):
	"""The check of the rows on its own, with made-up documents. No site is needed."""

	original = frappe._dict(items=[row("r1", "a", 2), row("r2", "b", 1)])

	def check(self, *rows):
		rules.check_rows(frappe._dict(items=[frappe._dict(r, pos_invoice_item=link) for r, link in rows]), self.original)

	def test_rows_of_the_original_are_taken(self):
		self.check((row("", "a", -1), "r1"), (row("", "a", -1), "r1"), (row("", "b", -1), "r2"))

	def test_what_the_rows_must_match(self):
		for label, rows in (
			("no link", [(row("", "a", -1), None)]),
			("a row the original does not have", [(row("", "a", -1), "r9")]),
			("the row of another item", [(row("", "a", -1), "r2")]),
			("another unit", [(row("", "a", -1, uom="Box"), "r1")]),
			("another price", [(row("", "a", -1, rate=101), "r1")]),
			("a quantity above what was sold", [(row("", "a", -2), "r1"), (row("", "a", -1), "r1")]),
		):
			with self.subTest(label), self.assertRaises(frappe.ValidationError):
				self.check(*rows)


also_with_remove_items_on(globals())
