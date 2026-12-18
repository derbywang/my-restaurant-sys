"""The owner's daily report without a site: the numbers, the text and the sending.

    cd apps/ury && ../../env/bin/python -W ignore -m unittest ury.ury.owner_report.test_owner_report_core
"""

import unittest
from datetime import datetime

from ury.ury.owner_report import aggregate, message, senders

SECRET = "https://example.invalid/robot/send?key=SECRET-KEY-1234"


def inv(name, total, is_return=0, change=0):
	return {"name": name, "is_return": is_return, "rounded_total": total, "grand_total": total, "change_amount": change}


def pay(parent, mode, amount):
	return {"parent": parent, "mode_of_payment": mode, "amount": amount}


class TestSummarize(unittest.TestCase):
	def test_sales_count_and_average(self):
		data = aggregate.summarize([inv("A", 1100), inv("B", 2200)], [pay("A", "Cash", 1100), pay("B", "Card", 2200)])
		self.assertEqual((data["sales"], data["invoices"], data["average"]), (3300, 2, 1650))
		self.assertTrue(data["self_check_ok"])

	def test_a_return_is_taken_off_the_sales_and_is_not_an_invoice(self):
		data = aggregate.summarize(
			[inv("A", 2200), inv("R", -1100, is_return=1)],
			[pay("A", "Cash", 2200), pay("R", "Cash", -1100)],
		)
		self.assertEqual(data["sales"], 1100)
		self.assertEqual(data["invoices"], 1)  # the return is not counted
		self.assertEqual(data["average"], 2200)  # the invoices before the return, divided by their number
		self.assertEqual(data["returns"], {"count": 1, "total": -1100})
		self.assertEqual(data["by_mode"], [("Cash", 1100)])
		self.assertTrue(data["self_check_ok"])

	def test_the_average_is_before_the_returns_and_rounded_when_printed(self):
		data = aggregate.summarize([inv("A", 1655), inv("B", 1655), inv("R", -1655, is_return=1)], [pay("A", "Cash", 1655), pay("B", "Cash", 1655), pay("R", "Cash", -1655)])
		self.assertEqual((data["sales"], data["invoices"], data["average"]), (1655, 2, 1655))
		data = aggregate.summarize([inv("A", 1655), inv("B", 1656)], [pay("A", "Cash", 1655), pay("B", "Cash", 1656)])
		self.assertEqual(data["average"], 1655.5)
		self.assertEqual(message.yen(data["average"]), "¥1,656")
		self.assertEqual((message.yen(826.5), message.yen(827.5), message.yen(-826.5)), ("¥827", "¥828", "-¥827"))  # half up, not half to even

	def test_the_change_comes_out_of_the_cash_row(self):
		data = aggregate.summarize(
			[inv("A", 1100, change=500)],
			[pay("A", "Cash", 1000), pay("A", "Card", 600)],
			cash_modes={"Cash"},
		)
		self.assertEqual(dict(data["by_mode"]), {"Cash": 500, "Card": 600})
		self.assertTrue(data["self_check_ok"])

	def test_a_mismatch_is_reported(self):
		data = aggregate.summarize([inv("A", 1100)], [pay("A", "Cash", 1000)])
		self.assertFalse(data["self_check_ok"])
		self.assertEqual(data["difference"], -100)

	def test_a_day_without_invoices(self):
		data = aggregate.summarize([], [])
		self.assertEqual((data["sales"], data["invoices"], data["average"]), (0, 0, 0))
		self.assertTrue(data["self_check_ok"])

	def test_the_rounded_total_is_what_counts(self):
		data = aggregate.summarize([{"name": "A", "is_return": 0, "rounded_total": 1000, "grand_total": 1000.4, "change_amount": 0}], [pay("A", "Cash", 1000)])
		self.assertEqual(data["sales"], 1000)

	def test_the_modes_are_listed_biggest_first(self):
		data = aggregate.summarize([inv("A", 300), inv("B", 700)], [pay("A", "Cash", 300), pay("B", "Card", 700)])
		self.assertEqual([m for m, _ in data["by_mode"]], ["Card", "Cash"])


class TestTheBusinessDay(unittest.TestCase):
	def test_from_five_to_five(self):
		self.assertEqual(aggregate.window("2026-12-16", "05:00"), (datetime(2026, 12, 16, 5), datetime(2026, 12, 17, 5)))

	def test_the_default_is_five(self):
		self.assertEqual(aggregate.window("2026-12-16"), (datetime(2026, 12, 16, 5), datetime(2026, 12, 17, 5)))

	def test_an_order_started_at_450_and_paid_at_510_is_a_sale_of_510(self):
		"""The day follows the moment of the payment (posting time), not the start of the order."""
		self.assertEqual(str(aggregate.business_day_of("2026-12-17 04:50:00")), "2026-12-16")  # the start
		self.assertEqual(str(aggregate.business_day_of("2026-12-17 05:10:00")), "2026-12-17")  # the payment

	def test_exactly_at_the_cutoff_is_the_new_day(self):
		self.assertEqual(str(aggregate.business_day_of("2026-12-17 05:00:00")), "2026-12-17")
		self.assertEqual(str(aggregate.business_day_of("2026-12-17 04:59:59")), "2026-12-16")
		start, end = aggregate.window("2026-12-17")
		self.assertTrue(start <= datetime(2026, 12, 17, 5, 0, 0) < end)
		self.assertFalse(start <= datetime(2026, 12, 17, 4, 59, 59) < end)
		self.assertFalse(start <= datetime(2026, 12, 18, 5, 0, 0) < end)  # the border of the next day

	def test_a_day_that_crosses_midnight(self):
		moments = ["2026-12-16 05:00:00", "2026-12-16 23:59:59", "2026-12-17 00:00:00", "2026-12-17 00:30:00", "2026-12-17 04:59:59"]
		self.assertEqual({str(aggregate.business_day_of(m)) for m in moments}, {"2026-12-16"})

	def test_a_cutoff_at_midnight_is_the_calendar_day(self):
		for moment in ("2026-12-16 00:00:00", "2026-12-16 12:00:00", "2026-12-16 23:59:59"):
			self.assertEqual(str(aggregate.business_day_of(moment, "00:00")), "2026-12-16")
		self.assertEqual(aggregate.window("2026-12-16", "00:00"), (datetime(2026, 12, 16), datetime(2026, 12, 17)))
		self.assertEqual(str(aggregate.business_day_of("2026-12-17 00:00:00", "00:00")), "2026-12-17")

	def test_the_last_finished_day(self):
		# 05:30 on the 17th: the 16th has just ended
		self.assertEqual(str(aggregate.previous_business_day(datetime(2026, 12, 17, 5, 30))), "2026-12-16")
		# 02:00 on the 17th: the 16th is still running, the finished day is the 15th
		self.assertEqual(str(aggregate.previous_business_day(datetime(2026, 12, 17, 2, 0))), "2026-12-15")
		self.assertEqual(str(aggregate.previous_business_day(datetime(2026, 12, 17, 23, 59))), "2026-12-16")
		self.assertEqual(str(aggregate.previous_business_day(datetime(2026, 12, 17, 0, 0), "00:00")), "2026-12-16")


class TestTheExactAmounts(unittest.TestCase):
	def test_cash_change_for_1900_paid_with_2000(self):
		data = aggregate.summarize([inv("A", 1900, change=100)], [pay("A", "Cash", 2000)], cash_modes={"Cash"})
		self.assertEqual(data["by_mode"], [("Cash", 1900)])
		self.assertEqual((data["paid"], data["sales"]), (1900, 1900))
		self.assertTrue(data["self_check_ok"])

	def test_sales_1900_and_a_return_of_800(self):
		"""The same rows give the same numbers before and after the closing of the shift: the status of the invoices
		(Paid / Consolidated, Return / Consolidated) is not in the rows at all."""
		invoices = [inv("A", 1900), inv("R", -800, is_return=1)]
		payments = [pay("A", "Cash", 1900), pay("R", "Cash", -800)]
		before = aggregate.summarize(invoices, payments)
		after = aggregate.summarize([dict(i, status="Consolidated") for i in invoices], payments)
		for data in (before, after):
			self.assertEqual((data["sales"], data["invoices"]), (1100, 1))
			self.assertEqual(data["returns"], {"count": 1, "total": -800})
			self.assertTrue(data["self_check_ok"])
		self.assertEqual(before, after)


class TestMessage(unittest.TestCase):
	def report(self, **over):
		data = aggregate.summarize([inv("A", 1100)], [pay("A", "Cash", 1100)])
		data.update({"branch": "B1", "open_shifts": 0, **over})
		return {"day": "2026-12-16", "branches": [data]}

	def test_the_content(self):
		text = message.build(self.report())
		self.assertIn("【日報】2026-12-16（水）05:00〜12-17 05:00", text)
		self.assertIn("売上（税込・返品控除後）　¥1,100", text)
		self.assertIn("伝票　1 件　伝票単価 ¥1,100", text)
		self.assertIn("返品　0 件", text)
		self.assertIn("　Cash　¥1,100", text)
		self.assertNotIn("閉じていない", text)
		self.assertNotIn("B1", text)  # one branch: no label
		self.assertNotIn("ERPNext", text)
		self.assertIn("帳簿（会計記録）が正です", text)

	def test_no_note_on_the_returns_line(self):
		report = self.report(returns={"count": 1, "total": -800})
		line = [l for l in message.build(report).split("\n") if l.startswith("返品")][0]
		self.assertEqual(line, "返品　1 件　-¥800")

	def test_the_time_range_follows_the_cutoff(self):
		report = self.report()
		report["cutoff"] = "06:30"
		self.assertIn("【日報】2026-12-16（水）06:30〜12-17 06:30", message.build(report))
		report["cutoff"] = "00:00"
		self.assertIn("00:00〜12-17 00:00", message.build(report))
		self.assertIn("2026-12-31（木）05:00〜01-01 05:00", message.build({"day": "2026-12-31", "branches": []}))  # over the new year

	def test_no_tax_split_in_v1(self):
		text = message.build(self.report())
		self.assertNotIn("10%", text)
		self.assertNotIn("8%", text)

	def unpaid(self, still=(0, 0), later=(0, 0)):
		part = lambda x: {"count": x[0], "total": x[1]}
		return {"count": still[0] + later[0], "total": still[1] + later[1], "still": part(still), "later": part(later)}

	def test_the_unpaid_orders_are_two_lines(self):
		text = message.build(self.report(unpaid=self.unpaid(still=(2, 3300), later=(1, 1100))))
		self.assertIn("※ 05:00 時点で未会計、現在も未会計：2 件 ¥3,300（草稿・会計待ち）", text)
		self.assertIn("※ 05:00 時点で未会計、その後会計済み（次の営業日の売上）：1 件 ¥1,100", text)

	def test_a_line_with_no_orders_is_not_printed(self):
		only_still = message.build(self.report(unpaid=self.unpaid(still=(1, 1100))))
		self.assertIn("現在も未会計", only_still)
		self.assertNotIn("その後会計済み", only_still)
		only_later = message.build(self.report(unpaid=self.unpaid(later=(1, 1100))))
		self.assertIn("その後会計済み", only_later)
		self.assertNotIn("現在も未会計", only_later)
		self.assertNotIn("未会計", message.build(self.report(unpaid=self.unpaid())))

	def test_the_language_zh(self):
		report = self.report(unpaid=self.unpaid(still=(2, 3300), later=(1, 1100)), open_shifts=1)
		text = message.build(report, "zh")
		for part in ("【日报】2026-12-16（周三）05:00～12-17 05:00", "销售额（含税，已扣退款）　¥1,100", "账单　1 张　每单均价 ¥1,100", "退款　0 张　¥0", "按支付方式", "　Cash　¥1,100", "未结账，目前仍未结账：2 张 ¥3,300（草稿，待结账）", "之后已结账（计入下一营业日）：1 张 ¥1,100", "有 1 个收银班次尚未结班", "以账簿（会计记录）为准"):
			self.assertIn(part, text)
		self.assertNotIn("日報", text)
		self.assertNotIn("伝票", text)
		for old in ("单据", "退货", "・"):
			self.assertNotIn(old, text)  # the words the owner chose against, and no middle dot in the Chinese text

	def test_the_language_is_japanese_unless_it_is_known(self):
		self.assertEqual((message.language(None), message.language(""), message.language("ZH"), message.language(" zh "), message.language("en"), message.language("ja")), ("ja", "ja", "zh", "zh", "ja", "ja"))
		self.assertEqual(message.build(self.report(), "en"), message.build(self.report(), "ja"))
		self.assertEqual(message.build(self.report()), message.build(self.report(), "ja"))

	def test_every_text_is_in_both_languages(self):
		self.assertEqual(set(message.TEXTS["ja"]), set(message.TEXTS["zh"]))

	def test_a_note_for_an_open_shift(self):
		self.assertIn("閉じていないシフトが 1 件", message.build(self.report(open_shifts=1)))

	def test_the_warning_is_at_the_top(self):
		report = self.report()
		report["branches"][0].update({"self_check_ok": False, "paid": 1000, "sales": 1100, "difference": -100})
		lines = message.build(report).split("\n")
		self.assertTrue(lines[1].startswith("⚠ 数字が合いません"))
		self.assertFalse(message.self_check_ok(report))

	def test_a_day_without_sales(self):
		self.assertIn("売上なし", message.build({"day": "2026-12-16", "branches": []}))

	def test_more_than_one_branch_get_labels(self):
		a, b = self.report()["branches"][0], self.report()["branches"][0].copy()
		b["branch"] = "B2"
		text = message.build({"day": "2026-12-16", "branches": [a, b]})
		self.assertIn("■ B1", text)
		self.assertIn("■ B2", text)

	def test_it_stays_within_2048_bytes_and_keeps_the_head(self):
		modes = [(f"支払方法{n:03d}あいうえお", 1000 + n) for n in range(300)]
		report = self.report(by_mode=modes)
		report["branches"][0].update({"self_check_ok": False, "difference": -1})
		text = message.build(report)
		self.assertLessEqual(len(text.encode("utf-8")), 2048)
		self.assertIn("数字が合いません", text)
		self.assertTrue(text.startswith("【日報】"))
		text.encode("utf-8").decode("utf-8")  # not cut in the middle of a character
		zh = message.build(report, "zh")
		self.assertLessEqual(len(zh.encode("utf-8")), 2048)
		self.assertIn("数字对不上", zh)
		self.assertNotIn("・", zh)
		self.assertTrue(zh.startswith("【日报】"))
		self.assertTrue(zh.endswith("已省略）"))

	def test_the_yen(self):
		self.assertEqual((message.yen(-1100), message.yen(0), message.yen(1234567)), ("-¥1,100", "¥0", "¥1,234,567"))


class Answer:
	def __init__(self, body=None, status=200):
		self.body, self.status = body if body is not None else {"errcode": 0, "errmsg": "ok"}, status

	def raise_for_status(self):
		if self.status >= 400:
			raise RuntimeError(f"{self.status} Error for url: {SECRET}")

	def json(self):
		return self.body


class TestSenders(unittest.TestCase):
	def test_the_mask(self):
		self.assertEqual(senders.mask(SECRET), "****1234")
		self.assertEqual(senders.mask(""), "")

	def test_wecom_posts_the_text_with_a_timeout_of_ten_seconds(self):
		calls = []
		senders.WeComSender(SECRET, post=lambda url, **kw: calls.append((url, kw)) or Answer()).send("こんにちは")
		url, kw = calls[0]
		self.assertEqual(url, SECRET)
		self.assertEqual(kw["json"], {"msgtype": "text", "text": {"content": "こんにちは"}})
		self.assertEqual(kw["timeout"], 10)

	def test_an_error_answer_fails_without_the_address(self):
		sender = senders.WeComSender(SECRET, post=lambda url, **kw: Answer({"errcode": 93000, "errmsg": f"invalid webhook url {SECRET}"}))
		with self.assertRaises(senders.SendFailed) as caught:
			sender.send("x")
		self.assertIn("93000", str(caught.exception))
		self.assertNotIn("SECRET-KEY", str(caught.exception))

	def test_a_network_error_fails_without_the_address(self):
		def post(url, **kw):
			raise ConnectionError(f"cannot reach {url}")

		with self.assertRaises(senders.SendFailed) as caught:
			senders.WeComSender(SECRET, post=post).send("x")
		self.assertNotIn("SECRET-KEY", str(caught.exception))
		self.assertIn("1234", str(caught.exception))

	def test_a_http_error_fails_without_the_address(self):
		with self.assertRaises(senders.SendFailed) as caught:
			senders.WeComSender(SECRET, post=lambda url, **kw: Answer(status=500)).send("x")
		self.assertNotIn("SECRET-KEY", str(caught.exception))

	def test_retry_then_success(self):
		answers = [ConnectionError("down"), ConnectionError("down"), Answer()]
		pauses = []

		def post(url, **kw):
			answer = answers.pop(0)
			if isinstance(answer, Exception):
				raise answer
			return answer

		ok, used, error = senders.send_with_retry(senders.WeComSender(SECRET, post=post), "x", sleep=pauses.append)
		self.assertEqual((ok, used, error), (True, 3, ""))
		self.assertEqual(pauses, [1, 3])

	def test_retry_gives_up_after_three_and_never_raises(self):
		count = []

		def post(url, **kw):
			count.append(1)
			raise ConnectionError(f"down {url}")

		ok, used, error = senders.send_with_retry(senders.WeComSender(SECRET, post=post), "x", sleep=lambda s: None)
		self.assertEqual((ok, used, len(count)), (False, 3, 3))
		self.assertNotIn("SECRET-KEY", error)

	def test_an_unknown_channel(self):
		with self.assertRaises(senders.SendFailed):
			senders.sender_for("pigeon", SECRET)

	def test_a_new_channel_is_one_class(self):
		sent = []

		class Fake:
			def __init__(self, url, post=None):
				self.url = url

			def send(self, text):
				sent.append((self.url, text))

		senders.CHANNELS["fake"] = Fake
		self.addCleanup(senders.CHANNELS.pop, "fake")
		senders.sender_for("fake", "u").send("t")
		self.assertEqual(sent, [("u", "t")])


PASSWORD = "S3cret-Passw0rd"
CONFIG = {"host": "smtp.example.invalid", "port": 465, "security": "ssl", "user": "robot-user", "password": PASSWORD, "from": "sender@example.invalid"}


class FakeSMTP:
	"""A stand-in for the SMTP connection: remembers what was done; nothing leaves the machine."""

	def __init__(self, fail=None, refuse=None):
		self.fail, self.refuse, self.logins, self.mails, self.configs = fail, refuse or {}, [], [], []

	def __call__(self, config):
		self.configs.append(config)
		if self.fail:
			raise self.fail
		return self

	def __enter__(self):
		return self

	def __exit__(self, *args):
		return False

	def login(self, user, password):
		self.logins.append((user, password))

	def send_message(self, mail, from_addr=None, to_addrs=None):
		self.mails.append((mail, from_addr, to_addrs))
		return self.refuse.pop(0) if isinstance(self.refuse, list) else self.refuse  # a list: one answer for each call


class TestEmail(unittest.TestCase):
	def sender(self, smtp, destination="Owner.One@example.invalid, second@example.invalid", config=None):
		return senders.EmailSender(destination, config=config or CONFIG, smtp=smtp)

	def test_a_mail_with_the_subject_the_text_and_all_recipients(self):
		smtp = FakeSMTP()
		self.sender(smtp).send("本文\n二行目", subject="【日報】2026-12-17")
		mail, from_addr, to_addrs = smtp.mails[0]
		self.assertEqual(mail["Subject"], "【日報】2026-12-17")
		self.assertEqual(mail["From"], "sender@example.invalid")
		self.assertEqual(to_addrs, ["Owner.One@example.invalid", "second@example.invalid"])
		self.assertEqual(from_addr, "sender@example.invalid")
		self.assertEqual(mail.get_content().strip(), "本文\n二行目")
		self.assertEqual(smtp.logins, [("robot-user", PASSWORD)])

	def test_no_login_when_there_is_no_user(self):
		smtp = FakeSMTP()
		self.sender(smtp, config={**CONFIG, "user": "", "password": ""}).send("x", subject="s")
		self.assertEqual((smtp.logins, len(smtp.mails)), ([], 1))

	def test_the_connection_is_made_with_the_settings(self):
		smtp = FakeSMTP()
		self.sender(smtp).send("x", subject="s")
		self.assertEqual((smtp.configs[0]["host"], smtp.configs[0]["port"], smtp.configs[0]["security"]), ("smtp.example.invalid", 465, "ssl"))

	def test_the_connection_has_the_ten_second_timeout(self):
		from unittest import mock

		with mock.patch.object(senders.smtplib, "SMTP_SSL") as ssl_class, mock.patch.object(senders.smtplib, "SMTP") as plain:
			senders.connect_smtp(CONFIG)
			senders.connect_smtp({**CONFIG, "security": "starttls", "port": 587})
		self.assertEqual(ssl_class.call_args.kwargs["timeout"], 10)
		self.assertEqual(plain.call_args.kwargs["timeout"], 10)
		plain.return_value.starttls.assert_called_once()

	def test_the_connection_is_always_encrypted_and_the_certificate_is_checked(self):
		import ssl
		from unittest import mock

		for security in ("ssl", "starttls", "none", "", None):
			with mock.patch.object(senders.smtplib, "SMTP_SSL") as ssl_class, mock.patch.object(senders.smtplib, "SMTP") as plain:
				senders.connect_smtp({**CONFIG, "security": security})
			if security == "starttls":
				context = plain.return_value.starttls.call_args.kwargs["context"]
			else:  # anything else is implicit TLS: the plain class is never used
				plain.assert_not_called()
				context = ssl_class.call_args.kwargs["context"]
			self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
			self.assertTrue(context.check_hostname)
			self.assertGreaterEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)

	def test_starttls_that_the_server_refuses_does_not_fall_back_to_plain(self):
		from unittest import mock

		with mock.patch.object(senders.smtplib, "SMTP") as plain:
			plain.return_value.starttls.side_effect = senders.smtplib.SMTPNotSupportedError("no STARTTLS")
			with self.assertRaises(senders.smtplib.SMTPNotSupportedError):
				senders.connect_smtp({**CONFIG, "security": "starttls"})
		plain.return_value.login.assert_not_called()
		plain.return_value.sendmail.assert_not_called()
		plain.return_value.close.assert_called_once()

	def test_a_failure_does_not_show_the_password_or_the_addresses(self):
		smtp = FakeSMTP(fail=ConnectionError(f"login {PASSWORD} for robot-user refused; mail to Owner.One@example.invalid"))
		with self.assertRaises(senders.SendFailed) as caught:
			self.sender(smtp).send("x", subject="s")
		text = str(caught.exception)
		self.assertNotIn(PASSWORD, text)
		self.assertNotIn("Owner.One@example.invalid", text)
		self.assertNotIn("robot-user", text)

	def test_an_address_in_an_error_is_cut_down_to_its_first_character_and_domain(self):
		self.assertEqual(senders.scrub("rejected <Owner.One@example.invalid>"), "rejected <O***@example.invalid>")

	def test_the_masks(self):
		self.assertEqual(senders.mask_address("Owner.One@example.invalid"), "O***@example.invalid")
		self.assertEqual(senders.mask_destination("email", "a@x.invalid,bb@y.invalid"), "a***@x.invalid, b***@y.invalid")
		self.assertEqual(senders.mask_destination("wecom", SECRET), "****1234")

	def test_partly_refused_recipients_are_a_failure(self):
		smtp = FakeSMTP(refuse={"second@example.invalid": (550, b"no such user")})
		with self.assertRaises(senders.SendFailed) as caught:
			self.sender(smtp).send("x", subject="s")
		self.assertIn("1 of 2", str(caught.exception))

	def test_a_retry_goes_only_to_the_recipients_that_did_not_get_it(self):
		refusal = {"second@example.invalid": (550, b"mailbox full")}
		smtp = FakeSMTP(refuse=[refusal, {}])
		sender = self.sender(smtp)
		ok, used, error = senders.send_with_retry(sender, "x", sleep=lambda s: None, subject="s")
		self.assertEqual((ok, used), (True, 2))
		self.assertEqual([m[2] for m in smtp.mails], [["Owner.One@example.invalid", "second@example.invalid"], ["second@example.invalid"]])
		self.assertEqual({o["status"] for o in sender.outcome()}, {"Sent"})

	def test_the_outcome_names_each_recipient_masked_with_its_state(self):
		smtp = FakeSMTP(refuse={"second@example.invalid": (550, b"no")})
		sender = self.sender(smtp)
		ok, used, error = senders.send_with_retry(sender, "x", sleep=lambda s: None, subject="s")
		self.assertEqual((ok, used), (False, 3))
		self.assertEqual([m[2] for m in smtp.mails], [["Owner.One@example.invalid", "second@example.invalid"]] + [["second@example.invalid"]] * 2)
		outcome = sender.outcome()
		self.assertEqual([(o["to"], o["status"]) for o in outcome], [("O***@example.invalid", "Sent"), ("s***@example.invalid", "Failed")])
		text = str(outcome) + error
		self.assertNotIn("Owner.One", text)
		self.assertNotIn("second@", text)
		self.assertEqual(senders.delivered_ids(__import__("json").dumps(outcome)), {senders.address_id("Owner.One@example.invalid")})

	def test_a_later_run_continues_with_the_ids_of_the_log(self):
		smtp = FakeSMTP()
		done = {senders.address_id("owner.one@EXAMPLE.invalid")}  # the id does not depend on the case
		self.sender(smtp).__class__("Owner.One@example.invalid, second@example.invalid", config=CONFIG, smtp=smtp, done=done).send("x", subject="s")
		self.assertEqual(smtp.mails[0][2], ["second@example.invalid"])
		self.assertEqual(senders.delivered_ids("not json"), set())
		self.assertEqual(senders.delivered_ids(None), set())

	def test_everyone_already_has_it_sends_nothing(self):
		smtp = FakeSMTP()
		everyone = {senders.address_id("Owner.One@example.invalid"), senders.address_id("second@example.invalid")}
		senders.EmailSender("Owner.One@example.invalid, second@example.invalid", config=CONFIG, smtp=smtp, done=everyone).send("x", subject="s")
		self.assertEqual((smtp.configs, smtp.mails), ([], []))

	def test_a_missing_server_or_recipient_fails_without_connecting(self):
		smtp = FakeSMTP()
		for sender in (self.sender(smtp, config={**CONFIG, "host": ""}), self.sender(smtp, config={**CONFIG, "from": ""}), self.sender(smtp, destination="not-an-address")):
			with self.assertRaises(senders.SendFailed):
				sender.send("x", subject="s")
		self.assertEqual(smtp.configs, [])

	def test_the_sending_is_retried_three_times_and_never_raises(self):
		smtp = FakeSMTP(fail=TimeoutError(f"timed out {PASSWORD}"))
		pauses = []
		ok, used, error = senders.send_with_retry(self.sender(smtp), "x", sleep=pauses.append, subject="s")
		self.assertEqual((ok, used, len(smtp.configs), pauses), (False, 3, 3, [1, 3]))
		self.assertNotIn(PASSWORD, error)

	def test_the_addresses_of_a_setting(self):
		self.assertEqual(senders.split_addresses("A@x.invalid; b@y.invalid\nA@X.invalid, junk"), ["A@x.invalid", "b@y.invalid"])
		self.assertEqual(senders.split_addresses(["a@x.invalid", " ", "b"]), ["a@x.invalid"])
		self.assertEqual(senders.split_addresses(None), [])

	def test_the_channel_is_registered_and_the_subject_follows_the_language(self):
		self.assertIs(senders.CHANNELS["email"], senders.EmailSender)
		self.assertIs(senders.sender_for("email", "a@x.invalid", config=CONFIG).__class__, senders.EmailSender)
		self.assertEqual(message.subject("2026-12-17", "ja"), "【日報】2026-12-17")
		self.assertEqual(message.subject("2026-12-17", "zh"), "【日报】2026-12-17")
		self.assertEqual(message.subject("2026-12-17", "xx"), "【日報】2026-12-17")


if __name__ == "__main__":
	unittest.main()
