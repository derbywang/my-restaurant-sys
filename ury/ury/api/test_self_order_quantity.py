"""Self ordering: the quantity settings of the profile. Run on the test site only."""

import frappe

from ury.setup.test_site import FOOD_ITEM
from ury.ury.api.self_ordering import _open_session, _open_table_state, add_customer_items, preview_customer_cart
from ury.ury.api.test_self_ordering_table import PROFILE, TABLE, SelfOrderingCase


def lines(*quantities):
	"""One line per quantity, told apart by their notes."""
	return [{"item": FOOD_ITEM, "qty": qty, "comment": f"line {i}"} for i, qty in enumerate(quantities)]


class QuantityCase(SelfOrderingCase):
	def setUp(self):
		super().setUp()
		self.staff_open()
		self.session = self.scan()

	def limits(self, per_line, per_request):
		frappe.db.set_value(
			"URY Self Ordering Profile", PROFILE, {"max_qty_per_line": per_line, "max_qty_per_request": per_request}
		)
		frappe.db.commit()

	def orders(self):
		return frappe.db.count("POS Invoice", {"restaurant_table": TABLE, "docstatus": 0})

	def assert_taken(self, items):
		self.assertTrue(add_customer_items(self.session, items)["invoice"])

	def assert_over_the_limit(self, items):
		before = self.orders()
		self.refused("Quantity limit", preview_customer_cart, self.session, items)
		self.refused("Quantity limit", add_customer_items, self.session, items)
		self.assertEqual(self.orders(), before)


class TestWholeNumbersOnly(QuantityCase):
	def test_only_whole_numbers_above_zero_are_taken(self):
		for qty in (1.5, "1.5", 0, -1, "many", None, "nan", "inf", True):
			with self.subTest(qty=qty):
				for call in (preview_customer_cart, add_customer_items):
					frappe.local.message_log = []
					with self.assertRaises(frappe.ValidationError):
						call(self.session, lines(qty))
		self.assertEqual(self.orders(), 0)

	def test_a_whole_number_written_as_text_or_with_a_point_is_taken(self):
		answer = add_customer_items(self.session, lines("2", 3.0))
		self.assertEqual([row["qty"] for row in answer["items"]], [2, 3])


class TestTheLimits(QuantityCase):
	def test_a_new_profile_has_20_for_a_line_and_50_for_a_request(self):
		row = frappe.db.get_value(
			"URY Self Ordering Profile", PROFILE, ["max_qty_per_line", "max_qty_per_request"], as_dict=True
		)
		self.assertEqual((row.max_qty_per_line, row.max_qty_per_request), (20, 50))

	def test_a_line_up_to_the_limit_is_taken(self):
		self.assert_taken(lines(20))

	def test_a_line_over_the_limit_is_not(self):
		self.assert_over_the_limit(lines(21))

	def test_all_lines_together_up_to_the_limit_are_taken(self):
		self.assert_taken(lines(20, 20, 10))

	def test_all_lines_together_over_the_limit_are_not(self):
		self.assert_over_the_limit(lines(20, 20, 10, 1))

	def test_the_limit_is_for_one_request_and_not_for_the_table(self):
		self.assert_taken(lines(20, 20, 10))
		self.assert_taken(lines(20, 20, 10))

	def test_the_numbers_of_the_profile_count(self):
		self.limits(3, 5)
		self.assert_over_the_limit(lines(4))
		self.assert_over_the_limit(lines(3, 3))
		self.assert_taken(lines(3, 2))

	def test_numbers_larger_than_the_defaults_count_too(self):
		self.limits(30, 60)
		self.assert_taken(lines(30, 30))

	def test_zero_uses_the_defaults(self):
		self.limits(0, 0)
		self.assert_over_the_limit(lines(21))
		self.assert_over_the_limit(lines(20, 20, 11))
		self.assert_taken(lines(20))

	def test_a_tablet_at_the_table_has_the_same_limits(self):
		profile = frappe.get_doc("URY Self Ordering Profile", PROFILE)
		self.session, _doc = _open_session(
			profile, "Table Tablet", TABLE, table_opening=_open_table_state(TABLE, profile).self_order_opening
		)
		self.assert_over_the_limit(lines(21))
