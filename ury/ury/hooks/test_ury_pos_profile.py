# Run on the test site:
# bench --site ury-test.localhost run-tests --module ury.ury.hooks.test_ury_pos_profile
"""The warning about the invoice registration number when a POS Profile is saved."""

import frappe

from ury.ury.api.receipt import PRINT_FORMAT
from ury.ury.hooks.ury_pos_profile import warn_registration_number
from ury.setup.test_site import COMPANY, POS_PROFILE, RESTAURANT, URYTestCase

NUMBER = "T1234567890123"
WARNING = "has no valid invoice registration number"


class TestTheRegistrationNumberWarning(URYTestCase):
	def setUp(self):
		frappe.local.lang = "en"
		self.addCleanup(frappe.db.rollback)

	def warned(self, registered, tax_id, own_number=""):
		frappe.db.set_value("URY Restaurant", RESTAURANT, {"invoice_registered": registered, "receipt_registration_number": own_number})
		frappe.db.set_value("Company", COMPANY, "tax_id", tax_id)
		profile = frappe.get_doc("POS Profile", POS_PROFILE)
		profile.print_format = PRINT_FORMAT
		frappe.clear_messages()
		warn_registration_number(profile, "validate")
		return any(WARNING in str(message.get("message")) for message in frappe.get_message_log())

	def test_a_shop_that_is_not_registered_is_not_warned(self):
		for tax_id in ("", "12345", NUMBER):
			self.assertFalse(self.warned(0, tax_id), tax_id)

	def test_a_registered_shop_without_a_valid_number_is_warned(self):
		for tax_id in ("", "12345", "T123"):
			self.assertTrue(self.warned(1, tax_id), tax_id)

	def test_a_registered_shop_with_a_valid_number_is_not_warned(self):
		self.assertFalse(self.warned(1, NUMBER))
		# the restaurant's own number is the one printed
		self.assertFalse(self.warned(1, "", own_number=NUMBER))
		self.assertTrue(self.warned(1, NUMBER, own_number="12345"))
