# Copyright (c) 2023, Tridz Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class URYRestaurant(Document):
    def validate(self):
        self.refuse_price_mode_change_with_open_orders()

    def refuse_price_mode_change_with_open_orders(self):
        """The price mode decides how every bill of the restaurant is calculated, and a bill keeps the mode it was made
        in: with an open order (not paid, not cancelled) on the books a change would leave bills of the other mode
        in the shop. Pay or cancel them first (docs/design/tax-inclusive-mode.md)."""
        if self.is_new() or not self.has_value_changed("price_mode"):
            return
        before = self.get_doc_before_save()
        if (before and before.price_mode or "Tax Exclusive") == (self.price_mode or "Tax Exclusive"):
            return  # empty and Tax Exclusive are the same mode
        open_orders = frappe.db.count("POS Invoice", {"restaurant": self.name, "docstatus": 0})
        if open_orders:
            frappe.throw(
                _("The price mode cannot be changed while {0} order(s) are not paid. Pay or cancel them first.").format(open_orders),
                title=_("Price Mode"),
            )
