"""A made-up bill 「URY JP Bill」 to look at, or to print on the shop's printer and scan its barcode. Nothing of the shop is
read and nothing is written to the database; every name on it is invented.

    bench --site <site> execute ury.setup.bill_sample.run --kwargs '{"folder": "/tmp/bill-sample"}'
    bench --site <site> execute ury.setup.bill_sample.run --kwargs '{"address": "<printer IP>"}'

With `folder` the three states of the band are written there as PNG (58 mm). With `address` one bill is printed (the drawer
stays shut); `band` is new / added / corrected, `invoice` the number in the barcode, `protocol` epos or escpos."""

import os

import frappe

from ury.printing import bitmap, service
from ury.ury.api import bill
from ury.ury.api.receipt import ReceiptData
from ury.ury.hooks.ury_bill_change import ADDED, CORRECTED, LABELS, NEW

BANDS = {"new": NEW, "added": ADDED, "corrected": CORRECTED}
PAPER = 58
# (quantity, name, price)
DISHES = (
	(1, "ダミー丼", 1800),
	(1, "ダミー&ターフ", 3200),
	(1, "ダミー&ターフ・●ダミー焼き加減", 0),
	(1, "ダミー&ターフ・ダミー大盛り", 300),
	(2, "●ダミー限定&特製セット", 1200),
	(2, "●ダミー限定&特製セット・ダミー水", 0),
	(1, "ダミーの非常に長い品名のステーキ重と味噌汁と小鉢の欲張りセット大盛り", 4800),
)


def sample_data(band="new", invoice="INV-000001"):
	rows = [frappe._dict(item_code=name, item_name=name, qty=qty, rate=rate, amount=qty * rate) for qty, name, rate in DISHES]
	subtotal = sum(row.amount for row in rows)
	service_charge = subtotal * 5 // 100
	barcode = bill._barcode(invoice)
	return ReceiptData(
		{
			"shop_name": "ダミー食堂", "logo": "", "table": "C11", "pax": 2, **bill.head_texts("12", "ダミー太郎", invoice),
			"date": "2026年06月08日", "time": "18:27", "lines": bill._lines(rows), "subtotal": bill.money(subtotal), "discount": "",
			"tax": "0", "service": bill.money(service_charge), "total": bill.money(subtotal + service_charge),
			"band": LABELS[BANDS[band]],
			"barcode": barcode[0] if barcode else "",
			"barcode_width": bill._css(barcode[1]) if barcode else "",
			"barcode_height": bill._css(barcode[2]) if barcode else "",
		}
	)


def sample_html(band="new", invoice="INV-000001"):
	"""The page exactly as the POS prints it (the print format and the page Frappe puts around it), with the made-up data.
	The invoice exists in memory only. The site must have been migrated (the print format URY JP Bill)."""
	doc = frappe.new_doc("POS Invoice")
	doc.name = invoice
	doc.flags.ury_bill_sample = sample_data(band, invoice)
	return frappe.get_print("POS Invoice", invoice, bill.BILL_FORMAT, doc=doc, no_letterhead=1)


def run(folder=None, address=None, band="new", invoice="INV-000001", protocol="epos", paper=PAPER):
	paper = int(paper)
	if folder:
		from PIL import Image

		os.makedirs(folder, exist_ok=True)
		for name in BANDS:
			bits, width_bytes, height = bitmap.receipt_raster(sample_html(name, invoice), paper)
			Image.frombytes("1", (width_bytes * 8, height), bytes(b ^ 0xFF for b in bits)).save(os.path.join(folder, f"bill-{name}-{paper}.png"))
	if not address:
		return {"ok": True, "message": ""}
	config = service.PrinterConfig(address=address, protocol=protocol, paper_mm=paper, has_drawer=False)
	result = service.send(config, html=sample_html(band, invoice), pulse=False)
	return {"ok": result.ok, "message": result.message}
