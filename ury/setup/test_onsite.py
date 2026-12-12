"""The settings step of the on-site install (ury/setup/onsite.py, scripts/onsite_install.sh). Writes data inside the
test's transaction (the commits of the functions are replaced): run it on a trial site first (scripts/trial_run.sh)."""

from unittest import mock

import frappe

from ury.setup import onsite
from ury.setup.test_site import POS_PROFILE, RESTAURANT, URYTestCase


class TestOnsite(URYTestCase):
	def setUp(self):
		super().setUp()
		for patcher in (mock.patch("frappe.db.commit"), mock.patch("frappe.clear_cache")):
			patcher.start()
			self.addCleanup(patcher.stop)
		# the guard of the class looks at the state before the transaction is rolled back: put every value back
		restaurant = frappe.db.get_value("URY Restaurant", RESTAURANT, ["price_mode", "invoice_registered"], as_dict=True)
		profile = frappe.db.get_value("POS Profile", POS_PROFILE, ["custom_enable_discount", "allow_discount_change"], as_dict=True)
		self.addCleanup(lambda: frappe.db.set_value("URY Restaurant", RESTAURANT, dict(restaurant)))
		self.addCleanup(lambda: frappe.db.set_value("POS Profile", POS_PROFILE, dict(profile)))
		frappe.db.set_value("URY Restaurant", RESTAURANT, {"price_mode": "Tax Exclusive", "invoice_registered": 0})
		self.set_discount(1, 1)

	def set_discount(self, enable, change):
		frappe.db.set_value("POS Profile", POS_PROFILE, {"custom_enable_discount": enable, "allow_discount_change": change})

	def test_the_price_mode_becomes_tax_inclusive_and_the_registration_stays_off(self):
		onsite.set_price_mode(RESTAURANT)
		self.assertEqual(frappe.db.get_value("URY Restaurant", RESTAURANT, "price_mode"), "Tax Inclusive")
		self.assertEqual(frappe.db.get_value("URY Restaurant", RESTAURANT, "invoice_registered"), 0)

	def test_a_registered_restaurant_is_not_touched_and_the_step_stops(self):
		frappe.db.set_value("URY Restaurant", RESTAURANT, "invoice_registered", 1)
		with self.assertRaises(onsite.OnsiteError):
			onsite.set_price_mode(RESTAURANT)
		self.assertEqual(frappe.db.get_value("URY Restaurant", RESTAURANT, "price_mode"), "Tax Exclusive")

	def test_the_discount_that_is_on_stops_the_step_unless_it_is_asked_to_switch_it_off(self):
		with self.assertRaises(onsite.OnsiteError):
			onsite.check_discount(RESTAURANT)
		self.assertEqual(frappe.db.get_value("POS Profile", POS_PROFILE, "custom_enable_discount"), 1)  # a check changes nothing
		onsite.check_discount(RESTAURANT, turn_off_discount=1)
		self.assertEqual(frappe.db.get_value("POS Profile", POS_PROFILE, ["custom_enable_discount", "allow_discount_change"]), (0, 0))

	def test_the_last_look_catches_a_discount_the_wizard_switched_on_again(self):
		self.set_discount(0, 0)
		with mock.patch("ury.ury.api.deploy_check.run", return_value=[]):
			onsite.finish(RESTAURANT)
		self.set_discount(0, 1)  # what a wizard run in between would do
		with mock.patch("ury.ury.api.deploy_check.run", return_value=[]), self.assertRaises(onsite.OnsiteError):
			onsite.finish(RESTAURANT)

	def test_a_fail_of_deploy_check_stops_the_last_look_but_a_warning_does_not(self):
		self.set_discount(0, 0)
		warn = [{"check": "x", "level": "WARN", "detail": "d", "ok": False}]
		fail = warn + [{"check": "y", "level": "FAIL", "detail": "d", "ok": False}]
		with mock.patch("ury.ury.api.deploy_check.run", return_value=warn):
			onsite.finish(RESTAURANT)
		with mock.patch("ury.ury.api.deploy_check.run", return_value=fail), self.assertRaises(onsite.OnsiteError) as caught:
			onsite.finish(RESTAURANT)
		self.assertIn("y", str(caught.exception))

	def test_the_error_page_is_only_announced_without_apply_and_switched_off_with_it(self):
		before = frappe.db.get_single_value("System Settings", "allow_error_traceback")
		self.addCleanup(lambda: frappe.db.set_single_value("System Settings", "allow_error_traceback", before))
		frappe.db.set_single_value("System Settings", "allow_error_traceback", 1)

		with mock.patch("builtins.print") as said:
			onsite.error_page()
		self.assertIn("allow_error_traceback を OFF にします", said.call_args.args[0])
		self.assertEqual(int(frappe.db.get_single_value("System Settings", "allow_error_traceback")), 1)

		onsite.error_page(apply=1)
		self.assertEqual(int(frappe.db.get_single_value("System Settings", "allow_error_traceback")), 0)
		with mock.patch("builtins.print") as said:
			onsite.error_page(apply=1)  # a second run changes nothing
		self.assertIn("OFF です", said.call_args.args[0])

	def test_a_restaurant_that_is_not_on_the_site_asks_for_the_wizard_first(self):
		with self.assertRaises(onsite.OnsiteError) as caught:
			onsite.state("存在しないレストラン")
		self.assertIn("セットアップウィザード", str(caught.exception))
