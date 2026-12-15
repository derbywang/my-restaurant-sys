"""A second bill on a table whose bill is printed and not paid (`sync_order`).

The register kept the lines on the screen after the bill was printed and an order was sent without the number of the
printed bill: a second bill with every line was made, and the kitchen got every dish again. The server now asks who
this is first (`new_guests`). Run on the test site only.
"""

import frappe

from ury.setup.test_site import (
	ALCOHOL_ITEM,
	CAPTAIN,
	CASHIER,
	CUSTOMER,
	FOOD_ITEM,
	POS_PROFILE,
	ROOM,
	TABLES,
	URYFlowTestCase,
	as_user,
	open_pos,
	pay_order,
	place_order,
	print_bill,
)
from ury.ury.doctype.ury_order.ury_order import printed_bills_on_table, sync_order

FIRST = [(FOOD_ITEM, 1), (ALCOHOL_ITEM, 1)]
MORE = [(FOOD_ITEM, 1), (ALCOHOL_ITEM, 2)]


class TestPrintedTableGuard(URYFlowTestCase):
	def setUp(self):
		super().setUp()
		open_pos(CASHIER)
		self.table = TABLES[0]

	def _send(self, user, items, table, order_type="Dine In"):
		"""An order without a number, as the POS sends a new one; the answer as it is (a refusal too)."""
		rows = [{"item": code, "item_name": code, "rate": 0, "qty": qty} for code, qty in items]
		mode = frappe.get_doc("POS Profile", POS_PROFILE).payments[0].mode_of_payment
		with as_user(user):
			return sync_order(
				items=rows, cashier=user, owner=user, mode_of_payment=mode, customer=CUSTOMER, no_of_pax=1,
				last_invoice=None, waiter=user, pos_profile=POS_PROFILE, table=table, order_type=order_type, room=ROOM,
			)

	def _printed_order(self):
		name = place_order(CASHIER, FIRST, table=self.table)
		print_bill(name, CASHIER)
		return name

	def _counts(self):
		return frappe.db.count("POS Invoice"), frappe.db.count("URY KOT")

	def _occupied(self):
		return frappe.db.get_value("URY Table", self.table, "occupied")

	def test_a_new_order_on_the_table_of_a_printed_bill_is_refused_and_nothing_is_written(self):
		printed = self._printed_order()
		for user in (CASHIER, CAPTAIN):
			before, occupied = self._counts(), self._occupied()
			answer = self._send(user, MORE, self.table)
			self.assertEqual(answer, {"status": "Failure", "reason": "printed_bill_on_table", "invoices": [printed]}, user)
			self.assertEqual(self._counts(), before, user)
			self.assertEqual(self._occupied(), occupied, user)

	def test_the_next_guests_get_their_own_bill_and_can_add_to_it(self):
		printed = self._printed_order()
		second = place_order(CASHIER, [(FOOD_ITEM, 1)], table=self.table, new_guests=1)
		self.assertNotEqual(second, printed)
		# an addition to their order names it: the printed bill of the guests before does not stop it
		self.assertEqual(place_order(CASHIER, MORE, table=self.table, invoice=second), second)
		self.assertEqual(printed_bills_on_table(self.table), [printed])

	def test_the_cashier_still_adds_to_the_printed_bill_by_its_number(self):
		printed = self._printed_order()
		before = frappe.db.count("POS Invoice")
		self.assertEqual(place_order(CASHIER, MORE, table=self.table, invoice=printed), printed)
		self.assertEqual(frappe.db.count("POS Invoice"), before)

	def test_another_table_and_a_paid_bill_are_not_asked_about(self):
		printed = self._printed_order()
		self.assertTrue(self._send(CASHIER, FIRST, TABLES[1]).get("name"))
		pay_order(printed, CASHIER)
		self.assertEqual(printed_bills_on_table(self.table), [])
		self.assertTrue(self._send(CASHIER, FIRST, self.table).get("name"))

	def test_a_take_away_table_is_not_asked_about(self):
		printed = self._printed_order()
		frappe.db.set_value("URY Table", self.table, "is_take_away", 1)
		self.addCleanup(frappe.db.set_value, "URY Table", self.table, "is_take_away", 0)
		self.assertEqual(printed_bills_on_table(self.table), [])
		second = self._send(CASHIER, FIRST, self.table, order_type="Take Away")
		self.assertTrue(second.get("name"))
		self.assertNotEqual(second["name"], printed)

	def test_a_table_put_together_with_the_table_of_the_printed_bill_is_asked_about_too(self):
		printed = self._printed_order()
		other = TABLES[2]
		frappe.db.set_value("POS Invoice", printed, "custom_merged_tables", other, update_modified=False)
		self.assertEqual(printed_bills_on_table(other), [printed])
		self.assertEqual(self._send(CASHIER, FIRST, other).get("reason"), "printed_bill_on_table")
