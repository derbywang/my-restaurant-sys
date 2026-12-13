"""The fields of the bill 「URY JP Bill」 on the standard doctypes: the state of the band (POS Invoice) and the staff
number (User). A new site gets them from setup_customizations."""

from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from ury.setup_customizations import get_bill_custom_fields


def execute():
	create_custom_fields(get_bill_custom_fields())
