"""The Japanese receipt (docs/design/jp-tax-design.md 4.6, J1-J3, J6, J9, J10) and the three
ways to print it. Run on the test site only (see docs/testing/test-site.md)."""

from unittest import mock

import frappe

from ury.setup.jp_tax import RECEIPT_FORMAT, apply_receipt_format, refresh_receipt_format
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
	pay_with,
	place_order,
)
from ury.ury.api.receipt import is_registration_number


def render(invoice):
	return frappe.get_print("POS Invoice", invoice, RECEIPT_FORMAT, no_letterhead=1)


def text(html):
	"""The visible text of the receipt, one line per table row / block."""
	import re

	html = re.sub(r"<style.*?</style>", "", html, flags=re.S)
	html = re.sub(r"</(tr|div|p)>", "\n", html)
	html = re.sub(r"</t[dh]>", " | ", html)
	return re.sub(r"[ \t]+", " ", re.sub(r"<[^>]+>", "", html))


class TestJPReceipt(URYFlowTestCase):
	def setUp(self):
		super().setUp()
		refresh_receipt_format()
		frappe.db.commit()
		self.original_tax_id = frappe.db.get_value("Company", COMPANY, "tax_id")
		self.addCleanup(self._set_tax_id, self.original_tax_id)
		self._set_tax_id("T1234567890123")
		# the restaurant is a registered invoice issuer for these tests (the default is: not registered)
		self.restaurant_fields = ("invoice_registered", "receipt_trade_name", "receipt_business_name", "receipt_show_business_name")
		self.addCleanup(self._restore_restaurant, frappe.db.get_value("URY Restaurant", RESTAURANT, self.restaurant_fields, as_dict=True))
		self._restaurant(invoice_registered=1)
		open_pos(CASHIER)

	def _restaurant(self, **values):
		for key, value in values.items():
			frappe.db.set_value("URY Restaurant", RESTAURANT, key, value)
		frappe.db.commit()
		frappe.clear_document_cache("URY Restaurant", RESTAURANT)
		frappe.clear_cache()

	def _restore_restaurant(self, before):
		self._restaurant(**before)

	def _return_slip(self):
		from ury.overrides.test_return_tax import ReturnTaxCase
		from ury.setup.test_site import pay_order

		original = pay_order(place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[0]))
		return original, ReturnTaxCase("sale").submit_return(original.name)

	def test_a_return_slip_is_not_a_receipt(self):
		original, ret = self._return_slip()
		out = text(render(ret.name))
		self.assertIn("返品伝票", out)
		self.assertNotIn("領収書", out)
		self.assertIn(f"元の伝票 No. {original.name}", out)
		self.assertIn("返品日", out)
		self.assertIn("返金額（税込）", out)
		self.assertIn(f"¥{abs(ret.rounded_total or ret.grand_total):,.0f}", out)
		self.assertIn("（内）消費税等", out)
		self.assertIn("返金方法：現金", out)
		self.assertNotIn("¥-", out.split("返金額")[1])  # the amounts given back are not printed with a minus
		self.assertNotIn("合計（税込）", out)

	def test_the_return_slip_of_a_restaurant_not_registered_has_no_invoice_wording(self):
		self._restaurant(invoice_registered=0)
		_original, ret = self._return_slip()
		out = text(render(ret.name))
		self.assertIn("返品伝票", out)
		self.assertNotIn("適格", out)
		self.assertNotIn("請求書", out)
		self.assertNotIn("登録番号", out)

	def test_the_sale_itself_is_still_a_receipt(self):
		original, _ret = self._return_slip()
		self.assertIn("領収書", text(render(original.name)))

	def test_a_restaurant_not_registered_prints_no_number_and_no_invoice_wording(self):
		self._restaurant(invoice_registered=0)
		order = place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[0])
		out = text(render(order))
		self.assertNotIn("登録番号", out)  # neither the number nor 「未設定」
		self.assertNotIn("T1234567890123", out)
		self.assertNotIn("適格", out)
		self.assertNotIn("請求書", out)
		self.assertIn("ご請求明細", out)
		self.assertIn("消費税等 10% | ¥100", out)
		self.assertIn("合計（税込） | ¥1,100", out)
		paid = pay_order(order)
		out = text(render(paid.name))
		self.assertIn("領収書", out)
		self.assertNotIn("登録番号", out)

	def test_the_name_lines_follow_the_settings_of_the_restaurant(self):
		self._restaurant(receipt_trade_name="テスト屋号", receipt_business_name="テスト事業者", receipt_show_business_name=1)
		order = place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[0])
		out = text(render(order))
		self.assertIn("テスト屋号", out)
		self.assertIn("テスト事業者", out)
		self.assertIn("登録番号 T1234567890123", out)
		self._restaurant(receipt_show_business_name=0)
		self.assertNotIn("テスト事業者", text(render(order)))

	def _set_tax_id(self, value):
		frappe.db.set_value("Company", COMPANY, "tax_id", value)
		frappe.db.commit()
		frappe.clear_document_cache("Company", COMPANY)

	def test_dine_in_bill_before_payment(self):
		order = place_order(CASHIER, [(FOOD_ITEM, 1), (ALCOHOL_ITEM, 1)], table=TABLES[0])
		out = text(render(order))
		self.assertIn("ご請求明細", out)
		self.assertNotIn("領収書", out)
		self.assertIn("登録番号 T1234567890123", out)
		self.assertIn("店内", out)
		self.assertIn("10%対象（税抜） | ¥1,500", out)
		self.assertIn("消費税等 10% | ¥150", out)
		self.assertIn("合計（税込） | ¥1,650", out)
		self.assertNotIn("お預かり", out)
		self.assertNotIn("※", out)

	def test_take_away_receipt_marks_the_reduced_rate(self):
		order = place_order(CASHIER, [(FOOD_ITEM, 1), (ALCOHOL_ITEM, 1)], table=TABLES[0], order_type="Take Away")
		pay_order(order)
		out = text(render(order))
		self.assertIn("領収書", out)
		self.assertIn("お持ち帰り", out)
		self.assertIn(f"※{FOOD_ITEM}", out)
		self.assertNotIn(f"※{ALCOHOL_ITEM}", out)
		self.assertIn("※8%対象（税抜） | ¥1,000", out)
		self.assertIn("消費税等 8% | ¥80", out)
		self.assertIn("10%対象（税抜） | ¥500", out)
		self.assertIn("消費税等 10% | ¥50", out)
		self.assertIn("合計（税込） | ¥1,630", out)
		self.assertIn("お預かり | ¥1,630", out)
		self.assertIn("※は軽減税率対象", out)

	def test_a_discount_is_shown_and_the_rates_follow_it(self):
		order = place_order(CASHIER, [(FOOD_ITEM, 1), (ALCOHOL_ITEM, 1)], table=TABLES[0])
		self._enable_discount()
		pay_order(order, discount=10)
		out = text(render(order))
		self.assertIn("割引 | -¥150", out)
		self.assertIn("10%対象 割引後（税抜） | ¥1,350", out)
		self.assertIn("消費税等 10% | ¥135", out)
		self.assertIn("合計（税込） | ¥1,485", out)

	def test_a_tail_amount_is_rounded_down(self):
		original = frappe.db.get_value("Item Price", {"item_code": FOOD_ITEM, "selling": 1}, "price_list_rate")
		frappe.db.sql("update `tabItem Price` set price_list_rate = 333 where item_code = %s and selling = 1", FOOD_ITEM)
		frappe.db.commit()
		self.addCleanup(self._restore_price, original)
		order = place_order(CASHIER, [(FOOD_ITEM, 3)], table=TABLES[0], order_type="Take Away")
		out = text(render(order))
		self.assertIn("8%対象（税抜） | ¥999", out)
		self.assertIn("消費税等 8% | ¥79", out)
		self.assertIn("合計（税込） | ¥1,078", out)

	def test_a_merged_bill_adds_the_rates_of_both_invoices(self):
		from ury.ury_pos.api import merge_bills

		first = place_order(CASHIER, [(FOOD_ITEM, 1), (ALCOHOL_ITEM, 1)], table=TABLES[0])
		second = place_order(CAPTAIN, [(FOOD_ITEM, 1)], table=TABLES[1], order_type="Take Away")
		with as_user(CASHIER):
			merge_bills(first, second)
		out = text(render(first))
		self.assertIn(first, out)
		self.assertIn(second, out)
		# 1,500 at 10% (dine-in) + 1,000 at 8% (take-away)
		self.assertIn("10%対象（税抜） | ¥1,500", out)
		self.assertIn("消費税等 10% | ¥150", out)
		self.assertIn("※8%対象（税抜） | ¥1,000", out)
		self.assertIn("消費税等 8% | ¥80", out)
		self.assertIn("合計（税込） | ¥2,730", out)

	def _bill(self):
		from ury.setup.cashless import apply_cashless_payments

		apply_cashless_payments()
		frappe.db.commit()
		return place_order(CASHIER, [(FOOD_ITEM, 1), (ALCOHOL_ITEM, 1)], table=TABLES[0])  # 1,650

	def test_a_card_payment_prints_the_method_and_no_change_lines(self):
		order = self._bill()
		pay_with(order, [("クレジットカード", 1650)])
		out = text(render(order))
		self.assertIn("クレジットカード | ¥1,650", out)
		self.assertNotIn("お預かり", out)
		self.assertNotIn("お釣り", out)

	def test_cash_and_a_wallet_print_both(self):
		order = self._bill()
		pay_with(order, [("Cash", 1000), ("PayPay", 650)])
		out = text(render(order))
		self.assertIn("PayPay | ¥650", out)
		self.assertIn("お預かり（現金） | ¥1,000", out)
		self.assertNotIn("お釣り", out)

	def test_change_is_printed_with_the_cash_handed_over(self):
		order = self._bill()
		pay_with(order, [("Cash", 1200), ("クレジットカード", 600)])
		out = text(render(order))
		self.assertIn("クレジットカード | ¥600", out)
		self.assertIn("お預かり（現金） | ¥1,200", out)
		self.assertIn("お釣り | ¥150", out)

	def test_data_without_the_payment_fields_prints_no_template_error(self):
		"""New template with older data (code and migrate out of step): no error text on the receipt."""
		from ury.ury.api.receipt import jp_receipt_data

		order = self._bill()
		pay_with(order, [("Cash", 2000)])
		doc = frappe.get_doc("POS Invoice", order)
		data = jp_receipt_data(doc)
		for key in ("cashless", "cash_received", "cash_label", "change", "subtotal"):
			data.pop(key)
		path = frappe.get_app_path("ury", "templates", "print_formats", "ury_jp_receipt.html")
		with open(path, encoding="utf-8") as f:
			template = f.read()
		out = text(frappe.render_template(template, {"doc": doc, "jp_receipt_data": lambda d: data}))
		self.assertNotIn("no such element", out)
		self.assertNotIn("Undefined", out)
		self.assertIn("小計（税抜） | |", out)  # printed fields that are missing print as empty
		self.assertIn("合計（税込）", out)

	def test_the_site_date_format_does_not_change_the_receipt(self):
		"""The receipt formats its date itself: changing System Settings.date_format leaves it alone."""
		order = self._bill()
		pay_with(order, [("Cash", 2000)])
		previous = frappe.db.get_single_value("System Settings", "date_format")

		def restore():
			frappe.db.set_single_value("System Settings", "date_format", previous)
			frappe.db.commit()
			frappe.clear_cache()

		self.addCleanup(restore)
		outs = []
		for date_format in ("dd-mm-yyyy", "yyyy-mm-dd", "mm/dd/yyyy"):
			frappe.db.set_single_value("System Settings", "date_format", date_format)
			frappe.clear_cache()
			outs.append(text(render(order)))
		self.assertEqual(outs[0], outs[1])
		self.assertEqual(outs[1], outs[2])
		self.assertRegex(outs[0], r"\d{4}年\d{2}月\d{2}日 \d{2}:\d{2}")

	def test_cash_only_keeps_the_plain_label(self):
		order = self._bill()
		pay_with(order, [("Cash", 2000)])
		out = text(render(order))
		self.assertIn("お預かり | ¥2,000", out)
		self.assertIn("お釣り | ¥350", out)
		self.assertNotIn("お預かり（現金）", out)

	def test_a_merged_bill_adds_the_payments_of_both_invoices_by_method(self):
		from ury.ury_pos.api import merge_bills

		first = self._bill()
		second = place_order(CAPTAIN, [(FOOD_ITEM, 1)], table=TABLES[1], order_type="Take Away")  # 1,080
		with as_user(CASHIER):
			merge_bills(first, second)
		pay_with(first, [("クレジットカード", 2000), ("Cash", 730)], expected_total=2730)
		out = text(render(first))
		self.assertEqual(out.count("クレジットカード | ¥2,000"), 1)
		self.assertIn("お預かり（現金） | ¥730", out)

	def test_a_missing_or_wrong_registration_number_still_prints(self):
		order = place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[0])
		for value in (None, "", "1234567890123", "T123"):
			self._set_tax_id(value)
			out = text(render(order))
			self.assertIn("登録番号 未設定", out)
			self.assertIn("合計（税込） | ¥1,100", out)
		self.assertTrue(is_registration_number("T1234567890123"))
		self.assertFalse(is_registration_number("T12345678901234"))

	def test_saved_amounts_are_printed_when_a_new_calculation_differs(self):
		order = place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[0])
		row = frappe.db.get_value("Sales Taxes and Charges", {"parent": order, "tax_amount": [">", 0]}, "name")
		frappe.db.set_value("Sales Taxes and Charges", row, "tax_amount_after_discount_amount", 101)
		before = frappe.db.count("Error Log", {"method": ["like", "Receipt:%"]})
		out = text(render(order))
		self.assertIn("消費税等 10% | ¥101", out)  # the saved amount
		self.assertEqual(frappe.db.count("Error Log", {"method": ["like", "Receipt:%"]}), before + 1)

	def test_no_error_log_when_everything_agrees(self):
		order = place_order(CASHIER, [(FOOD_ITEM, 1), (ALCOHOL_ITEM, 2)], table=TABLES[0], order_type="Take Away")
		before = frappe.db.count("Error Log", {"method": ["like", "Receipt:%"]})
		render(order)
		self.assertEqual(frappe.db.count("Error Log", {"method": ["like", "Receipt:%"]}), before)

	# --- the three ways to print -------------------------------------------------

	def test_the_pos_profile_uses_the_receipt_format(self):
		changed = apply_receipt_format()
		self.assertEqual(frappe.db.get_value("POS Profile", POS_PROFILE, "print_format"), RECEIPT_FORMAT)
		self.assertNotIn(POS_PROFILE, apply_receipt_format()["changed"])  # idempotent
		self.assertIsInstance(changed["changed"], list)

	def test_qz_tray_gets_the_receipt_html(self):
		"""QZ Tray: the POS fetches the HTML with frappe.www.printview.get_html_and_style."""
		from frappe.www.printview import get_html_and_style

		order = place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[0])
		with as_user(CASHIER):
			html = get_html_and_style(
				doc="POS Invoice", name=order, print_format=RECEIPT_FORMAT, no_letterhead=1
			)["html"]
		self.assertIn("ご請求明細", html)
		self.assertIn("合計（税込）", html)

	def test_network_printing_uses_the_receipt_format(self):
		"""Network printer: `select_network_printer` takes the format of the POS Profile (or the
		one the POS sends) and hands it to `network_printing`, which renders it with
		frappe.get_print (the PDF itself needs wkhtmltopdf and a CUPS server, so it is not made here)."""
		from ury.ury.api import ury_print

		order = place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[0])
		apply_receipt_format()
		with as_user(CASHIER), mock.patch.object(ury_print.frappe, "get_all", return_value=["printer"]):
			with mock.patch.object(ury_print, "network_printing") as network:
				ury_print.select_network_printer(POS_PROFILE, order)
				self.assertEqual(network.call_args.args[3], RECEIPT_FORMAT)
				ury_print.select_network_printer(POS_PROFILE, order, print_format="Other Format")
				self.assertEqual(network.call_args.args[3], "Other Format")

	def test_websocket_printing_sends_the_receipt_format(self):
		"""Websocket print: the POS Invoice page publishes the format name; the print page
		renders it with get_html_and_style (as QZ above)."""
		from ury.ury.api.ury_print import print_pos_page

		order = place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[0])
		with as_user(CASHIER), mock.patch("frappe.publish_realtime") as publish:
			print_pos_page("POS Invoice", order, RECEIPT_FORMAT)
		self.assertEqual(publish.call_args.args[1]["data"]["print_format"], RECEIPT_FORMAT)

	def _enable_discount(self):
		original = frappe.db.get_value("POS Profile", POS_PROFILE, ["apply_discount_on", "custom_enable_discount"])
		frappe.db.set_value("POS Profile", POS_PROFILE, {"apply_discount_on": "Net Total", "custom_enable_discount": 1})
		frappe.db.commit()
		frappe.clear_document_cache("POS Profile", POS_PROFILE)
		self.addCleanup(self._restore_discount, *original)

	def _restore_discount(self, apply_on, enabled):
		frappe.db.set_value("POS Profile", POS_PROFILE, {"apply_discount_on": apply_on, "custom_enable_discount": enabled})
		frappe.db.commit()
		frappe.clear_document_cache("POS Profile", POS_PROFILE)

	def _restore_price(self, original):
		frappe.db.sql(
			"update `tabItem Price` set price_list_rate = %s where item_code = %s and selling = 1", (original, FOOD_ITEM)
		)
		frappe.db.commit()
