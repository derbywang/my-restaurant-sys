"""A return carries no merge / split links (ury/ury/hooks/ury_pos_invoice_return.py, clear_links_of_the_sale).

Frappe fills every Link field that points to a POS Invoice with the original's number when a return is made, so the
two links of a merged / split bill would point from the return to its original. These tests check that a saved return
has none, that the order list shows nothing of them, and that the receipt and the drawer do not take the original and
the return for the two bills of one merged bill even when old data has the link.

These tests write data (orders, payments, returns): run them on a trial site first (scripts/trial_run.sh).
"""

import frappe

from ury.overrides.test_return_rules import ReturnRuleCase
from ury.overrides.test_return_tax import ReturnTaxCase
from ury.setup.test_site import CASHIER, FOOD_ITEM, TABLES, as_user, pay_with, place_order
from ury.ury.api import receipt_print as rp
from ury.ury.api.receipt import jp_receipt_data
from ury.ury.api.test_receipt_print import PrinterTestCase
from ury.ury.hooks.ury_pos_invoice_return import SALE_LINKS, SALE_VALUES, clear_links_of_the_sale
from ury.ury_pos.api import getPosInvoice

LINK_FIELDS = (*SALE_LINKS, "custom_merged_total")


class TestSavedReturn(ReturnRuleCase):
	def draft_return(self, original):
		ret = self.refund(self.build_return(original.name))
		with as_user(CASHIER):
			ret.insert(ignore_permissions=True)
		frappe.db.commit()
		return frappe.get_doc("POS Invoice", ret.name)

	def test_a_saved_return_has_no_merge_or_split_link(self):
		original = self.sale([(FOOD_ITEM, 1)])
		ret = self.draft_return(original)
		self.assertEqual(ret.return_against, original.name)  # what ties it to the original stays
		for fieldname in SALE_LINKS:
			self.assertFalse(ret.get(fieldname), fieldname)
		self.assertFalse(ret.custom_merged_total)

	def test_links_that_are_set_are_cleared_when_a_return_is_saved(self):
		original = self.sale([(FOOD_ITEM, 1)])
		ret = self.refund(self.build_return(original.name))
		ret.custom_merged_pos_invoice = ret.custom_split_from = original.name
		ret.custom_merged_total = 330
		ret.custom_split_group, ret.custom_merged_tables = "g1", "T-02"
		ret.append("custom_merged_pos_invoice_details", {"item_code": FOOD_ITEM, "item_name": "x", "qty": 1, "rate": 1, "amount": 1})
		with as_user(CASHIER):
			ret.insert(ignore_permissions=True)
		for fieldname in (*SALE_LINKS, *SALE_VALUES):
			self.assertFalse(ret.get(fieldname), fieldname)
		self.assertFalse(ret.custom_merged_total)
		self.assertEqual(ret.custom_merged_pos_invoice_details, [])

	def test_a_sale_keeps_its_links(self):
		original = frappe.get_doc("POS Invoice", self.sale([(FOOD_ITEM, 1)]).name)
		original.custom_merged_pos_invoice, original.custom_split_from, original.custom_merged_total = "A", "B", 5
		original.custom_split_group, original.custom_merged_tables = "g", "T-02"
		original.append("custom_merged_pos_invoice_details", {"item_code": FOOD_ITEM, "item_name": "x", "qty": 1, "rate": 1, "amount": 1})
		clear_links_of_the_sale(original)
		self.assertEqual([original.get(f) for f in LINK_FIELDS], ["A", "B", 5])
		self.assertEqual([original.get(f) for f in SALE_VALUES], ["g", "T-02"])
		self.assertEqual(len(original.custom_merged_pos_invoice_details), 1)

	def test_a_return_of_a_bill_that_was_split_or_merged_has_none_of_it(self):
		"""Frappe copies the fields of the original that have the same name: the group, the tables, the copied items."""
		original = self.sale([(FOOD_ITEM, 1)])
		frappe.db.set_value("POS Invoice", original.name, {"custom_split_group": "g1", "custom_merged_tables": "T-02"})
		frappe.get_doc(
			{
				"doctype": "URY Merged POS Invoice Detail",
				"parent": original.name,
				"parenttype": "POS Invoice",
				"parentfield": "custom_merged_pos_invoice_details",
				"idx": 1,
				"item_code": FOOD_ITEM,
				"item_name": FOOD_ITEM,
				"qty": 1,
				"rate": 1,
				"amount": 1,
			}
		).db_insert()
		frappe.db.commit()
		ret = self.draft_return(frappe.get_doc("POS Invoice", original.name))
		self.assertEqual(ret.return_against, original.name)
		for fieldname in SALE_VALUES:
			self.assertFalse(ret.get(fieldname), fieldname)
		self.assertEqual(ret.custom_merged_pos_invoice_details, [])
		self.assertEqual(frappe.db.count("URY Merged POS Invoice Detail", {"parent": ret.name}), 0)
		# the original is not touched
		self.assertEqual(frappe.db.get_value("POS Invoice", original.name, ["custom_split_group", "custom_merged_tables"]), ("g1", "T-02"))
		self.assertEqual(frappe.db.count("URY Merged POS Invoice Detail", {"parent": original.name}), 1)

	def test_the_order_list_shows_a_draft_return_as_an_ordinary_bill(self):
		original = self.sale([(FOOD_ITEM, 1)])
		ret = self.draft_return(original)
		with as_user(CASHIER):
			rows = getPosInvoice("Draft", 50, 0)["data"]
		row = next(r for r in rows if r["name"] == ret.name)
		self.assertFalse(row.get("custom_merged_pos_invoice"))
		self.assertFalse(row.get("custom_split_from"))
		self.assertFalse(row.get("custom_split_group"))
		self.assertFalse(row.get("merged_table"))
		self.assertFalse(row.get("custom_merged_total"))
		self.assertFalse(row.get("split_total"))

	def test_the_receipt_does_not_take_the_original_as_the_other_bill(self):
		"""Also for a return saved before the links were cleared."""
		original = self.sale([(FOOD_ITEM, 1)])
		ret = self.draft_return(original)
		frappe.db.set_value("POS Invoice", ret.name, "custom_merged_pos_invoice", original.name)
		old = frappe.get_doc("POS Invoice", ret.name)
		self.assertEqual(old.custom_merged_pos_invoice, original.name)
		data = jp_receipt_data(old)
		self.assertEqual([s["name"] for s in data["invoices"]], [ret.name])
		self.assertFalse(data["merged"])


class TestDrawerAndReturn(PrinterTestCase):
	def test_a_return_that_points_to_the_sale_is_not_part_of_its_payment(self):
		"""The cash of the return (negative) must not be counted into the cash of the sale it gives back."""
		paid = pay_with(place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[0]), [("Cash", 1100)])
		ret = ReturnTaxCase.build_return(self, paid.name)  # needs nothing of the test case itself
		with as_user(CASHIER):
			ret.flags.ignore_permissions = True
			ret.insert(ignore_permissions=True)
			ret.submit()
		frappe.db.set_value("POS Invoice", ret.name, "custom_merged_pos_invoice", paid.name)
		frappe.db.commit()
		with as_user(CASHIER):
			result = rp.drawer_for_settlement(paid.name)
		self.assertTrue(result["opened"], result)
		self.assertEqual(self.pulses(), 1)
