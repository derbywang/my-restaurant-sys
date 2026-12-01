"""A return (Credit Note) of a dine-in bill and the table it was served at.

A return is bookkeeping about guests who have paid and left: making it, cancelling it or deleting its draft says nothing
about who sits at the table now. These tests write data (orders, payments, returns): run them on a trial site first
(scripts/trial_run.sh).
"""

import frappe
from frappe.utils import now_datetime

from ury.overrides.test_return_tax import ReturnTaxCase
from ury.setup.test_site import (
	ALCOHOL_ITEM,
	CASHIER,
	CUSTOMER,
	FOOD_ITEM,
	TABLES,
	as_user,
	place_order,
)

TABLE = TABLES[0]
TABLE_FIELDS = ("occupied", "latest_invoice_time", "self_order_open", "self_order_opened_at", "self_order_opening")
CLOSED = {"self_order_open": 0, "self_order_opened_at": None, "self_order_opened_by": None, "self_order_opening": None}


class ReturnTableCase(ReturnTaxCase):
	def paid_bill_then_new_guests(self, dishes=1):
		"""A bill of the table is paid; the next guests have an order (not printed yet) and self ordering is open."""
		original = self.sale([(FOOD_ITEM, dishes)])
		order = place_order(CASHIER, [(ALCOHOL_ITEM, 1)], table=TABLE, customer=CUSTOMER)
		frappe.db.set_value(
			"URY Table",
			TABLE,
			{"self_order_open": 1, "self_order_opened_at": now_datetime(), "self_order_opening": "opening-of-the-test"},
			update_modified=False,
		)
		frappe.db.commit()
		self.addCleanup(self._close_table)
		return original, order

	def _close_table(self):
		frappe.db.set_value("URY Table", TABLE, CLOSED, update_modified=False)
		frappe.db.commit()

	def table(self):
		return frappe.db.get_value("URY Table", TABLE, TABLE_FIELDS, as_dict=True)

	def bill(self, name):
		return frappe.db.get_value(
			"POS Invoice", name, ["docstatus", "invoice_printed", "grand_total", "restaurant_table", "modified"], as_dict=True
		)

	def draft_return(self, original):
		ret = self.build_return(original.name)
		with as_user(CASHIER):
			ret.flags.ignore_permissions = True
			ret.insert(ignore_permissions=True)
		frappe.db.commit()
		return ret


class TestReturnWhileTheTableHasANewOrder(ReturnTableCase):
	def test_a_whole_return_is_made_and_the_table_stays_as_it_is(self):
		original, order = self.paid_bill_then_new_guests()
		before = (self.table(), self.bill(order))
		ret = self.submit_return(original.name)
		self.assertEqual((ret.docstatus, ret.restaurant_table), (1, TABLE))
		self.assertEqual((self.table(), self.bill(order)), before)

	def test_a_part_return_too(self):
		original, order = self.paid_bill_then_new_guests(dishes=2)
		before = (self.table(), self.bill(order))
		ret = self.submit_return(original.name, {FOOD_ITEM: 1})
		self.assertEqual(ret.docstatus, 1)
		self.assertEqual((self.table(), self.bill(order)), before)

	def test_cancelling_a_return_leaves_the_table_as_it_is(self):
		original, order = self.paid_bill_then_new_guests()
		ret = self.submit_return(original.name)
		before = (self.table(), self.bill(order))
		self.assertEqual(before[0].occupied, 1)
		ret.cancel()
		frappe.db.commit()
		self.assertEqual((self.table(), self.bill(order)), before)

	def test_deleting_the_draft_of_a_return_leaves_the_table_as_it_is(self):
		original, order = self.paid_bill_then_new_guests()
		ret = self.draft_return(original)
		before = (self.table(), self.bill(order))
		self.assertEqual(before[0].occupied, 1)
		frappe.delete_doc("POS Invoice", ret.name)
		frappe.db.commit()
		self.assertEqual((self.table(), self.bill(order)), before)


class TestWhatDoesNotChange(ReturnTableCase):
	def test_deleting_an_open_order_still_frees_its_table(self):
		order = place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLE, customer=CUSTOMER)
		self.assertEqual(self.table().occupied, 1)
		frappe.delete_doc("POS Invoice", order)
		frappe.db.commit()
		self.assertEqual(self.table().occupied, 0)

	def test_a_second_new_bill_for_a_table_with_an_open_order_is_still_refused(self):
		from ury.ury.hooks.ury_pos_invoice import restrict_existing_order

		place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLE, customer=CUSTOMER)
		new = frappe.new_doc("POS Invoice")
		new.restaurant_table = TABLE
		with self.assertRaises(frappe.ValidationError):
			restrict_existing_order(new, "before_insert")
