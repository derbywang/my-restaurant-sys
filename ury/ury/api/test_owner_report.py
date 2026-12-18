"""The owner's daily report on a site: counting real invoices, no double sending, and the POS unharmed.

These tests write data (orders, payments, returns, log rows): run them on a trial site first (scripts/trial_run.sh).
The webhook is a fake `post` function handed to the code; nothing leaves the machine.
"""

import ast
import pathlib
from datetime import datetime, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

import frappe
from frappe.utils import add_to_date, get_datetime, getdate, now_datetime

from ury.overrides.test_return_tax import ReturnTaxCase
from ury.setup.test_site import CASHIER, FOOD_ITEM, MANAGER, as_user, close_shift, pay_with, place_order, TABLES, CUSTOMER
from ury.ury.owner_report import aggregate, message, senders, service
from ury.ury.owner_report.test_owner_report_core import FakeSMTP

OWNER = "https://example.invalid/robot/send?key=OWNER-SECRET-0001"
PREVIEW = "https://example.invalid/robot/send?key=PREVIEW-SECRET-0002"
CARD = "クレジットカード"
LOG = "URY Owner Report Log"


class Answer:
	def raise_for_status(self):
		pass

	def json(self):
		return {"errcode": 0, "errmsg": "ok"}


class Post:
	"""A fake requests.post that remembers what was sent; `fail` makes it raise."""

	def __init__(self, fail=False):
		self.fail, self.calls = fail, []

	def __call__(self, url, **kwargs):
		self.calls.append((url, kwargs))
		if self.fail:
			raise ConnectionError(f"cannot reach {url}")
		return Answer()


NO_PAUSE = lambda seconds: None  # noqa: E731


def total(invoice):
	return invoice.rounded_total or invoice.grand_total


class OwnerReportCase(ReturnTaxCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete(LOG)
		frappe.db.commit()
		self.addCleanup(self._clean_log)
		self.today = aggregate.business_day_of(now_datetime())  # the business day of this moment

	def _clean_log(self):
		frappe.db.delete(LOG)
		frappe.db.commit()

	def config(self, **values):
		patcher = mock.patch.dict(frappe.conf, values)
		patcher.start()
		self.addCleanup(patcher.stop)

	def the_return(self, original):
		ret = self.build_return(original.name)
		with as_user(CASHIER):
			ret.insert(ignore_permissions=True)
			ret.submit()
		frappe.db.commit()
		return ret


class TestCounting(OwnerReportCase):
	def one_branch(self, day=None):
		report = aggregate.collect(day or self.today)
		self.assertEqual(len(report["branches"]), 1)
		return report["branches"][0]

	def test_a_paid_invoice_is_counted_with_its_payment_method(self):
		invoice = self.sale([(FOOD_ITEM, 1)])
		data = self.one_branch()
		self.assertEqual((data["sales"], data["invoices"]), (total(invoice), 1))
		self.assertEqual(data["by_mode"], [("Cash", data["sales"])])
		self.assertTrue(data["self_check_ok"])

	def test_a_draft_is_not_counted(self):
		place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[0], customer=CUSTOMER)
		counted = sum(b["invoices"] for b in aggregate.collect(self.today)["branches"])
		self.assertEqual(counted, 0)

	def test_two_payment_methods_and_the_change(self):
		order = place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[0], customer=CUSTOMER)
		due = total(frappe.get_doc("POS Invoice", order))
		invoice = pay_with(order, [("Cash", 1000), (CARD, due - 600)])  # the cash handed over is more than its share
		self.assertEqual(invoice.change_amount, 400)
		data = self.one_branch()
		self.assertEqual(dict(data["by_mode"]), {"Cash": 600, CARD: due - 600})
		self.assertEqual(data["sales"], due)
		self.assertTrue(data["self_check_ok"])

	def test_a_return_is_taken_off_and_is_not_an_invoice(self):
		a = self.sale([(FOOD_ITEM, 1)], table=0)
		self.sale([(FOOD_ITEM, 1)], table=1)
		ret = self.the_return(a)
		unit = total(a)
		data = self.one_branch()
		self.assertEqual(data["invoices"], 2)
		self.assertEqual(data["returns"]["count"], 1)
		self.assertEqual(data["returns"]["total"], total(ret))
		self.assertEqual(total(ret), -unit)
		self.assertEqual(data["sales"], unit)  # two sales minus the return
		self.assertEqual(data["average"], unit)  # two sales (before the return) divided by two
		self.assertTrue(data["self_check_ok"])

	def test_the_day_does_not_depend_on_the_closing_of_the_shift(self):
		self.sale([(FOOD_ITEM, 1)])
		before = self.one_branch()
		self.assertEqual(before["open_shifts"], 1)
		self.assertIn("閉じていないシフトが 1 件", message.build({"day": self.today, "branches": [before]}))

		close_shift(self.opening)
		after = self.one_branch()
		self.assertEqual((after["sales"], after["invoices"]), (before["sales"], before["invoices"]))
		self.assertEqual(after["by_mode"], before["by_mode"])
		self.assertEqual(after["open_shifts"], 0)

	def test_a_day_without_invoices_is_an_empty_report(self):
		report = aggregate.collect(self.today - timedelta(days=30))
		self.assertEqual(report["branches"], [])
		self.assertIn("売上なし", message.build(report))

	def test_the_numbers_of_the_site_pass_the_self_check_and_fit(self):
		self.sale([(FOOD_ITEM, 1)])
		result = service.preview(self.today)
		self.assertTrue(result["self_check_ok"])
		self.assertLessEqual(result["bytes"], 2048)


class TestSending(OwnerReportCase):
	def log(self, target="owner", day=None):
		name = f"{day or self.today}-{target}"
		return frappe.db.get_value(LOG, name, ["status", "attempts", "trigger", "webhook_tail", "error", "message_bytes"], as_dict=True)

	def test_nothing_is_sent_when_the_address_is_empty(self):
		self.config(ury_owner_report_webhook="", ury_owner_report_preview_webhook="")
		post = Post()
		self.assertEqual(service.deliver(self.today, "owner", post=post)["status"], "disabled")
		self.assertEqual(service.deliver(self.today, "preview", post=post)["status"], "disabled")
		self.assertEqual(service.tick(post=post), None)
		self.assertEqual(post.calls, [])
		self.assertEqual(frappe.db.count(LOG), 0)

	def test_sent_once_and_recorded_with_a_masked_address(self):
		self.config(ury_owner_report_webhook=OWNER)
		invoice = self.sale([(FOOD_ITEM, 1)])
		post = Post()
		self.assertEqual(service.deliver(self.today, "owner", scheduled=True, post=post)["status"], "sent")
		self.assertEqual(len(post.calls), 1)
		self.assertEqual(post.calls[0][0], OWNER)
		self.assertIn(f"売上（税込・返品控除後）　{message.yen(total(invoice))}", post.calls[0][1]["json"]["text"]["content"])
		row = self.log()
		self.assertEqual((row.status, row.attempts, row.trigger, row.webhook_tail), ("Sent", 1, "scheduled", "****0001"))
		self.assertGreater(row.message_bytes, 0)

	def test_the_same_day_is_not_sent_twice(self):
		self.config(ury_owner_report_webhook=OWNER)
		post = Post()
		service.deliver(self.today, "owner", scheduled=True, post=post)
		self.assertEqual(service.deliver(self.today, "owner", scheduled=True, post=post)["status"], "already_sent")
		self.assertEqual(service.deliver(self.today, "owner", scheduled=False, post=post)["status"], "already_sent")
		self.assertEqual(len(post.calls), 1)
		self.assertEqual(frappe.db.count(LOG, {"business_day": self.today, "target": "owner"}), 1)

	def test_the_preview_address_can_be_used_again_and_never_blocks_the_owner(self):
		self.config(ury_owner_report_webhook=OWNER, ury_owner_report_preview_webhook=PREVIEW)
		post = Post()
		service.deliver(self.today, "preview", post=post)
		service.deliver(self.today, "preview", post=post)
		self.assertEqual([c[0] for c in post.calls], [PREVIEW, PREVIEW])
		self.assertEqual(service.deliver(self.today, "owner", post=post)["status"], "sent")
		self.assertEqual(post.calls[-1][0], OWNER)

	def test_a_failure_is_recorded_without_the_address_and_raises_nothing(self):
		self.config(ury_owner_report_webhook=OWNER)
		post = Post(fail=True)
		result = service.deliver(self.today, "owner", scheduled=True, post=post, sleep=NO_PAUSE)
		self.assertEqual((result["status"], len(post.calls)), ("failed", 3))
		row = self.log()
		self.assertEqual((row.status, row.attempts), ("Failed", 3))
		self.assertNotIn("OWNER-SECRET", row.error)
		self.assertIn("0001", row.error)

	def test_a_failed_day_is_tried_again_and_then_marked_sent(self):
		self.config(ury_owner_report_webhook=OWNER)
		service.deliver(self.today, "owner", scheduled=True, post=Post(fail=True), sleep=NO_PAUSE)
		self.assertEqual(service.deliver(self.today, "owner", scheduled=True, post=Post())["status"], "sent")
		row = self.log()
		self.assertEqual((row.status, row.attempts), ("Sent", 4))
		self.assertEqual(row.error or "", "")

	def test_a_failed_day_is_given_up_after_nine_attempts(self):
		self.config(ury_owner_report_webhook=OWNER)
		post = Post(fail=True)
		for _ in range(3):
			service.deliver(self.today, "owner", scheduled=True, post=post, sleep=NO_PAUSE)
		self.assertEqual(self.log().attempts, 9)
		self.assertEqual(service.deliver(self.today, "owner", scheduled=True, post=post, sleep=NO_PAUSE)["status"], "gave_up")
		self.assertEqual(len(post.calls), 9)
		# a person may still try by hand
		self.assertEqual(service.deliver(self.today, "owner", scheduled=False, post=Post())["status"], "sent")

	def at(self, day, hour, minute=0):
		return datetime.combine(getdate(day), datetime.min.time()) + timedelta(hours=hour, minutes=minute)

	def test_the_scheduled_run_sends_the_last_finished_day_once_after_the_send_time(self):
		self.config(ury_owner_report_webhook=OWNER)
		post = Post()
		now = self.at(self.today, 5, 40)  # the business day before `today` is over
		result = service.tick(now=now, post=post)
		self.assertEqual((result["status"], result["target"]), ("sent", "owner"))
		self.assertIsNone(service.tick(now=now, post=post))
		self.assertIsNone(service.tick(now=self.at(self.today, 23, 50), post=post))
		self.assertEqual(len(post.calls), 1)
		self.assertEqual(frappe.db.get_value(LOG, f"{self.today - timedelta(days=1)}-owner", "status"), "Sent")

	def test_the_scheduled_run_waits_for_the_send_time_and_the_cutoff(self):
		self.config(ury_owner_report_webhook=OWNER)  # cutoff 05:00, send time 05:30 (the defaults)
		post = Post()
		for hour, minute in ((0, 0), (0, 30), (4, 59), (5, 0), (5, 29)):
			self.assertIsNone(service.tick(now=self.at(self.today, hour, minute), post=post), (hour, minute))
		self.assertEqual(post.calls, [])
		self.assertEqual(service.tick(now=self.at(self.today, 5, 30), post=post)["status"], "sent")

	def test_a_send_time_before_the_cutoff_is_taken_as_the_cutoff(self):
		self.config(ury_owner_report_webhook=OWNER, ury_owner_report_send_time="03:00")
		post = Post()
		self.assertIsNone(service.tick(now=self.at(self.today, 4, 0), post=post))
		self.assertEqual(service.tick(now=self.at(self.today, 5, 0), post=post)["status"], "sent")

	def test_the_language_is_a_setting(self):
		self.assertEqual(service.settings()["lang"], "ja")
		self.config(ury_owner_report_lang="zh")
		self.assertEqual(service.settings()["lang"], "zh")
		self.assertIn("【日报】", service.preview(self.today - timedelta(days=30))["text"])
		self.config(ury_owner_report_lang="fr")
		self.assertEqual(service.settings()["lang"], "ja")
		self.assertIn("【日報】", service.preview(self.today - timedelta(days=30))["text"])

	def test_the_sent_text_is_in_the_language(self):
		post = Post()
		self.config(ury_owner_report_webhook=OWNER, ury_owner_report_lang="zh")
		service.deliver(self.today - timedelta(days=30), "owner", post=post, sleep=lambda s: None)
		self.assertIn("【日报】", post.calls[0][1]["json"]["text"]["content"])

	def test_the_settings_can_be_changed(self):
		self.config(ury_owner_report_webhook=OWNER, ury_owner_report_day_cutoff="06:00", ury_owner_report_send_time="06:15")
		post = Post()
		self.assertIsNone(service.tick(now=self.at(self.today, 6, 10), post=post))
		self.assertEqual(service.tick(now=self.at(self.today, 6, 15), post=post)["status"], "sent")
		# at 05:30 the previous business day of a 06:00 cutoff is another one
		self.assertEqual(str(aggregate.previous_business_day(self.at(self.today, 5, 30), "06:00")), str(self.today - timedelta(days=2)))

	def test_with_no_owner_address_the_scheduled_run_goes_to_the_preview_address(self):
		self.config(ury_owner_report_webhook="", ury_owner_report_preview_webhook=PREVIEW)
		post = Post()
		now = self.at(self.today, 6, 0)
		result = service.tick(now=now, post=post)
		self.assertEqual((result["status"], result["target"]), ("sent", "preview"))
		self.assertEqual([c[0] for c in post.calls], [PREVIEW])
		self.assertIsNone(service.tick(now=now, post=post))  # once for the day
		day = aggregate.previous_business_day(now)
		self.assertEqual(frappe.db.get_value(LOG, f"{day}-preview", ["status", "target"], as_dict=True), {"status": "Sent", "target": "preview"})
		self.assertFalse(frappe.db.exists(LOG, f"{day}-owner"))

	def test_with_an_owner_address_the_scheduled_run_does_not_use_the_preview_address(self):
		self.config(ury_owner_report_webhook=OWNER, ury_owner_report_preview_webhook=PREVIEW)
		post = Post()
		service.tick(now=self.at(self.today, 6, 0), post=post)
		self.assertEqual([c[0] for c in post.calls], [OWNER])

	def test_a_forced_send_of_a_day_the_owner_has_is_allowed_and_counted(self):
		self.config(ury_owner_report_webhook=OWNER)
		post = Post()
		service.deliver(self.today, "owner", post=post)
		self.assertEqual(service.deliver(self.today, "owner", post=post)["status"], "already_sent")
		# the scheduled run never forces
		self.assertEqual(service.deliver(self.today, "owner", scheduled=True, post=post, force=True)["status"], "already_sent")
		result = service.deliver(self.today, "owner", post=post, force=True)
		self.assertEqual((result["status"], result["forced"]), ("sent", True))
		self.assertEqual(len(post.calls), 2)
		self.assertEqual(frappe.db.get_value(LOG, f"{self.today}-owner", "forced_count"), 1)
		service.deliver(self.today, "owner", post=post, force=True)
		self.assertEqual(frappe.db.get_value(LOG, f"{self.today}-owner", "forced_count"), 2)

	def test_force_on_a_day_not_sent_yet_is_not_counted(self):
		self.config(ury_owner_report_webhook=OWNER)
		self.assertFalse(service.deliver(self.today, "owner", post=Post(), force=True)["forced"])
		self.assertEqual(frappe.db.get_value(LOG, f"{self.today}-owner", "forced_count"), 0)

	def test_a_broken_report_does_not_raise(self):
		self.config(ury_owner_report_webhook=OWNER)
		with mock.patch.object(aggregate, "collect", side_effect=RuntimeError(f"broken near {OWNER}")):
			result = service.deliver(self.today, "owner", post=Post())
			self.assertEqual(result["status"], "failed")
			self.assertNotIn("OWNER-SECRET", result["error"])
			self.assertEqual(service.tick(now=now_datetime().replace(hour=23, minute=0), post=Post())["status"], "failed")


OWNER_MAIL = "Owner.One@example.invalid, second@example.invalid"
PREVIEW_MAIL = "me@preview.invalid"
SMTP = {
	"ury_owner_report_channel": "email",
	"ury_owner_report_smtp_host": "smtp.example.invalid",
	"ury_owner_report_smtp_user": "robot-user",
	"ury_owner_report_smtp_password": "S3cret-Passw0rd",
	"ury_owner_report_smtp_from": "sender@example.invalid",
}


class TestEmailChannel(OwnerReportCase):
	"""The e-mail channel through the service: the SMTP connection is a stand-in, nothing is sent."""

	def setUp(self):
		super().setUp()
		self.config(**SMTP, ury_owner_report_email_to="", ury_owner_report_preview_email_to="", ury_owner_report_webhook="", ury_owner_report_preview_webhook="")

	def at(self, day, hour, minute=0):
		return datetime.combine(getdate(day), datetime.min.time()) + timedelta(hours=hour, minutes=minute)

	def test_nothing_is_sent_when_both_recipient_settings_are_empty(self):
		smtp = FakeSMTP()
		self.assertEqual(service.deliver(self.today, "owner", smtp=smtp)["status"], "disabled")
		self.assertEqual(service.deliver(self.today, "preview", smtp=smtp)["status"], "disabled")
		self.assertIsNone(service.tick(smtp=smtp))
		self.assertEqual((smtp.configs, frappe.db.count(LOG)), ([], 0))

	def test_a_webhook_is_not_used_by_the_email_channel(self):
		self.config(ury_owner_report_webhook=OWNER)
		smtp = FakeSMTP()
		self.assertEqual(service.deliver(self.today, "owner", smtp=smtp)["status"], "disabled")

	def test_the_owner_and_the_preview_recipients_are_separate(self):
		self.config(ury_owner_report_email_to=OWNER_MAIL, ury_owner_report_preview_email_to=PREVIEW_MAIL)
		smtp = FakeSMTP()
		self.assertEqual(service.deliver(self.today, "preview", smtp=smtp)["status"], "sent")
		self.assertEqual(smtp.mails[-1][2], ["me@preview.invalid"])
		self.assertEqual(service.deliver(self.today, "owner", smtp=smtp)["status"], "sent")
		self.assertEqual(smtp.mails[-1][2], ["Owner.One@example.invalid", "second@example.invalid"])
		self.assertEqual(smtp.mails[-1][0]["Subject"], f"【日報】{self.today}")

	def test_the_log_has_the_masked_addresses_only(self):
		self.config(ury_owner_report_email_to=OWNER_MAIL)
		smtp = FakeSMTP()
		service.deliver(self.today, "owner", scheduled=True, smtp=smtp)
		row = frappe.db.get_value(LOG, f"{self.today}-owner", ["status", "webhook_tail", "error"], as_dict=True)
		self.assertEqual((row.status, row.webhook_tail), ("Sent", "O***@example.invalid, s***@example.invalid"))
		self.assertNotIn("Owner.One", row.webhook_tail)

	def test_a_day_that_failed_for_one_recipient_is_sent_to_that_one_later(self):
		self.config(ury_owner_report_email_to=OWNER_MAIL)
		first = FakeSMTP(refuse={"second@example.invalid": (550, b"mailbox full")})
		result = service.deliver(self.today, "owner", scheduled=True, smtp=first, sleep=NO_PAUSE)
		self.assertEqual(result["status"], "failed")
		row = frappe.db.get_value(LOG, f"{self.today}-owner", ["status", "attempts", "recipient_status", "error"], as_dict=True)
		self.assertEqual((row.status, row.attempts), ("Failed", 3))
		recorded = [(r["to"], r["status"]) for r in frappe.parse_json(row.recipient_status)]
		self.assertEqual(recorded, [("O***@example.invalid", "Sent"), ("s***@example.invalid", "Failed")])
		self.assertNotIn("Owner.One", row.recipient_status + row.error)
		# the next scheduled run: the one who has it is left alone
		second = FakeSMTP()
		self.assertEqual(service.deliver(self.today, "owner", scheduled=True, smtp=second)["status"], "sent")
		self.assertEqual([m[2] for m in second.mails], [["second@example.invalid"]])
		row = frappe.db.get_value(LOG, f"{self.today}-owner", ["status", "attempts", "recipient_status"], as_dict=True)
		self.assertEqual((row.status, row.attempts), ("Sent", 4))
		self.assertEqual({r["status"] for r in frappe.parse_json(row.recipient_status)}, {"Sent"})
		# the first recipient got exactly one mail in all
		to_first = [m for smtp in (first, second) for m in smtp.mails if "Owner.One@example.invalid" in m[2]]
		self.assertEqual(len(to_first), 1)

	def test_a_forced_resend_goes_to_everybody_again(self):
		self.config(ury_owner_report_email_to=OWNER_MAIL)
		service.deliver(self.today, "owner", smtp=FakeSMTP())
		again = FakeSMTP()
		self.assertEqual(service.deliver(self.today, "owner", smtp=again, force=True)["status"], "sent")
		self.assertEqual(again.mails[0][2], ["Owner.One@example.invalid", "second@example.invalid"])

	def test_the_same_owner_day_is_not_sent_twice(self):
		self.config(ury_owner_report_email_to=OWNER_MAIL)
		smtp = FakeSMTP()
		service.deliver(self.today, "owner", scheduled=True, smtp=smtp)
		self.assertEqual(service.deliver(self.today, "owner", scheduled=True, smtp=smtp)["status"], "already_sent")
		self.assertEqual(len(smtp.mails), 1)

	def test_with_no_owner_address_the_scheduled_run_goes_to_the_preview_addresses(self):
		self.config(ury_owner_report_preview_email_to=PREVIEW_MAIL)
		smtp = FakeSMTP()
		result = service.tick(now=self.at(self.today, 6, 0), smtp=smtp)
		self.assertEqual((result["status"], result["target"]), ("sent", "preview"))
		self.assertEqual(smtp.mails[0][2], ["me@preview.invalid"])

	def test_the_subject_follows_the_language(self):
		self.config(ury_owner_report_email_to=OWNER_MAIL, ury_owner_report_lang="zh")
		smtp = FakeSMTP()
		service.deliver(self.today, "owner", smtp=smtp)
		self.assertEqual(smtp.mails[0][0]["Subject"], f"【日报】{self.today}")
		self.assertTrue(smtp.mails[0][0].get_content().startswith("【日报】"))

	def test_a_failure_is_recorded_without_the_password_or_the_addresses_and_the_pos_goes_on(self):
		self.config(ury_owner_report_email_to=OWNER_MAIL)
		smtp = FakeSMTP(fail=TimeoutError("timed out for S3cret-Passw0rd and Owner.One@example.invalid"))
		before = frappe.db.count("POS Invoice", {"docstatus": 1})
		result = service.deliver(self.today, "owner", scheduled=True, smtp=smtp, sleep=NO_PAUSE)
		self.assertEqual((result["status"], len(smtp.configs)), ("failed", 3))  # tried three times, then recorded
		row = frappe.db.get_value(LOG, f"{self.today}-owner", ["status", "attempts", "error"], as_dict=True)
		self.assertEqual((row.status, row.attempts), ("Failed", 3))
		self.assertNotIn("S3cret", row.error)
		self.assertNotIn("Owner.One", row.error)
		invoice = self.sale([(FOOD_ITEM, 1)])
		self.assertEqual((invoice.docstatus, frappe.db.count("POS Invoice", {"docstatus": 1})), (1, before + 1))

	def test_the_port_follows_the_security_and_can_be_set(self):
		self.assertEqual((service.settings()["smtp"]["security"], service.settings()["smtp"]["port"]), ("ssl", 465))
		self.config(ury_owner_report_smtp_security="starttls")
		self.assertEqual((service.settings()["smtp"]["security"], service.settings()["smtp"]["port"]), ("starttls", 587))
		self.config(ury_owner_report_smtp_port=2525)
		self.assertEqual(service.settings()["smtp"]["port"], 2525)
		self.config(ury_owner_report_smtp_security="none", ury_owner_report_smtp_port=0)
		self.assertEqual((service.settings()["smtp"]["security"], service.settings()["smtp"]["port"]), ("ssl", 465))

	def test_the_password_is_nowhere(self):
		"""Not in the log row, the Error Log, the answer of the API, the logger or the messages of the deploy check."""
		from ury.ury.api import deploy_check, owner_report

		password = SMTP["ury_owner_report_smtp_password"]
		self.config(ury_owner_report_email_to=OWNER_MAIL, ury_owner_report_preview_email_to=PREVIEW_MAIL)
		boom = FakeSMTP(fail=RuntimeError(f"535 login robot-user / {password} refused; {OWNER_MAIL}"))
		known = set(frappe.get_all("Error Log", pluck="name"))
		with mock.patch.object(senders, "connect_smtp", boom), mock.patch.object(senders.time, "sleep"):
			with as_user("Administrator"):
				api = owner_report.send_owner_report_now(str(self.today), target="owner")
			service.tick(now=self.at(self.today, 6, 0))
		# an unexpected error (not a send failure) goes to the Error Log: it must be clean too
		with mock.patch.object(service, "build", side_effect=RuntimeError(f"boom {password} {OWNER_MAIL}")):
			service.deliver(self.today, "preview")
			service.tick(now=self.at(self.today, 6, 0))
		texts = [str(api)]
		texts += [str(r) for r in frappe.get_all(LOG, fields=["*"])]
		texts += [str(r) for r in frappe.get_all("Error Log", fields=["method", "error"], filters={"name": ("not in", list(known) or [""])})]
		texts += [d for _, d in deploy_check._check_owner_report_mail()]
		texts.append(str(service.preview(self.today)))
		for text in texts:
			self.assertNotIn(password, text)
			self.assertNotIn("Owner.One@", text)
			self.assertNotIn("me@preview", text)
		self.assertEqual(api["status"], "failed")

	def test_missing_smtp_settings_are_a_recorded_failure_not_an_exception(self):
		self.config(ury_owner_report_email_to=OWNER_MAIL, ury_owner_report_smtp_host="")
		smtp = FakeSMTP()
		result = service.deliver(self.today, "owner", scheduled=True, smtp=smtp, sleep=NO_PAUSE)
		self.assertEqual(result["status"], "failed")
		self.assertIn("SMTP is not set", result["error"])
		self.assertEqual(smtp.configs, [])

	def test_the_deploy_check_warns_and_never_fails(self):
		from ury.ury.api import deploy_check

		def found():
			return deploy_check._check_owner_report_mail()

		self.config(ury_owner_report_channel="wecom")
		self.assertEqual(found(), [])  # another channel: nothing is said
		self.config(ury_owner_report_channel="email", ury_owner_report_smtp_host="", ury_owner_report_smtp_from="")
		details = " ".join(d for _, d in found())
		self.assertIn("SMTP settings are missing", details)
		self.assertIn("no valid recipient", details)
		self.config(ury_owner_report_smtp_host="smtp.example.invalid", ury_owner_report_smtp_from="sender@example.invalid", ury_owner_report_email_to="Owner.One@example.invalid, typo")
		results = found()
		self.assertEqual([lv for lv, _ in results], [deploy_check.WARN])
		self.assertIn("1 entry of ury_owner_report_email_to is not a valid address", results[0][1])
		self.config(ury_owner_report_email_to=OWNER_MAIL)
		self.assertEqual(found(), [])
		for _, detail in results + found():
			self.assertNotIn("Owner.One", detail)
			self.assertNotIn("S3cret", detail)
		self.assertIn(("owner report mail", deploy_check._check_owner_report_mail), deploy_check.CHECKS)


class TestThePOSIsNotAffected(OwnerReportCase):
	def test_orders_and_payments_work_while_every_sending_fails(self):
		self.config(ury_owner_report_webhook=OWNER, ury_owner_report_preview_webhook=PREVIEW)
		post = Post(fail=True)
		before = frappe.db.count("POS Invoice", {"docstatus": 1})
		self.assertEqual(service.tick(now=now_datetime().replace(hour=23, minute=0), post=post)["status"], "failed")
		invoice = self.sale([(FOOD_ITEM, 1)])
		self.assertEqual(invoice.docstatus, 1)
		self.assertEqual(frappe.db.count("POS Invoice", {"docstatus": 1}), before + 1)
		self.assertEqual(service.deliver(self.today, "preview", post=post, sleep=NO_PAUSE)["status"], "failed")
		self.assertEqual(service.deliver(self.today, "owner", post=post, sleep=NO_PAUSE)["status"], "failed")
		# the failure left no half-written invoice and the table is free
		self.assertEqual(frappe.db.get_value("POS Invoice", invoice.name, "docstatus"), 1)

	def test_the_ordering_and_billing_code_does_not_call_the_report(self):
		"""The report runs only as a scheduled job and by hand: no document event and no POS function calls it."""
		root = pathlib.Path(frappe.get_app_path("ury"))
		hooks = (root / "hooks.py").read_text()
		doc_events = hooks.split("doc_events", 1)[1].split("scheduler_events", 1)[0]
		self.assertNotIn("owner_report", doc_events)
		for path in list((root / "ury" / "doctype" / "ury_order").glob("*.py")) + list((root / "ury" / "hooks").glob("*.py")):
			if path.name.startswith("test_"):
				continue
			self.assertNotIn("owner_report", path.read_text(), path.name)

	def test_the_deploy_check_watches_the_job(self):
		from ury.ury.api import deploy_check

		self.assertIn("ury.ury.owner_report.service.tick", deploy_check.URY_JOBS)

	def test_the_job_is_scheduled(self):
		cron = frappe.get_hooks("scheduler_events").get("cron", {})
		self.assertIn("ury.ury.owner_report.service.tick", [job for jobs in cron.values() for job in jobs])


class TestTheEntrances(OwnerReportCase):
	def test_preview_sends_nothing_and_writes_nothing(self):
		self.config(ury_owner_report_webhook=OWNER, ury_owner_report_preview_webhook=PREVIEW)
		self.sale([(FOOD_ITEM, 1)])
		with mock.patch("requests.post") as post:
			result = service.preview(self.today)
		post.assert_not_called()
		self.assertIn("【日報】", result["text"])
		self.assertEqual(frappe.db.count(LOG), 0)

	def test_send_now_goes_to_the_preview_address_by_default(self):
		from ury.ury.api import owner_report

		self.config(ury_owner_report_webhook=OWNER, ury_owner_report_preview_webhook=PREVIEW)
		post = Post()
		with mock.patch("requests.post", post):
			with as_user("Administrator"):
				result = owner_report.send_owner_report_now(str(self.today))
		self.assertEqual((result["target"], result["status"]), ("preview", "sent"))
		self.assertEqual([c[0] for c in post.calls], [PREVIEW])

	def test_only_the_system_manager_may_use_them(self):
		from ury.ury.api import owner_report

		for user in (CASHIER, MANAGER):  # not even the manager who reads the reports
			with as_user(user):
				with self.assertRaises(frappe.PermissionError):
					owner_report.preview_owner_report()
				with self.assertRaises(frappe.PermissionError):
					owner_report.send_owner_report_now()

	def test_every_entrance_checks_the_permission_first(self):
		source = pathlib.Path(frappe.get_app_path("ury", "ury", "api", "owner_report.py")).read_text()
		functions = [n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.decorator_list]  # the whitelisted ones
		self.assertEqual({f.name for f in functions}, {"preview_owner_report", "send_owner_report_now"})
		for fn in functions:
			first = fn.body[1] if isinstance(fn.body[0], ast.Expr) and isinstance(getattr(fn.body[0], "value", None), ast.Constant) else fn.body[0]
			self.assertEqual(ast.unparse(first), "require_system_manager()", fn.name)

	def test_the_log_is_for_the_system_manager_only(self):
		perms = frappe.get_all("DocPerm", filters={"parent": LOG}, fields=["role", "export", "read"])
		self.assertEqual([(p.role, p.export) for p in perms], [("System Manager", 0)])


class TestTheSiteTimeZone(OwnerReportCase):
	def test_the_site_runs_in_tokyo_and_the_job_follows_it(self):
		self.assertEqual(frappe.utils.get_system_timezone(), "Asia/Tokyo")
		jst = datetime.now(ZoneInfo("Asia/Tokyo")).replace(tzinfo=None)
		self.assertLess(abs((now_datetime() - jst).total_seconds()), 5)  # not UTC (the shell's `date` is)

	def test_the_scheduled_run_takes_its_clock_from_the_site(self):
		self.config(ury_owner_report_webhook=OWNER)
		post = Post()
		# 05:40 in Tokyo is 20:40 the day before in UTC: the day sent is the one of Tokyo's clock
		tokyo = datetime(2026, 12, 17, 5, 40)
		with mock.patch.object(service, "now_datetime", return_value=tokyo):
			result = service.tick(post=post)
		self.assertEqual(result["status"], "sent")
		self.assertEqual(frappe.db.get_value(LOG, "2026-12-16-owner", "status"), "Sent")
		self.assertFalse(frappe.db.exists(LOG, "2026-12-15-owner"))


class TestTheBusinessDayOnTheSite(OwnerReportCase):
	"""Invoices put at chosen moments: the business day follows the moment of the payment (posting date and time)."""

	def setUp(self):
		super().setUp()
		self.day = self.today - timedelta(days=10)  # a day on which nothing else happened

	unit = 1655  # one dish: 1505 + 10% (ReturnTaxCase sets the price), checked in test_the_unit_is_what_the_site_charges

	def test_the_unit_is_what_the_site_charges(self):
		self.assertEqual(total(self.sale([(FOOD_ITEM, 1)])), self.unit)

	def paid_at(self, moment, table=0, started=None):
		"""A paid invoice whose payment moment (and, if given, the start of the order) is changed to `moment`."""
		invoice = self.sale([(FOOD_ITEM, 1)], table=table)
		posted = get_datetime(moment)
		values = {"posting_date": posted.date(), "posting_time": posted.time().strftime("%H:%M:%S")}
		frappe.db.set_value("POS Invoice", invoice.name, values, update_modified=False)
		if started:
			frappe.db.set_value("POS Invoice", invoice.name, "creation", get_datetime(started), update_modified=False)
		frappe.db.commit()
		return invoice.name

	def count(self, day, cutoff="05:00"):
		return sum(b["invoices"] for b in aggregate.collect(day, cutoff)["branches"])

	def at(self, offset_days, text):
		return f"{self.day + timedelta(days=offset_days)} {text}"

	def test_an_order_started_before_the_cutoff_and_paid_after_it_is_a_sale_of_the_later_day(self):
		self.paid_at(self.at(1, "05:10:00"), started=self.at(1, "04:50:00"))
		self.assertEqual((self.count(self.day), self.count((self.day + timedelta(days=1)))), (0, 1))

	def test_the_exact_moment_of_the_cutoff_belongs_to_the_new_day(self):
		self.paid_at(self.at(1, "05:00:00"), table=0)
		self.paid_at(self.at(1, "04:59:59"), table=1)
		self.assertEqual(self.count(self.day), 1)  # 04:59:59
		self.assertEqual(self.count((self.day + timedelta(days=1))), 1)  # 05:00:00

	def test_a_business_day_that_crosses_midnight(self):
		for table, moment in enumerate(((0, "05:00:00"), (0, "23:59:59"), (1, "00:30:00"), (1, "04:59:59"))):
			self.paid_at(self.at(*moment), table=table % 3)
		self.paid_at(self.at(1, "05:00:00"), table=2)  # the next business day
		data = aggregate.collect(self.day)["branches"][0]
		self.assertEqual((data["invoices"], data["sales"]), (4, 4 * self.unit))
		self.assertEqual(self.count((self.day + timedelta(days=1))), 1)

	def test_a_cutoff_at_midnight_gives_the_calendar_day(self):
		self.paid_at(self.at(0, "00:00:01"), table=0)
		self.paid_at(self.at(0, "23:59:59"), table=1)
		self.paid_at(self.at(1, "00:00:00"), table=2)
		self.assertEqual(self.count(self.day, "00:00"), 2)
		self.assertEqual(self.count((self.day + timedelta(days=1)), "00:00"), 1)
		# the same invoices on the day of 05:00: 23:59:59 and the next 00:00:00 are of this day, 00:00:01 of the day before
		self.assertEqual(self.count(self.day, "05:00"), 2)
		self.assertEqual(self.count(self.day - timedelta(days=1), "05:00"), 1)

	def test_the_orders_not_paid_at_the_cutoff_are_counted_and_not_sold(self):
		late = self.paid_at(self.at(1, "05:10:00"), table=0, started=self.at(0, "23:00:00"))  # paid after the cutoff
		draft = place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[1], customer=CUSTOMER)
		frappe.db.set_value("POS Invoice", draft, "creation", get_datetime(self.at(0, "22:00:00")), update_modified=False)
		frappe.db.commit()
		data = aggregate.collect(self.day)["branches"][0]
		self.assertEqual(data["invoices"], 0)  # neither is a sale of this day
		self.assertEqual(data["sales"], 0)
		self.assertEqual(data["unpaid"]["count"], 2)
		self.assertEqual(data["unpaid"]["total"], 2 * self.unit)
		self.assertEqual((data["unpaid"]["still"]["count"], data["unpaid"]["later"]["count"]), (1, 1))  # the draft, and the invoice paid after the cutoff
		text = message.build({"day": self.day, "cutoff": "05:00", "branches": [data]})
		self.assertIn(f"05:00 時点で未会計、現在も未会計：1 件 {message.yen(self.unit)}", text)
		self.assertIn(f"05:00 時点で未会計、その後会計済み（次の営業日の売上）：1 件 {message.yen(self.unit)}", text)
		self.assertEqual(self.count((self.day + timedelta(days=1))), 1)  # the late one is a sale of the next day
		self.assertTrue(late)

	def test_a_draft_is_never_a_sale(self):
		draft = place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[0], customer=CUSTOMER)
		frappe.db.set_value("POS Invoice", draft, {"posting_date": getdate(self.day), "posting_time": "12:00:00"}, update_modified=False)
		self.assertEqual(self.count(self.day), 0)
