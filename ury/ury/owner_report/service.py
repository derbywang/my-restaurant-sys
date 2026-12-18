"""Sending the owner's daily report (settings in the site config; the record in "URY Owner Report Log").

Site config (never in the repository; the addresses are secrets):
    ury_owner_report_webhook          the owner's group robot address; empty = nothing is sent (the default),
                                      unless the preview address is set: then the scheduled run goes there
    ury_owner_report_preview_webhook  the address for looking at the report first
    ury_owner_report_day_cutoff       "HH:MM": where one business day ends and the next begins, default "05:00"
                                      (the shop is open 24 hours, so midnight is not a border)
    ury_owner_report_send_time        "HH:MM": from when the report of the finished day is sent, default "05:30".
                                      Both times are in the site's time zone (Asia/Tokyo); a send time before the
                                      cutoff is taken as the cutoff.
    ury_owner_report_lang             "ja" (default) or "zh": the language of the text
    ury_owner_report_channel          "wecom" (default) or "email"; the other channels are added in senders.CHANNELS

For the channel "email" the destinations are the addresses (one or several, separated by commas) and the mail is sent
at once through an SMTP server (the same mailbox as the host's alert mails, copied into the site config; the
password is a secret like the webhook):
    ury_owner_report_email_to          the owner's addresses; empty = nothing is sent, unless the preview addresses
                                      are set (then the scheduled run goes there)
    ury_owner_report_preview_email_to  the addresses for looking at the report first
    ury_owner_report_smtp_host / _smtp_port (default 465) / _smtp_security ("ssl", default, or "starttls")
    ury_owner_report_smtp_user / _smtp_password   (empty user = no login)
    ury_owner_report_smtp_from         the sender address

Nothing here may disturb the POS: every error is caught and recorded, and the sending is a scheduled job.
"""

import json

import frappe
from frappe.utils import cint, get_time, getdate, now_datetime

from ury.ury.owner_report import aggregate, message, senders

DOCTYPE = "URY Owner Report Log"
TARGETS = {"owner": "ury_owner_report_webhook", "preview": "ury_owner_report_preview_webhook"}
EMAIL_TARGETS = {"owner": "ury_owner_report_email_to", "preview": "ury_owner_report_preview_email_to"}
DEFAULT_SMTP_PORT = 465
# a failed day is tried again by the next runs, three attempts each, up to this many in all
MAX_ATTEMPTS = 9
DEFAULT_SEND_TIME = "05:30"


def destinations_of(conf, channel):
	"""{target: the destination}: the webhook address, or (e-mail) the valid addresses joined by commas. Empty = off."""
	if channel == "email":
		return {t: ",".join(senders.split_addresses(conf.get(key))) for t, key in EMAIL_TARGETS.items()}
	return {t: (conf.get(key) or "").strip() for t, key in TARGETS.items()}


def smtp_settings(conf):
	# Always encrypted: "ssl" (implicit TLS, port 465, the default) or "starttls" (port 587). Any other value means "ssl";
	# there is no plain connection and no fallback to one. The certificate is always verified (senders.connect_smtp).
	security = "starttls" if str(conf.get("ury_owner_report_smtp_security") or "").strip().lower() == "starttls" else "ssl"
	return {
		"host": (conf.get("ury_owner_report_smtp_host") or "").strip(),
		"port": cint(conf.get("ury_owner_report_smtp_port")) or (587 if security == "starttls" else DEFAULT_SMTP_PORT),
		"security": security,
		"user": (conf.get("ury_owner_report_smtp_user") or "").strip(),
		"password": conf.get("ury_owner_report_smtp_password") or "",
		"from": (conf.get("ury_owner_report_smtp_from") or "").strip(),
	}


def secrets_of(conf):
	"""Everything that must not appear in a log or an error text."""
	smtp = smtp_settings(frappe.conf)
	return [*conf["urls"].values(), smtp["password"], smtp["user"]]


def settings():
	conf = frappe.conf
	channel = (conf.get("ury_owner_report_channel") or "wecom").strip().lower()
	return {
		"channel": channel,
		"lang": message.language(conf.get("ury_owner_report_lang")),
		"cutoff": conf.get("ury_owner_report_day_cutoff") or aggregate.DEFAULT_CUTOFF,
		"send_time": conf.get("ury_owner_report_send_time") or DEFAULT_SEND_TIME,
		"urls": destinations_of(conf, channel),
		"smtp": smtp_settings(conf),
	}


def effective_send_time(conf):
	"""The send time, but never before the cutoff (the day is not over before it)."""
	return max(get_time(conf["send_time"]), get_time(conf["cutoff"]))


def build(day):
	report = aggregate.collect(day, settings()["cutoff"])
	return report, message.build(report, settings()["lang"])


def preview(day=None):
	"""The report as text; nothing is sent and nothing is written."""
	day = day or aggregate.previous_business_day(cutoff=settings()["cutoff"])
	report, text = build(day)
	return {"day": str(getdate(day)), "text": text, "self_check_ok": message.self_check_ok(report), "bytes": len(text.encode("utf-8"))}


def print_preview(day=None):
	"""For `bench --site <site> execute ury.ury.owner_report.service.print_preview`."""
	result = preview(day)
	print(result["text"])
	print(f"-- {result['bytes']} bytes, self check: {'ok' if result['self_check_ok'] else 'NOT OK'} --")


def _log(day, target):
	"""The row of (day, target), locked; None when there is none."""
	name = f"{getdate(day)}-{target}"
	if frappe.db.exists(DOCTYPE, name):
		frappe.db.get_value(DOCTYPE, name, "status", for_update=True)
		return frappe.get_doc(DOCTYPE, name)
	return None


def deliver(day, target="owner", scheduled=False, post=None, sleep=None, force=False, smtp=None):
	"""Send the report of `day` to `target`. Returns {"status": ...}: "disabled" (no address), "already_sent",
	"gave_up" (a failed day that was tried often enough), "sent" or "failed". Never raises.
	`force` (by hand only) sends a day that the owner already has once more; it is counted in the log."""
	try:
		return _deliver(day, target, scheduled, post, sleep, force and not scheduled, smtp)
	except Exception as error:
		text = senders.scrub(f"{type(error).__name__}: {error}", *secrets_of(settings()))
		try:
			frappe.db.rollback()
			frappe.log_error(title="Owner report: unexpected error", message=text)
		except Exception:
			pass
		return {"status": "failed", "error": text}


def _deliver(day, target, scheduled, post, sleep, force=False, smtp=None):
	if target not in TARGETS:
		raise ValueError(f"unknown target: {target}")
	conf = settings()
	url = conf["urls"][target]
	if not url:
		return {"status": "disabled"}
	day = getdate(day)

	row = _log(day, target)
	already = bool(row and row.status == "Sent" and (target == "owner" or scheduled))
	if already and not force:
		return {"status": "already_sent"}
	forced = 1 if already else 0
	if row and row.status == "Failed" and scheduled and cint(row.attempts) >= MAX_ATTEMPTS:
		return {"status": "gave_up"}

	report, text = build(day)
	# a day that failed for some recipients only: the retry goes to the ones that did not get it
	done = senders.delivered_ids(row.recipient_status) if row and row.status == "Failed" else set()
	options = {"config": conf["smtp"], "smtp": smtp, "done": done} if conf["channel"] == "email" else {}
	sender = senders.sender_for(conf["channel"], url, post=post, **options)
	kwargs = {"sleep": sleep} if sleep else {}
	ok, used, error = senders.send_with_retry(sender, text, subject=message.subject(day, conf["lang"]), **kwargs)
	tail = senders.mask_destination(conf["channel"], url)[:140]

	values = {
		"status": "Sent" if ok else "Failed",
		"attempts": (cint(row.attempts) if row and row.status == "Failed" else 0) + used,
		"sent_at": now_datetime() if ok else (row.sent_at if row else None),
		"trigger": "scheduled" if scheduled else "manual",
		"webhook_tail": tail,
		"recipient_status": json.dumps(sender.outcome(), ensure_ascii=False) if hasattr(sender, "outcome") else "",
		"message_bytes": len(text.encode("utf-8")),
		"self_check_ok": 1 if message.self_check_ok(report) else 0,
		"error": error,
		"forced_count": (cint(row.forced_count) if row else 0) + forced,
	}
	if row:
		row.update(values)
		row.save(ignore_permissions=True)
	else:
		frappe.get_doc({"doctype": DOCTYPE, "business_day": day, "target": target, **values}).insert(ignore_permissions=True)
	frappe.db.commit()
	if not ok:
		frappe.logger("owner_report").warning(f"owner report of {day} was not sent to {tail}: {error}")
	return {"status": "sent" if ok else "failed", "attempts": used, "error": error, "target": target, "forced": bool(forced)}


def scheduled_target(conf):
	"""Where the scheduled run sends: the owner; with no owner address the preview address (to look at the first
	days); with neither, nowhere."""
	if conf["urls"]["owner"]:
		return "owner"
	if conf["urls"]["preview"]:
		return "preview"
	return None


def tick(now=None, post=None, sleep=None, smtp=None):
	"""The scheduled job (every few minutes): from the send time on, the report of the last finished business day
	goes out once. Cheap when there is nothing to do. The time is the site's (Asia/Tokyo)."""
	try:
		conf = settings()
		target = scheduled_target(conf)
		if not target:
			return None
		now = now or now_datetime()
		if now.time() < effective_send_time(conf):
			return None
		day = aggregate.previous_business_day(now, conf["cutoff"])
		if frappe.db.get_value(DOCTYPE, f"{day}-{target}", "status") == "Sent":
			return None
		return deliver(day, target, scheduled=True, post=post, sleep=sleep, smtp=smtp)
	except Exception as error:
		try:
			frappe.log_error(title="Owner report: the scheduled run failed", message=senders.scrub(f"{type(error).__name__}: {error}", *secrets_of(settings())))
		except Exception:
			pass
		return None
