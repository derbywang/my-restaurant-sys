"""The rules of a return (Credit Note) of a POS Invoice, checked when it is saved and again when it is submitted.

A bill can be given back once. The return is compared with that one original: it says which rows it gives back, at the
price and with the discount they were sold at, and never more than the original has. A return that was cancelled does
not count, so a wrong one can be cancelled and made again.

Not here: several returns of one bill and an adjustment on the last one (planned after the opening).
Tests: ury/overrides/test_return_rules.py.
"""

import frappe
from frappe import _
from frappe.utils import flt

# amounts and quantities are compared with this much room for the arithmetic of floating point numbers
ROOM = 0.005


# The links a sale has to the bills it was merged with or split from. A return is not part of them.
SALE_LINKS = ("custom_merged_pos_invoice", "custom_split_from")
SALE_VALUES = ("custom_split_group", "custom_merged_tables")


def clear_links_of_the_sale(doc):
	"""A return carries none of the merge / split links of the bill it gives back.

	Frappe fills EVERY Link field that points to a POS Invoice with the number of the original when the Desk makes a
	return (frappe/model/mapper.py), not only `return_against`. A return that points to its original as the bill it was
	merged with or split from shows in the order list as a merged and split bill, with the amount of the original added,
	and the receipt and the drawer count the original as its partner. `return_against` is what ties a return to its
	original, and it is not touched. Runs before ERPNext fetches `custom_merged_total` from the linked bill.

	The same goes for what Frappe copies from the original by the name of the field: the split group, the tables put
	together and the copy of the other bill's items. A bill that was merged or split gives them to its return too."""
	if not doc.get("is_return"):
		return
	for fieldname in SALE_LINKS:
		doc.set(fieldname, None)
	doc.set("custom_merged_total", 0)
	for fieldname in SALE_VALUES:
		doc.set(fieldname, None)
	doc.set("custom_merged_pos_invoice_details", [])


def validate_return(doc):
	if not doc.get("is_return"):
		return
	original = original_of(doc)
	check_only_return(doc, original)
	check_rows(doc, original)
	check_discount(doc, original)
	check_amounts(doc, original)


def refuse(message):
	frappe.throw(message, title=_("Return"))


@frappe.whitelist()
def make_sales_return(source_name: str, target_doc: str | None = None):
	"""ERPNext's "Create > Return / Credit Note" of a POS Invoice (override_whitelisted_methods), refused right away for a
	bill that was returned already. Without this the Desk opens a return of nothing (every quantity 0), and an error about
	a document that "is not found", instead of the reason."""
	from erpnext.accounts.doctype.pos_invoice.pos_invoice import make_sales_return as erpnext_make_sales_return

	new = erpnext_make_sales_return(source_name, target_doc)  # checks the permission on the original first
	check_only_return(new, frappe._dict(name=source_name))
	return new


def original_of(doc):
	"""The submitted sale this return gives back."""
	against = doc.get("return_against")
	if not against:
		refuse(_("A return must be made from the original invoice (Create > Return / Credit Note)."))
	original = frappe.get_doc("POS Invoice", against)
	if original.docstatus != 1 or original.get("is_return"):
		refuse(_("{0} is not a submitted sale. Only a submitted sale can be returned.").format(against))
	return original


def check_only_return(doc, original):
	other = frappe.db.get_value(
		"POS Invoice",
		{"return_against": original.name, "is_return": 1, "docstatus": 1, "name": ("!=", doc.get("name") or "")},
	)
	if other:
		refuse(_("{0} has been returned already ({1}). An invoice can be returned only once.").format(original.name, other))


def check_rows(doc, original):
	"""Every row gives back a row of the original, of the same item, unit and price; together never more than was sold."""
	sold = {row.name: row for row in original.get("items")}
	given_back = {}
	for row in doc.get("items"):
		source = sold.get(row.get("pos_invoice_item"))
		if not source or source.item_code != row.item_code:
			refuse(_("Row {0}: this row is not a row of the original invoice. Do not add rows to a return.").format(row.idx))
		if row.uom != source.uom or abs(flt(row.rate) - flt(source.rate)) > ROOM:
			refuse(_("Row {0}: the unit and the price must be those of the original invoice.").format(row.idx))
		given_back[source.name] = given_back.get(source.name, 0) - flt(row.qty)
	for name, quantity in given_back.items():
		if quantity > flt(sold[name].qty) + ROOM:
			refuse(_("{0}: more is returned than was sold.").format(sold[name].item_name))


def check_discount(doc, original):
	"""The discount on the whole bill is the original's. A discount given as an amount cannot be shared out over a part."""
	percentage = flt(original.get("additional_discount_percentage"))
	amount = flt(original.get("discount_amount"))
	if abs(flt(doc.get("additional_discount_percentage")) - percentage) > ROOM or (
		(percentage or amount) and doc.get("apply_discount_on") != original.get("apply_discount_on")
	):
		refuse(_("The discount must be that of the original invoice."))
	if percentage:
		return  # the amount follows from the percentage and the rows that are returned
	if abs(abs(flt(doc.get("discount_amount"))) - amount) > ROOM:
		refuse(_("The discount must be that of the original invoice."))
	if amount and quantities(doc, sign=-1) != quantities(original):
		refuse(_("An invoice with a discount given as an amount can only be returned as a whole."))


def quantities(doc, sign=1):
	result = {}
	for row in doc.get("items"):
		result[row.item_code] = result.get(row.item_code, 0) + sign * flt(row.qty)
	return result


def check_amounts(doc, original):
	"""Net amount, total and the tax of every tax account: not more than the original's."""
	for field in ("net_total", "grand_total", "rounded_total"):
		if abs(flt(doc.get(field))) > abs(flt(original.get(field))) + ROOM:
			refuse(_("The amount of the return is more than that of the original invoice."))
	of_original = tax_by_account(original)
	for account, tax in tax_by_account(doc).items():
		if -tax > of_original.get(account, 0) + ROOM:
			refuse(_("The tax of the return is more than that of the original invoice."))


def tax_by_account(doc):
	result = {}
	for row in doc.get("taxes") or []:
		result[row.account_head] = result.get(row.account_head, 0) + flt(row.tax_amount)
	return result
