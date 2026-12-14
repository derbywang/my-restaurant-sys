# Run on the test site (writes data; a trial site first):
# bench --site ury-test.localhost run-tests --module ury.ury.api.test_bill
"""The bill before payment 「URY JP Bill」: the band 新規 / 追加 / 訂正 by every way an order is changed, the service charge
item, which invoices get the layout, and what is printed. All names are made up."""

import os
from unittest.mock import patch

import frappe
from frappe.utils import flt

from ury.printing import bitmap
from ury.setup.bill_format import refresh_bill_format
from ury.setup.test_site import (
	ALCOHOL_ITEM,
	CAPTAIN,
	CASHIER,
	COMPANY,
	FOOD_ITEM,
	POS_PROFILE,
	RESTAURANT,
	TABLES,
	URYFlowTestCase,
	as_user,
	open_pos,
	pay_order,
	place_order,
	print_bill,
)
from ury.ury.api import bill
from ury.ury.api import receipt_print as rp
from ury.ury.api.self_ordering import add_customer_items
from ury.ury.api.test_receipt import text
from ury.ury.api.test_self_ordering_table import SelfOrderingCase
from ury.ury.doctype.ury_order.ury_order import split_bill
from ury.ury.hooks import ury_bill_change
from ury.ury_pos.api import merge_bills

SERVICE = ALCOHOL_ITEM  # stands in for the 1-yen service charge item (no item is created on the site)


def state(invoice):
	return frappe.db.get_value("POS Invoice", invoice, "custom_bill_change") or ""


def set_restaurant(case, **values):
	before = frappe.db.get_value("URY Restaurant", RESTAURANT, list(values), as_dict=True)

	def write(new):
		frappe.db.set_value("URY Restaurant", RESTAURANT, new)
		frappe.db.commit()
		frappe.clear_document_cache("URY Restaurant", RESTAURANT)

	case.addCleanup(write, dict(before))
	write(values)


class BillCase(URYFlowTestCase):
	def setUp(self):
		super().setUp()
		refresh_bill_format()
		frappe.db.commit()
		set_restaurant(self, service_charge_item=SERVICE)
		self.opening = open_pos(CASHIER)


class TestTheBand(BillCase):
	remove_items = 1  # so that a dish can be taken back

	def order(self, items, invoice=None, user=CASHIER, table=TABLES[0]):
		return place_order(user, items, table=table, invoice=invoice)

	def test_the_first_order_is_new_and_printing_changes_nothing(self):
		invoice = self.order([(FOOD_ITEM, 1)])
		self.assertEqual(state(invoice), "")
		print_bill(invoice)
		self.order([(FOOD_ITEM, 1)], invoice)  # saved again without a change
		self.assertEqual(state(invoice), "")

	def test_more_from_the_register_and_from_the_floor_is_added(self):
		for user in (CASHIER, CAPTAIN):
			with self.subTest(user=user):
				table = TABLES[0] if user == CASHIER else TABLES[1]
				invoice = self.order([(FOOD_ITEM, 1)], user=user, table=table)
				self.order([(FOOD_ITEM, 2)], invoice, user=user, table=table)
				self.assertEqual(state(invoice), "added")

	def test_taking_back_is_corrected_and_stays_so(self):
		invoice = self.order([(FOOD_ITEM, 2)])
		self.order([(FOOD_ITEM, 1)], invoice)
		self.assertEqual(state(invoice), "corrected")
		self.order([(FOOD_ITEM, 3)], invoice)
		self.assertEqual(state(invoice), "corrected")

	def test_another_price_is_corrected(self):
		invoice = self.order([(FOOD_ITEM, 1)])
		price_list = frappe.db.get_value("POS Invoice", invoice, "selling_price_list")
		price = frappe.db.get_value("Item Price", {"item_code": FOOD_ITEM, "price_list": price_list}, ["name", "price_list_rate"], as_dict=True)

		def set_price(value):
			frappe.db.set_value("Item Price", price.name, "price_list_rate", value)
			frappe.db.commit()

		self.addCleanup(set_price, price.price_list_rate)
		set_price(flt(price.price_list_rate) + 100)
		self.order([(FOOD_ITEM, 2)], invoice)
		self.assertEqual(state(invoice), "corrected")

	def test_the_service_charge_is_not_an_addition_nor_a_correction(self):
		invoice = self.order([(FOOD_ITEM, 1)])
		self.order([(FOOD_ITEM, 1), (SERVICE, 250)], invoice)
		self.assertEqual(state(invoice), "")
		self.order([(FOOD_ITEM, 1), (SERVICE, 100)], invoice)
		self.assertEqual(state(invoice), "")

	def test_a_split_keeps_the_state_of_the_bill(self):
		invoice = self.order([(FOOD_ITEM, 1)])
		self.order([(FOOD_ITEM, 3)], invoice)
		print_bill(invoice)
		row = frappe.db.get_value("POS Invoice Item", {"parent": invoice, "item_code": FOOD_ITEM}, "name")
		with as_user(CASHIER):
			part = split_bill(invoice, [{"name": row, "qty": 1}])["new_invoice"]
		self.assertEqual((state(invoice), state(part)), ("added", "added"))

	def test_merging_two_bills_changes_neither(self):
		first = self.order([(FOOD_ITEM, 1)])
		second = self.order([(FOOD_ITEM, 1)], table=TABLES[1])
		self.order([(FOOD_ITEM, 2)], second, table=TABLES[1])
		with as_user(CASHIER):
			merge_bills(first, second)
		self.assertEqual((state(first), state(second)), ("", "added"))

	def test_a_return_is_saved_as_before(self):
		from erpnext.controllers.sales_and_purchase_return import make_return_doc

		paid = pay_order(self.order([(FOOD_ITEM, 1)]))
		returned = make_return_doc("POS Invoice", paid.name)
		returned.pos_profile = POS_PROFILE
		returned.set("payments", [])
		returned.calculate_taxes_and_totals()
		returned.append("payments", {"mode_of_payment": "Cash", "amount": returned.rounded_total or returned.grand_total})
		returned.insert(ignore_permissions=True)
		self.assertEqual(returned.get("custom_bill_change") or "", "")

	def test_whatever_goes_wrong_the_order_is_saved(self):
		invoice = self.order([(FOOD_ITEM, 1)])
		self.order([(FOOD_ITEM, 2)], invoice)
		logs = frappe.db.count("Error Log", {"method": "URY bill change"})
		with patch.object(ury_bill_change, "_state", side_effect=RuntimeError("broken on purpose")):
			self.order([(FOOD_ITEM, 3)], invoice)
		self.assertEqual(frappe.db.get_value("POS Invoice Item", {"parent": invoice}, "qty"), 3)
		self.assertEqual(state(invoice), "")
		self.assertGreater(frappe.db.count("Error Log", {"method": "URY bill change"}), logs)
		# not even the log
		with patch.object(ury_bill_change, "_state", side_effect=RuntimeError("x")), patch.object(frappe, "log_error", side_effect=RuntimeError("y")):
			self.order([(FOOD_ITEM, 4)], invoice)
		self.assertEqual(frappe.db.get_value("POS Invoice Item", {"parent": invoice}, "qty"), 4)

	def test_payment_goes_through_and_keeps_the_state(self):
		invoice = self.order([(FOOD_ITEM, 1)])
		self.order([(FOOD_ITEM, 2)], invoice)
		self.assertEqual(pay_order(invoice).docstatus, 1)
		self.assertEqual(state(invoice), "added")


class TestTheBandByQRCode(SelfOrderingCase):
	def setUp(self):
		super().setUp()
		set_restaurant(self, service_charge_item=SERVICE)

	def add(self, session, quantity=1):
		return add_customer_items(session, [{"item": FOOD_ITEM, "qty": quantity}])["invoice"]

	def test_the_first_order_of_a_guest_is_new_and_the_next_is_added(self):
		self.staff_open()
		session = self.scan()
		invoice = self.add(session)
		self.assertEqual(state(invoice), "")
		self.add(session)
		self.assertEqual(state(invoice), "added")

	def test_a_guest_adds_to_the_order_the_staff_took(self):
		self.staff_open()
		invoice = place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[0])
		self.assertEqual(self.add(self.scan()), invoice)
		self.assertEqual(state(invoice), "added")


class TestCorrectingTheServiceCharge(BillCase):
	"""Nobody takes dishes back here (`remove_items` off); a wrong service charge can still be put right at the register."""

	remove_items = 0

	def order(self, items, invoice=None, user=CASHIER):
		return place_order(user, items, table=TABLES[0], invoice=invoice)

	def quantity(self, invoice, item):
		return sum(frappe.get_all("POS Invoice Item", filters={"parent": invoice, "item_code": item}, pluck="qty"))

	def test_the_cashier_lowers_and_removes_it_before_and_after_printing(self):
		for printed in (False, True):
			with self.subTest(printed=printed):
				frappe.db.delete("POS Invoice", {"docstatus": 0})
				frappe.db.commit()
				invoice = self.order([(FOOD_ITEM, 2), (SERVICE, 250)])
				if printed:
					print_bill(invoice)
				self.order([(FOOD_ITEM, 2), (SERVICE, 100)], invoice)
				self.assertEqual(self.quantity(invoice, SERVICE), 100)
				self.order([(FOOD_ITEM, 2)], invoice)
				self.assertEqual(self.quantity(invoice, SERVICE), 0)
				self.assertEqual(state(invoice), "")  # neither an addition nor a correction

	def test_a_dish_still_cannot_be_taken_back_also_not_along_with_it(self):
		invoice = self.order([(FOOD_ITEM, 2), (SERVICE, 250)])
		for items in ([(FOOD_ITEM, 1), (SERVICE, 250)], [(FOOD_ITEM, 1), (SERVICE, 100)], [(SERVICE, 250)]):
			with self.assertRaises(frappe.PermissionError):
				self.order(items, invoice)
		print_bill(invoice)
		with self.assertRaises(frappe.PermissionError):
			self.order([(FOOD_ITEM, 1), (SERVICE, 100)], invoice)
		self.assertEqual((self.quantity(invoice, FOOD_ITEM), self.quantity(invoice, SERVICE)), (2, 250))

	def test_the_floor_staff_cannot_lower_it(self):
		invoice = self.order([(FOOD_ITEM, 1), (SERVICE, 250)], user=CAPTAIN)
		with self.assertRaises(frappe.PermissionError):
			self.order([(FOOD_ITEM, 1), (SERVICE, 100)], invoice, user=CAPTAIN)
		self.assertEqual(self.quantity(invoice, SERVICE), 250)


class TestTheHeadFitsTheNarrowPaper(BillCase):
	def test_a_name_and_a_number_are_made_smaller_not_broken(self):
		short = bill.head_texts("12", "ダミー太郎", "INV-000001")
		self.assertEqual((short["staff"], short["staff_name_px"], short["invoice_px"]), ("12 ダミー太郎", 12, 12))
		long = bill.head_texts("", "ダミー長沼太郎", "ACC-PSINV-2026-00001")
		self.assertEqual((long["staff"], long["staff_name_px"], long["staff_name_breaks"]), ("ダミー長沼太郎", 8, False))
		self.assertEqual(long["invoice_px"], 9)
		self.assertTrue(bill.head_texts("1", "ダミー" * 6, "INV-000001")["staff_name_breaks"])


class TestTheSampleForThePrinter(BillCase):
	def test_the_three_samples_are_drawn_without_anything_of_the_shop(self):
		import tempfile

		from ury.setup import bill_sample

		with tempfile.TemporaryDirectory() as folder:
			result = bill_sample.run(folder=folder)
			self.assertEqual(sorted(os.listdir(folder)), ["bill-added-58.png", "bill-corrected-58.png", "bill-new-58.png"])
			self.assertTrue(result["ok"])
		data = bill_sample.sample_data("added")
		self.assertEqual((data["shop_name"], data["invoice"], data["band"]), ("ダミー食堂", "INV-000001", "追加"))
		self.assertTrue(data["barcode"])
		pages = []
		with patch.object(rp.service, "send", lambda config, html=None, **kwargs: pages.append((config, html)) or rp.service.Result(True)):
			self.assertTrue(bill_sample.run(address="192.0.2.1", band="new")["ok"])
		config, html = pages[0]
		self.assertEqual((config.paper_mm, config.has_drawer), (58, False))
		self.assertIn("ダミー食堂", text(html))
		self.assertNotIn(COMPANY, html)


class TestTheKitchen(BillCase):
	def tickets(self, invoice):
		return frappe.get_all(
			"URY KOT Items",
			filters={"parent": ["in", frappe.get_all("URY KOT", filters={"invoice": invoice}, pluck="name") or [""]]},
			pluck="item",
		)

	def test_the_service_charge_has_no_ticket_and_no_alert(self):
		from ury.ury.api import kitchen_check

		branch = frappe.db.get_value("URY Restaurant", RESTAURANT, "branch")
		# whatever units there are: a dish that no unit makes would be named; the service charge never is
		self.assertEqual(kitchen_check.items_without_kitchen(branch, [SERVICE]), [])
		with patch.object(kitchen_check, "announce_no_kitchen") as alert:
			invoice = place_order(CASHIER, [(FOOD_ITEM, 1), (SERVICE, 250)], table=TABLES[0])
		self.assertEqual(self.tickets(invoice), [FOOD_ITEM])
		self.assertNotIn(SERVICE, str(alert.call_args_list))


class TestWhichBillGetsTheLayout(BillCase):
	def test_nothing_changes_until_the_restaurant_asks_for_it(self):
		invoice = frappe.get_doc("POS Invoice", place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[0]))
		for setting in ("URY JP Receipt", ""):
			set_restaurant(self, bill_print_format=setting)
			self.assertEqual(bill.bill_format_for(invoice, "URY JP Receipt"), "URY JP Receipt")
			self.assertIsNone(bill.bill_html(invoice, "URY JP Receipt"))

	def test_only_an_unpaid_bill_that_is_not_merged_or_returned(self):
		set_restaurant(self, bill_print_format="URY JP Bill")
		first = place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[0])
		second = place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[1])
		doc = frappe.get_doc("POS Invoice", first)
		self.assertEqual(bill.bill_format_for(doc, "URY JP Receipt"), "URY JP Bill")
		self.assertEqual(bill.bill_format_for(doc, "A format of the shop"), "A format of the shop")
		with as_user(CASHIER):
			merge_bills(first, second)
		self.assertEqual(bill.bill_format_for(frappe.get_doc("POS Invoice", first), "URY JP Receipt"), "URY JP Receipt")
		paid = pay_order(place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[2]))
		self.assertEqual(bill.bill_format_for(paid, "URY JP Receipt"), "URY JP Receipt")
		paid.is_return, paid.docstatus = 1, 0
		self.assertEqual(bill.bill_format_for(paid, "URY JP Receipt"), "URY JP Receipt")

	def printed(self, invoice):
		pages = []
		with patch.object(rp, "printer_config_for", lambda branch: object()), patch.object(
			rp.service, "send", lambda config, html=None, **kwargs: pages.append(html) or rp.service.Result(True)
		), as_user(CASHIER):
			rp.print_bill(invoice, "URY JP Receipt")
		return text(pages[0])

	def test_the_printer_gets_the_new_bill_then_the_usual_receipt(self):
		set_restaurant(self, bill_print_format="URY JP Bill")
		invoice = place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[0])
		page = self.printed(invoice)
		for word in ("卓番", "人数", "担当", "伝票No", "メニュー名", "小　計", "外　税", "サービス料", "合　計", "** 新規 **", invoice):
			self.assertIn(word, page)
		self.assertNotIn("{{", page)
		pay_order(invoice)
		self.assertIn("領収書", self.printed(invoice))

	def test_a_bill_that_cannot_be_drawn_is_printed_the_usual_way(self):
		set_restaurant(self, bill_print_format="URY JP Bill")
		invoice = place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[0])
		with patch.object(bill, "jp_bill_data", side_effect=RuntimeError("broken on purpose")):
			self.assertIn("ご請求明細", self.printed(invoice))


def made_up_bill(**values):
	"""An invoice in memory with made-up dishes (nothing is saved)."""

	def row(name, qty, rate, code=None):
		return {"item_code": code or name, "item_name": name, "qty": qty, "rate": rate, "amount": qty * rate}

	rows = [
		row("ダミー丼", 1, 1800),
		row("ダミー&ターフ", 1, 3200),
		row("ダミー&ターフ・●ダミー焼き加減", 1, 0),
		row("ダミー&ターフ・ダミー大盛り", 1, 300),
		row("ダミーセット", 2, 1200),
		row("ダミーセット・ダミー水", 2, 0),
		row("ダミーの非常に長い品名のステーキ重と味噌汁の欲張りセット", 1, 4800),
		row("ダミー丼", 1, 1800),
		row("サービス料", 725, 1, code=SERVICE),
	]
	total = sum(r["amount"] for r in rows)
	return frappe.get_doc(
		{
			"doctype": "POS Invoice", "name": "INV-000001", "company": COMPANY, "restaurant": RESTAURANT,
			"pos_profile": POS_PROFILE, "restaurant_table": TABLES[0], "order_type": "Dine In", "no_of_pax": 2,
			"waiter": CAPTAIN, "posting_date": "2026-06-08", "posting_time": "18:27:00", "docstatus": 0,
			"grand_total": total, "rounded_total": total, "items": rows, **values,
		}
	)


class TestAToppingApartFromItsDish(BillCase):
	"""An edited line used to move to the end of the order, so a topping came before its dish or after another one."""

	TOPPINGS = {"ダミー丼": ["ダミー丼・わさび", "ダミー丼・大盛り"]}

	def lines(self, *names):
		rows = [
			frappe._dict(item_code=name, item_name=name, qty=1, rate=100, amount=100 * (name != "ダミー丼・わさび"))
			for name in names
		]
		links = [frappe._dict(parent=dish, item=item) for dish, items in self.TOPPINGS.items() for item in items]
		with patch.object(bill.frappe, "get_all", lambda *args, **kwargs: links):
			return [(line["name"], line["indent"]) for line in bill._lines(rows)]

	def test_it_goes_below_the_only_row_of_its_dish(self):
		self.assertEqual(
			self.lines("ダミー汁", "ダミー丼・わさび", "ダミー丼", "ダミー丼・大盛り"),
			[("ダミー汁", False), ("ダミー丼", False), ("大盛り", True), ("わさび", True)],
		)
		self.assertEqual(
			self.lines("ダミー丼", "ダミー汁", "ダミー丼・大盛り"),
			[("ダミー丼", False), ("大盛り", True), ("ダミー汁", False)],
		)

	def test_with_two_rows_of_the_dish_or_none_it_keeps_its_whole_name(self):
		self.assertEqual(
			self.lines("ダミー丼", "ダミー丼", "ダミー汁", "ダミー丼・大盛り"),
			[("ダミー丼", False), ("ダミー汁", False), ("ダミー丼・大盛り", False)],
		)
		self.assertEqual(self.lines("ダミー汁", "ダミー丼・大盛り"), [("ダミー汁", False), ("ダミー丼・大盛り", False)])


class TestWhatIsPrinted(BillCase):
	def setUp(self):
		super().setUp()
		number = frappe.db.get_value("User", CAPTAIN, "custom_staff_number")
		self.addCleanup(self._number, number)
		self._number("12")
		p = patch.object(bill, "is_inclusive", lambda doc: True)
		p.start()
		self.addCleanup(p.stop)

	def _number(self, value):
		frappe.db.set_value("User", CAPTAIN, "custom_staff_number", value)
		frappe.db.commit()
		frappe.clear_document_cache("User", CAPTAIN)

	def test_the_lines(self):
		data = bill.jp_bill_data(made_up_bill())
		lines = [(line["qty"], line["name"], line["amount"], line["indent"]) for line in data["lines"]]
		self.assertEqual(
			lines,
			[
				("2", "ダミー丼", "3,600", False),  # the two entries of the same dish are one line
				("1", "ダミー&ターフ", "3,200", False),
				("1", "●ダミー焼き加減", "", True),  # a choice without a price: no amount
				("1", "ダミー大盛り", "300", True),
				("2", "ダミーセット", "2,400", False),
				("2", "ダミー水", "0", True),  # 0 yen says 0
				("1", "ダミーの非常に長い品名のステーキ重と味噌汁の欲張りセット", "4,800", False),
			],
		)

	def test_the_totals_leave_the_service_charge_out_of_the_subtotal(self):
		data = bill.jp_bill_data(made_up_bill())
		self.assertEqual(
			(data["subtotal"], data["tax"], data["service"], data["total"], data["discount"]),
			("14,300", "0", "725", "15,025", ""),
		)
		data = bill.jp_bill_data(made_up_bill(grand_total=14025, rounded_total=14025))
		self.assertEqual((data["discount"], data["total"]), ("1,000", "14,025"))

	def test_the_head_of_the_bill(self):
		data = bill.jp_bill_data(made_up_bill())
		full_name = frappe.db.get_value("User", CAPTAIN, "full_name")
		self.assertEqual(data["staff"], f"12 {full_name}")
		self.assertEqual((data["table"], data["pax"], data["date"], data["time"]), (TABLES[0], 2, "2026年06月08日", "18:27"))
		self.assertEqual((data["logo"], bool(data["barcode"])), ("", True))
		self._number("")
		self.assertEqual(bill.jp_bill_data(made_up_bill())["staff"], full_name)
		self.assertNotIn("@", bill.jp_bill_data(made_up_bill())["staff"])

	def test_the_words_of_the_band(self):
		for state_, word in (("", "新規"), ("added", "追加"), ("corrected", "訂正"), ("unknown", "新規")):
			self.assertEqual(bill.jp_bill_data(made_up_bill(custom_bill_change=state_))["band"], word)

	def test_a_logo_uploaded_on_the_site_is_printed_instead_of_the_name(self):
		import io

		from PIL import Image

		out = io.BytesIO()
		Image.new("RGB", (600, 200), "black").save(out, "PNG")
		file = frappe.get_doc({"doctype": "File", "file_name": "dummy-logo.png", "content": out.getvalue(), "is_private": 1}).insert(ignore_permissions=True)
		self.addCleanup(lambda: (frappe.delete_doc("File", file.name, force=True, ignore_permissions=True), frappe.db.commit()))
		set_restaurant(self, bill_logo=file.file_url)
		data = bill.jp_bill_data(made_up_bill())
		self.assertTrue(data["logo"].startswith("data:image/png;base64,"))
		page = frappe.get_print("POS Invoice", "INV-000001", bill.BILL_FORMAT, doc=made_up_bill(), no_letterhead=1)
		self.assertNotIn('class="shop"', page)

	def test_the_page_fits_both_papers(self):
		page = frappe.get_print("POS Invoice", "INV-000001", bill.BILL_FORMAT, doc=made_up_bill(), no_letterhead=1)
		for paper in (58, 80):
			bits, width_bytes, height = bitmap.receipt_raster(page, paper)
			self.assertEqual(width_bytes * 8, bitmap.printable_dots(paper))
			self.assertGreater(height, 400)
		self.assertNotIn("{{", page)
