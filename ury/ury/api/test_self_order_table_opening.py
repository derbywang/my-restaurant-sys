"""Self ordering: sessions, the opening of a table, and the profile's switches for the QR codes. Run on the test site only."""

import frappe
from frappe.utils import add_to_date, now_datetime

from ury.setup.test_site import CAPTAIN, FOOD_ITEM, as_user, place_order
from ury.ury.api.self_ordering import (
	_open_session,
	_open_table_state,
	add_customer_items,
	generate_qr_token,
	get_customer_order,
	get_order_status,
	get_ordering_context,
	set_session_language,
)
# the module is imported and not the class with the HTTP tests: a TestCase imported by name would run again here
from ury.ury.api import test_self_ordering_table
from ury.ury.api.test_self_ordering_table import PROFILE, TABLE, SelfOrderingCase


def make_a_session_old():
	"""Every session of the test profile was last active 10 minutes ago and ends in 5 minutes."""
	frappe.db.set_value(
		"URY Ordering Session",
		{"ordering_profile": PROFILE},
		{"last_activity": add_to_date(now_datetime(), minutes=-10), "expires_at": add_to_date(now_datetime(), minutes=5)},
		update_modified=False,
	)
	frappe.db.commit()


def end_of_the_session():
	return frappe.db.get_value("URY Ordering Session", {"ordering_profile": PROFILE}, "expires_at")


class TestTheOrderOfASession(SelfOrderingCase):
	def assert_shows_no_order(self, session):
		answer = get_customer_order(session)
		self.assertEqual(answer["state"], "none")
		self.assertIsNone(answer["invoice"])
		self.assertEqual(answer["items"], [])
		self.assertEqual(answer["grand_total"], 0)
		self.assertIsNone(get_order_status(session)["invoice"])

	def test_a_table_order_is_shown_within_its_own_opening(self):
		self.staff_open()
		earlier = self.scan()
		self.staff_close()
		self.staff_open()
		self.order(self.scan())
		self.assert_shows_no_order(earlier)

	def test_closing_the_table_ends_the_view_of_the_table_order(self):
		self.staff_open()
		earlier = self.scan()
		self.staff_close()
		place_order(CAPTAIN, [(FOOD_ITEM, 1)], table=TABLE)
		self.assert_shows_no_order(earlier)

	def test_the_opening_time_applies_to_the_table_order(self):
		self.staff_open()
		earlier = self.scan()
		place_order(CAPTAIN, [(FOOD_ITEM, 1)], table=TABLE)
		frappe.db.set_value(
			"URY Table", TABLE, "self_order_opened_at", add_to_date(now_datetime(), minutes=-241), update_modified=False
		)
		self.assert_shows_no_order(earlier)

	def test_a_session_goes_on_reading_its_own_order(self):
		self.staff_open()
		earlier = self.scan()
		own = self.order(earlier)["invoice"]
		self.staff_close()
		self.assertEqual(get_customer_order(earlier)["invoice"], own)
		self.assertEqual(get_order_status(earlier)["invoice"], own)


class TestHowLongASessionLasts(SelfOrderingCase):
	def read_everything(self, session):
		get_customer_order(session)
		get_order_status(session)
		set_session_language(session, "ja")

	def test_reading_within_the_opening_keeps_the_session_alive(self):
		self.staff_open()
		session = self.scan()
		make_a_session_old()
		self.read_everything(session)
		self.assertGreater(end_of_the_session(), add_to_date(now_datetime(), minutes=20))

	def test_the_session_length_follows_the_opening(self):
		self.staff_open()
		session = self.scan()
		self.order(session)
		self.staff_close()
		make_a_session_old()
		before = end_of_the_session()
		self.read_everything(session)
		self.assertEqual(end_of_the_session(), before)

	def test_the_session_length_with_a_new_opening(self):
		self.staff_open()
		session = self.scan()
		self.staff_close()
		self.staff_open()
		make_a_session_old()
		before = end_of_the_session()
		self.read_everything(session)
		self.assertEqual(end_of_the_session(), before)

	def test_a_pickup_session_has_no_table_and_is_kept_alive(self):
		with as_user("Administrator"):
			token = generate_qr_token(PROFILE)
		session = get_ordering_context(token=token)["session"]
		make_a_session_old()
		get_customer_order(session)
		self.assertGreater(end_of_the_session(), add_to_date(now_datetime(), minutes=20))


class TestTheSwitchForTheQRCodesOfTheTables(SelfOrderingCase):
	def switch(self, on):
		frappe.db.set_value("URY Self Ordering Profile", PROFILE, "enable_qr_table_ordering", 1 if on else 0)
		frappe.db.commit()

	def orders_on_the_table(self):
		return frappe.db.count("POS Invoice", {"restaurant_table": TABLE, "docstatus": 0})

	def test_the_switch_applies_when_an_order_is_sent(self):
		self.staff_open()
		session = self.scan()
		before = self.orders_on_the_table()
		self.switch(False)
		self.refused("Table closed", self.order, session)
		self.assertEqual(self.orders_on_the_table(), before)
		self.assertEqual(get_customer_order(session)["ordering"], "table_closed")

	def test_on_again_the_session_orders(self):
		self.staff_open()
		session = self.scan()
		self.switch(False)
		self.switch(True)
		self.assertTrue(self.order(session)["invoice"])
		self.assertEqual(get_customer_order(session)["ordering"], "open")

	def test_it_does_not_stop_a_tablet_at_the_table(self):
		self.staff_open()
		profile = frappe.get_doc("URY Self Ordering Profile", PROFILE)
		session, _doc = _open_session(
			profile, "Table Tablet", TABLE, table_opening=_open_table_state(TABLE, profile).self_order_opening
		)
		self.switch(False)
		self.assertEqual(get_customer_order(session)["ordering"], "open")
		self.assertTrue(add_customer_items(session, [{"item": FOOD_ITEM, "qty": 1}])["invoice"])


class TestTheSwitchForThePickupQRCode(SelfOrderingCase):
	def switch(self, on):
		frappe.db.set_value("URY Self Ordering Profile", PROFILE, "enable_qr_pickup_ordering", 1 if on else 0)
		frappe.db.commit()

	def pickup_session(self):
		with as_user("Administrator"):
			token = generate_qr_token(PROFILE)
		return get_ordering_context(token=token)["session"]

	def pickup_orders(self):
		return frappe.db.count("POS Invoice", {"custom_order_source": "QR Pickup"})

	def test_the_switch_applies_when_an_order_is_sent(self):
		session = self.pickup_session()
		before = self.pickup_orders()
		self.switch(False)
		self.refused("Table closed", self.order, session)
		self.assertEqual(self.pickup_orders(), before)
		self.assertEqual(get_customer_order(session)["ordering"], "table_closed")

	def test_on_again_the_session_orders(self):
		session = self.pickup_session()
		self.switch(False)
		self.switch(True)
		self.assertTrue(self.order(session)["invoice"])

	def test_it_does_not_stop_the_tables(self):
		self.staff_open()
		session = self.scan()
		self.switch(False)
		self.assertTrue(self.order(session)["invoice"])


class TestSessionLengthOverHttp(SelfOrderingCase):
	"""Over real HTTP. Skipped when no server answers for the test site."""

	BASE = test_self_ordering_table.TestOverHttpWhatAGetWrites.BASE
	get = test_self_ordering_table.TestOverHttpWhatAGetWrites.get

	def setUp(self):
		super().setUp()
		self.host = f"{frappe.local.site}:8000"

	def test_the_session_length_over_http(self):
		self.staff_open()
		frappe.db.commit()
		with as_user("Administrator"):
			token = generate_qr_token(PROFILE, TABLE)
		status, body = self.get("get_ordering_context", token=token)
		self.assertEqual(status, 200, body)
		session = body["message"]["session"]
		self.staff_close()
		make_a_session_old()
		before = end_of_the_session()
		for name in ("get_customer_order", "get_order_status"):
			status, body = self.get(name, session=session)
			self.assertEqual(status, 200, body)
		frappe.db.rollback()  # see what the server committed
		self.assertEqual(end_of_the_session(), before)
