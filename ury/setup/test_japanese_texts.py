# Run on the test site:
# bench --site ury-test.localhost run-tests --module ury.setup.test_japanese_texts
"""The texts of the tax-inclusive mode are in Japanese on a Japanese screen (nothing is written)."""

from unittest import mock

import frappe
from frappe.translate import get_all_translations

from ury.setup.test_site import RESTAURANT, URYTestCase

# URY Restaurant: the fields the tax-inclusive mode added
FIELDS = (
	"price_mode", "service_charge_enabled", "service_charge_rate", "service_charge_rounding", "service_charge_taxable",
	"invoice_registered", "receipt_trade_name", "receipt_business_name", "receipt_registration_number",
	"receipt_address", "receipt_phone", "receipt_show_trade_name", "receipt_show_business_name",
	"receipt_show_address", "receipt_show_phone",
	# the bill before payment (URY JP Bill)
	"service_charge_item", "bill_print_format", "bill_logo",
)


class TestTheJapaneseTexts(URYTestCase):
	def setUp(self):
		before = frappe.local.lang
		self.addCleanup(setattr, frappe.local, "lang", before)
		frappe.local.lang = "ja"

	def test_the_price_mode_guard_speaks_japanese(self):
		doc = frappe.get_doc("URY Restaurant", RESTAURANT)
		doc.price_mode = "Tax Inclusive" if doc.price_mode != "Tax Inclusive" else "Tax Exclusive"
		doc._doc_before_save = frappe.get_doc("URY Restaurant", RESTAURANT)
		with mock.patch.object(frappe.db, "count", return_value=2), self.assertRaises(frappe.ValidationError) as refused:
			doc.refuse_price_mode_change_with_open_orders()
		self.assertEqual(str(refused.exception), "未払いの注文が 2 件あるため、価格モードは変更できません。先に支払うか、取り消してください。")

	def test_the_new_fields_of_the_restaurant_have_japanese(self):
		translations = get_all_translations("ja")
		meta = frappe.get_meta("URY Restaurant")
		texts = []
		for fieldname in FIELDS:
			field = meta.get_field(fieldname)
			texts += [field.label, field.description]
			# the choices of the bill format are names of print formats: they are not translated
			if field.fieldtype == "Select" and fieldname != "bill_print_format":
				texts += (field.options or "").split("\n")
		self.assertEqual([text for text in texts if text and text not in translations], [])
