"""The registers of the branch are told when the kitchen ticket of an order taken at a register was not made.

`sync_order` saves the order and then asks for the kitchen ticket. When that step does not finish, the registers get
the message on the channels they already listen to for kitchen errors (kot_error_<branch>_<production unit>), the same
way as for the orders of the guests (test_self_ordering), and the register shows its general line for an order.
Nothing is made again, and telling the registers never changes what happens to the order.

These tests write data (orders): run them on a trial site first (scripts/trial_run.sh).
"""

from unittest.mock import patch

import frappe

from ury.setup.test_site import BRANCH, CASHIER, CUSTOMER, FOOD_ITEM, TABLES, URYFlowTestCase, open_pos, place_order

TICKET_STEP = "ury.ury.doctype.ury_order.ury_order.kot_execute"
PUBLISH = "ury.ury.api.kitchen_check.publish_to_branch"


class TestRegistersAreTold(URYFlowTestCase):
	def setUp(self):
		super().setUp()
		open_pos(CASHIER)
		known = set(frappe.get_all("Error Log", pluck="name"))
		self.addCleanup(self._forget_logs_of_this_test, known)

	def _forget_logs_of_this_test(self, known):
		"""Only the rows this test made itself."""
		for name in set(frappe.get_all("Error Log", pluck="name")) - known:
			frappe.db.delete("Error Log", {"name": name})
		frappe.db.commit()

	def _units(self):
		return frappe.get_all("URY Production Unit", filters={"branch": BRANCH}, pluck="name")

	def order(self):
		return place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[0], customer=CUSTOMER)

	def test_the_registers_of_the_branch_are_told(self):
		with patch(TICKET_STEP, side_effect=Exception("not made")), patch(PUBLISH) as publish:
			order = self.order()
		units = self._units()
		self.assertTrue(units)
		self.assertEqual(publish.call_count, len(units))
		channels = set()
		for call in publish.call_args_list:
			channel, message, branch = call.args
			channels.add(channel)
			self.assertEqual(branch, BRANCH)
			self.assertTrue(call.kwargs["after_commit"])
			self.assertEqual((message["invoice"], message["table"], message["branch"]), (order, TABLES[0], BRANCH))
			self.assertNotIn("kind", message)  # the register's general line for an order
		self.assertEqual(channels, {f"kot_error_{BRANCH}_{unit}" for unit in units})
		# nothing is made again
		self.assertEqual(frappe.get_all("URY KOT", filters={"invoice": order}), [])

	def test_the_order_is_saved_when_the_message_cannot_be_sent(self):
		with patch(TICKET_STEP, side_effect=Exception("not made")), patch(PUBLISH, side_effect=Exception("no message")):
			order = self.order()
		self.assertEqual(frappe.db.get_value("POS Invoice", order, "docstatus"), 0)
		self.assertEqual(frappe.db.get_value("POS Invoice", order, "restaurant_table"), TABLES[0])
		self.assertEqual(frappe.db.get_value("URY Table", TABLES[0], "occupied"), 1)

	def test_an_ordinary_order_sends_no_message(self):
		with patch(PUBLISH) as publish:
			order = self.order()
		publish.assert_not_called()
		self.assertTrue(frappe.get_all("URY KOT", filters={"invoice": order}))
