"""What the band at the foot of the bill says: a first order, an order with additions, or a corrected order.

It is worked out when the order is saved, from the lines before and after, so that every way of changing an order (POS,
floor staff, guests by QR code, the Desk) goes through the same place:

- the first order of a bill: NEW
- more of a dish, or a new dish: ADDED
- less of a dish, a dish gone, or a dish at another price: CORRECTED. It stays CORRECTED.

Notes, printing and payment change nothing. The service charge line is not a dish and is not compared. A split keeps the
state of the bill it was split from. This is only a mark on a paper: nothing here may ever stop an order or a payment.
"""

import frappe
from frappe.utils import flt

from ury.ury.api.service_item import service_item_of

NEW, ADDED, CORRECTED = "", "added", "corrected"
# the words on the paper (the shop is still to confirm the one for CORRECTED)
LABELS = {NEW: "新規", ADDED: "追加", CORRECTED: "訂正"}


def record_bill_change(doc):
	try:
		doc.custom_bill_change = _state(doc)
	except Exception:
		doc.custom_bill_change = NEW
		try:
			frappe.log_error(title="URY bill change", message=frappe.get_traceback())
		except Exception:
			pass  # not even the log may stop the order


def _state(doc):
	# moving lines to a new bill (split) is not a change of the order
	if frappe.flags.get("ury_bill_split") or doc.get("is_return"):
		return doc.get("custom_bill_change") or NEW
	before = doc.get_doc_before_save()
	if before is None or not before.get("items"):
		return doc.get("custom_bill_change") or NEW
	# from the saved bill, not from what was sent with this save: CORRECTED does not go back
	state = before.get("custom_bill_change") or NEW
	if state == CORRECTED:
		return CORRECTED
	service_item = service_item_of(doc.get("restaurant"))
	old_quantities, old_rates = _lines(before, service_item)
	quantities, rates = _lines(doc, service_item)
	fewer = any(quantities.get(code, 0) < quantity for code, quantity in old_quantities.items())
	repriced = any(rates[code] != old_rates[code] for code in old_rates if code in rates)
	if fewer or repriced:
		return CORRECTED
	more = any(quantity > old_quantities.get(code, 0) for code, quantity in quantities.items())
	return ADDED if more else state


def _lines(doc, service_item):
	"""({item_code: quantity}, {item_code: the prices it is ordered at}) of the dishes of a bill."""
	quantities, rates = {}, {}
	for row in doc.get("items"):
		if row.item_code == service_item:
			continue
		quantities[row.item_code] = round(quantities.get(row.item_code, 0) + flt(row.qty), 3)
		rates.setdefault(row.item_code, set()).add(flt(row.rate, 2))
	return quantities, rates
