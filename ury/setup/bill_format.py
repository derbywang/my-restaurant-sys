"""The print format `URY JP Bill` (the bill handed over before payment): created or brought up to date with
`templates/print_formats/ury_jp_bill.html` after every migrate, so the file is the source. Which format a restaurant
prints is its own setting; this only makes the format exist."""

import frappe

from ury.ury.api.bill import BILL_FORMAT


def refresh_bill_format():
	with open(frappe.get_app_path("ury", "templates", "print_formats", "ury_jp_bill.html"), encoding="utf-8") as f:
		html = f.read()
	if frappe.db.exists("Print Format", BILL_FORMAT):
		if frappe.db.get_value("Print Format", BILL_FORMAT, "html") != html:
			frappe.db.set_value("Print Format", BILL_FORMAT, "html", html)
		return
	frappe.get_doc(
		{
			"doctype": "Print Format",
			"name": BILL_FORMAT,
			"doc_type": "POS Invoice",
			"module": "URY",
			"custom_format": 1,
			"print_format_type": "Jinja",
			"html": html,
			"margin_top": 0,
			"margin_bottom": 0,
			"margin_left": 0,
			"margin_right": 0,
			"default_print_language": "ja",
		}
	).insert(ignore_permissions=True)
