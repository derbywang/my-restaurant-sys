"""Where the report is sent. A destination is a small class with one method, `send(text)`; add LINE or Slack
by writing another class and putting it in CHANNELS. Only WeCom (a group robot's webhook) exists now.

The webhook URL is a secret (its key is in the address): it is read from the site config, and it never
goes to the log, the Error Log or an error text -- only `mask(url)` does.
"""

import hashlib
import json
import re
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formatdate

import requests

TIMEOUT = 10  # seconds
ATTEMPTS = 3
PAUSES = (1, 3)  # seconds before the 2nd and the 3rd attempt


def mask(url):
	"""The last 4 characters only."""
	return "****" + (url or "")[-4:] if url else ""


ADDRESS = re.compile(r"[\w.+%-]+@([\w-]+(?:\.[\w-]+)+)")


def mask_address(address):
	"""The first character and the domain only: a***@example.com."""
	match = ADDRESS.fullmatch((address or "").strip())
	return f"{address.strip()[0]}***@{match.group(1)}" if match else mask(address)


def mask_destination(channel, destination):
	"""What may be written to the log of a destination: the last 4 characters of a webhook, or the masked addresses."""
	if channel == "email":
		return ", ".join(mask_address(a) for a in split_addresses(destination))
	return mask(destination)


def split_addresses(value):
	"""A list (or text separated by commas, semicolons, spaces or lines) as a list of valid, distinct addresses."""
	parts = value if isinstance(value, (list, tuple)) else re.split(r"[,;\s]+", str(value or ""))
	found = []
	for part in parts:
		part = str(part).strip()
		if ADDRESS.fullmatch(part) and part.lower() not in [f.lower() for f in found]:
			found.append(part)
	return found


def address_id(address):
	"""A short id of an address (for the log: tells two addresses apart without writing either of them)."""
	return hashlib.sha256((address or "").strip().lower().encode()).hexdigest()[:12]


def delivered_ids(recipient_status):
	"""The ids marked Sent in a log's `recipient_status` (a JSON text); anything unreadable counts as none."""
	try:
		return {r["id"] for r in json.loads(recipient_status or "[]") if r.get("status") == "Sent"}
	except Exception:
		return set()


def scrub(text, *secrets):
	"""The text without the secrets (the webhook address and its key=, the SMTP password and user); any e-mail address
	in it is cut down to its first character and its domain."""
	text = str(text)
	for secret in secrets:
		if secret:
			text = text.replace(secret, mask(secret))
			if "key=" in secret:
				text = text.replace(secret.split("key=", 1)[1].split("&")[0], "****")
	return ADDRESS.sub(lambda m: f"{m.group(0)[0]}***@{m.group(1)}", text)


class SendFailed(Exception):
	pass


class WeComSender:
	"""A WeCom group robot: POST {"msgtype": "text", "text": {"content": ...}}; the answer has errcode 0."""

	name = "wecom"

	def __init__(self, url, post=None):
		self.url = url
		self.post = post or requests.post

	def send(self, text, subject=None):
		try:
			response = self.post(self.url, json={"msgtype": "text", "text": {"content": text}}, timeout=TIMEOUT)
			response.raise_for_status()
			answer = response.json()
		except Exception as error:
			raise SendFailed(scrub(f"{type(error).__name__}: {error}", self.url)) from None
		if answer.get("errcode", 0) != 0:
			raise SendFailed(f"errcode {answer.get('errcode')}: {scrub(answer.get('errmsg', ''), self.url)}")


def connect_smtp(config):
	"""An SMTP connection with the timeout; "ssl" (port 465, the default) or "starttls" (port 587)."""
	context = ssl.create_default_context()  # verifies the certificate chain and the host name
	context.minimum_version = ssl.TLSVersion.TLSv1_2
	if config.get("security") == "starttls":
		server = smtplib.SMTP(config["host"], config["port"], timeout=TIMEOUT)
		try:
			server.starttls(context=context)
		except Exception:
			server.close()
			raise
		return server
	return smtplib.SMTP_SSL(config["host"], config["port"], timeout=TIMEOUT, context=context)


class EmailSender:
	"""A plain-text mail through an SMTP server, sent at once (not put in a queue): the answer of the server is the
	result. `destination` is the recipients, separated by commas. `config`: host, port, security, user, password, from
	(site config keys ury_owner_report_smtp_*). The password and the addresses never go into an error text."""

	name = "email"

	def __init__(self, destination, post=None, config=None, smtp=None, done=None):
		self.url = destination  # what send_with_retry removes from an error text
		self.config = config or {}
		self.smtp = smtp or connect_smtp
		# the ids of the recipients that already have the mail (an earlier try of the same day): a try after a partial
		# failure goes to the others only, and the ones that got it are not sent it again
		self.done = set(done or ())

	def outcome(self):
		"""For the log: [{"to": masked address, "id": ..., "status": "Sent" | "Failed"}] for every recipient."""
		return [
			{"to": mask_address(a), "id": address_id(a), "status": "Sent" if address_id(a) in self.done else "Failed"}
			for a in split_addresses(self.url)
		]

	def send(self, text, subject=None):
		config = self.config
		recipients = split_addresses(self.url)
		secrets = (config.get("password"), config.get("user"), self.url)
		if not config.get("host") or not config.get("from"):
			raise SendFailed("SMTP is not set: ury_owner_report_smtp_host and ury_owner_report_smtp_from are needed")
		if not recipients:
			raise SendFailed("no valid recipient address")
		pending = [a for a in recipients if address_id(a) not in self.done]
		if not pending:
			return
		mail = EmailMessage()
		mail["From"], mail["To"], mail["Date"] = config["from"], ", ".join(pending), formatdate(localtime=True)
		mail["Subject"] = subject or ""
		mail.set_content(text)
		try:
			with self.smtp(config) as server:
				if config.get("user"):
					server.login(config["user"], config.get("password") or "")
				refused = server.send_message(mail, from_addr=config["from"], to_addrs=pending)
		except Exception as error:
			raise SendFailed(scrub(f"{type(error).__name__}: {error}", *secrets)) from None
		refused_ids = {address_id(a) for a in refused}
		self.done |= {address_id(a) for a in pending} - refused_ids  # these have it now, whatever happens next
		if refused:
			raise SendFailed(f"{len(refused)} of {len(pending)} recipients were refused by the server")


CHANNELS = {"wecom": WeComSender, "email": EmailSender}


def sender_for(channel, destination, post=None, **options):
	"""`options` go to the channel's class (the e-mail channel takes config and smtp)."""
	if channel not in CHANNELS:
		raise SendFailed(f"unknown channel: {channel}")
	return CHANNELS[channel](destination, post=post, **options)


def send_with_retry(sender, text, attempts=ATTEMPTS, pauses=PAUSES, sleep=time.sleep, subject=None):
	"""(ok, attempts used, error text without the address or the password). Never raises."""
	error = ""
	for attempt in range(1, attempts + 1):
		try:
			if subject:
				sender.send(text, subject=subject)
			else:
				sender.send(text)
			return True, attempt, ""
		except Exception as failure:
			error = scrub(failure, getattr(sender, "url", ""))
			if attempt < attempts:
				sleep(pauses[min(attempt - 1, len(pauses) - 1)])
	return False, attempts, error[:500]
