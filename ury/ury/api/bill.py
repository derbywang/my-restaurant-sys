"""The bill handed to the guest before payment in the layout 「URY JP Bill」 (print format of the same name).

Chosen in URY Restaurant > Bill Print Format; the default is the receipt format `URY JP Receipt`, so nothing changes until
it is switched. Only an unpaid bill that is neither a return nor merged with another one gets it: receipts after payment,
return slips and merged bills stay as they are. The amounts are the saved ones; nothing is calculated again here.
"""

import base64
import io
from unicodedata import east_asian_width

import frappe
from frappe.utils import flt, get_datetime

from ury.overrides.pos_invoice import is_inclusive
from ury.printing import bitmap, code128
from ury.ury.api.merged_bill import table_label
from ury.ury.api.receipt import ORDER_TYPES, PRINT_FORMAT as RECEIPT_FORMAT, ReceiptData
from ury.ury.api.service_item import service_item_of
from ury.ury.hooks.ury_bill_change import LABELS, NEW

BILL_FORMAT = "URY JP Bill"
PAPER_DOTS = bitmap.PRINTABLE_MM[58] * bitmap.DOTS_PER_MM  # laid out for the narrow paper (384); 80 mm has room to spare
LOGO_DOTS = (300, 140)
TOPPING_JOINER = "・"  # a topping is a dish of its own named 「dish・topping」
CHOICE_MARK = "●"  # a choice without a price of its own: no amount is printed for it
# the head, on 58 mm paper: font sizes and the room of a value, in CSS px
TEXT_PX = 12
STAFF_ROOM = 61  # the right half of the head, beside the labels
NUMBER_ROOM = 122  # the line of the invoice number across the paper
SMALLEST_NAME_PX = 8  # smaller cannot be read: a longer name may then break


def _restaurant_of(doc):
	restaurant = doc.get("restaurant")
	if not restaurant and doc.get("pos_profile"):
		restaurant = frappe.get_cached_value("POS Profile", doc.pos_profile, "restaurant")
	return restaurant


def _setting(doc, field):
	restaurant = _restaurant_of(doc)
	return frappe.get_cached_doc("URY Restaurant", restaurant).get(field) if restaurant else None


def bill_format_for(doc, print_format):
	"""The format to print `doc` with: `print_format`, or URY JP Bill where the restaurant asked for it."""
	if doc.docstatus != 0 or doc.get("is_return") or doc.get("custom_merged_pos_invoice"):
		return print_format
	if print_format not in (None, "", RECEIPT_FORMAT) or _setting(doc, "bill_print_format") != BILL_FORMAT:
		return print_format
	return BILL_FORMAT


def bill_html(doc, print_format):
	"""The page of the bill in the new layout, or None when the usual format is to be printed. A bill that cannot be drawn
	in the new layout is printed in the usual one: the guest is waiting."""
	try:
		if bill_format_for(doc, print_format) != BILL_FORMAT:
			return None
		return frappe.get_print("POS Invoice", doc.name, BILL_FORMAT, no_letterhead=1)
	except Exception:
		frappe.log_error(title="URY JP Bill", message=frappe.get_traceback())
		return None


def money(amount):
	return "{:,.0f}".format(flt(amount))


def _quantity(qty):
	return format(flt(qty), ",g")


def jp_bill_data(doc):
	"""Everything the print format shows, for a POS Invoice."""
	made_up = doc.flags.get("ury_bill_sample")  # set in memory only, by ury.setup.bill_sample
	if made_up:
		return made_up
	service_item = service_item_of(_restaurant_of(doc))
	dishes = [row for row in doc.items if row.item_code != service_item]
	service = sum(flt(row.amount) for row in doc.items if row.item_code == service_item)
	subtotal = sum(flt(row.amount) for row in dishes)
	total = flt(doc.rounded_total or doc.grand_total)
	if is_inclusive(doc):  # the prices include the tax: none is added to the total
		tax, discount = 0, subtotal + service - total
	else:
		tax, discount = flt(doc.total_taxes_and_charges), flt(doc.discount_amount)
	barcode = _barcode(doc.name)
	posted = get_datetime(f"{doc.posting_date} {doc.posting_time}")
	logo = _logo(_setting(doc, "bill_logo"))
	return ReceiptData(
		{
			"shop_name": _setting(doc, "receipt_trade_name") or doc.company,
			"logo": logo[0] if logo else "",
			"logo_css": _css(logo[1]) if logo else "",
			"table": table_label(doc) or ORDER_TYPES.get(doc.order_type, doc.order_type or ""),
			"pax": doc.get("no_of_pax") or "",
			**head_texts(*_staff(doc.get("waiter")), doc.name),
			"date": posted.strftime("%Y年%m月%d日"),
			"time": posted.strftime("%H:%M"),
			"lines": _lines(dishes),
			"subtotal": money(subtotal),
			"discount": money(discount) if discount > 0.5 else "",
			"tax": money(tax),
			"service": money(service),
			"total": money(total),
			"band": LABELS.get(doc.get("custom_bill_change") or NEW, LABELS[NEW]),
			"barcode": barcode[0] if barcode else "",
			"barcode_width": _css(barcode[1]) if barcode else "",
			"barcode_height": _css(barcode[2]) if barcode else "",
		}
	)


def _css(dots):
	"""A length in CSS that the renderer draws as exactly `dots` dots."""
	return "%.4fpx" % (dots / bitmap.ZOOM)


def head_texts(number, name, invoice):
	"""The staff and the invoice number with the sizes that keep a name and a number each on one line."""
	name_px = _fit(name, STAFF_ROOM)
	return {
		"staff": f"{number} {name}".strip(),
		"staff_number": number,
		"staff_name": name,
		"staff_name_px": max(name_px, SMALLEST_NAME_PX),
		"staff_name_breaks": name_px < SMALLEST_NAME_PX,
		"invoice": invoice,
		"invoice_px": _fit(invoice, NUMBER_ROOM),
	}


def _fit(text, room):
	"""The font size at which `text` is at most `room` wide, never above the size of the other texts."""
	ems = sum(1 if east_asian_width(char) in "WF" else 0.66 for char in text)
	return min(TEXT_PX, int(room / ems)) if ems else TEXT_PX


def _staff(user):
	"""(number, name) of the staff member of the order; the number may be empty. Never the login id."""
	if not user or not frappe.db.exists("User", user):
		return "", ""
	row = frappe.get_cached_doc("User", user)
	name = row.get("full_name") or row.get("first_name") or ""
	number = (row.get("custom_staff_number") or "").strip()
	return number, name


def _lines(rows):
	"""The dishes in the order they were entered, each with its toppings indented below it. Two entries of the same dish
	with the same toppings are one. A topping that does not follow its dish goes below it when the bill has exactly one row
	of a dish that lists it (`Item Add On`); with none or several, it is a line of its own with its whole name."""
	addons = {}
	codes = [row.item_code for row in rows]
	if codes:
		for found in frappe.get_all("Item Add On", filters={"parenttype": "Item", "parent": ["in", codes]}, fields=["parent", "item"]):
			addons.setdefault(found.parent, set()).add(found.item)

	def short(name, dish):
		prefix = dish["name"] + TOPPING_JOINER
		return name[len(prefix):] if name.startswith(prefix) and len(name) > len(prefix) else name

	blocks = []  # [the dish, its toppings]
	apart = []  # the toppings that do not follow their dish
	every_topping = set().union(*addons.values()) if addons else set()
	for row in rows:
		name = row.item_name or row.item_code
		entry = {"code": row.item_code, "name": name, "rate": flt(row.rate), "qty": flt(row.qty), "amount": flt(row.amount)}
		if blocks:
			dish = blocks[-1][0]
			if row.item_code in addons.get(dish["code"], ()) or name.startswith(dish["name"] + TOPPING_JOINER):
				entry["name"] = short(name, dish)
				blocks[-1][1].append(entry)
				continue
		block = [entry, []]
		blocks.append(block)
		if row.item_code in every_topping:
			apart.append(block)

	# after all rows: the dish of a topping may come later than the topping
	for block in apart:
		topping = block[0]
		owners = [other for other in blocks if topping["code"] in addons.get(other[0]["code"], ())]
		if len(owners) == 1:
			blocks.remove(block)
			topping["name"] = short(topping["name"], owners[0][0])
			owners[0][1].append(topping)

	joined = {}
	for dish, toppings in blocks:
		key = (dish["code"], dish["rate"], tuple((t["code"], t["rate"], round(t["qty"] / (dish["qty"] or 1), 3)) for t in toppings))
		known = joined.get(key)
		if known is None:
			joined[key] = [dish, toppings]
			continue
		for line, more in zip([known[0], *known[1]], [dish, *toppings]):
			line["qty"] += more["qty"]
			line["amount"] += more["amount"]

	lines = []
	for dish, toppings in joined.values():
		for indent, line in [(False, dish), *[(True, topping) for topping in toppings]]:
			blank = line["name"].startswith(CHOICE_MARK) and not line["amount"]
			lines.append(
				{"qty": _quantity(line["qty"]), "name": line["name"], "amount": "" if blank else money(line["amount"]), "indent": indent}
			)
	return lines


def _barcode(text):
	try:
		return code128.data_uri(text, PAPER_DOTS)
	except ValueError:
		return None


def _logo(file_url):
	"""(PNG data URI, width in dots) of the logo uploaded on the site, or None (the name is printed instead). The image is
	put into the page itself: the renderer cannot fetch a file of the site."""
	if not file_url:
		return None
	try:
		from PIL import Image

		content = frappe.get_doc("File", {"file_url": file_url}).get_content()
		image = Image.open(io.BytesIO(content if isinstance(content, bytes) else content.encode())).convert("RGBA")
		white = Image.new("RGBA", image.size, (255, 255, 255, 255))
		gray = Image.alpha_composite(white, image).convert("L")
		gray.thumbnail(LOGO_DOTS)
		out = io.BytesIO()
		gray.save(out, "PNG")
		return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode(), gray.width
	except Exception:
		frappe.log_error(title="URY JP Bill: the logo", message=frappe.get_traceback())
		return None
