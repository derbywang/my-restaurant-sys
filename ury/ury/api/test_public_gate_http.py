"""The public entrance over real HTTP: a web server that loads `ury.public_gate:application`, started by the test with the
settings of deploy/compose.ury.yaml. A request of the public entrance is sent as nginx hands it on from that port.

What nginx itself does is not here: it is checked on a server (docs/deploy/server-setup.md).
These tests write data (a login, an order of a guest): run them on a trial site first (scripts/trial_run.sh).
"""

import http.client
import json
import os
import socket
import subprocess
import time
from urllib.parse import urlencode

import frappe

from ury import public_entrance
from ury.setup.test_site import CASHIER, FOOD_ITEM, PASSWORD, as_user
from ury.ury.api.self_ordering import generate_qr_token

# the module is imported and not the class with the tests: a TestCase imported by name would run again here
from ury.ury.api import test_self_ordering_table
from ury.ury.api.test_self_ordering_table import PROFILE, TABLE

PUBLIC = {public_entrance.ENTRANCE_HEADER: "public"}
METHOD = public_entrance.API_PREFIX


class WebServer:
	"""gunicorn with the entry module of the shop's server, on a free port of this machine."""

	def __init__(self):
		with socket.socket() as free:
			free.bind(("127.0.0.1", 0))
			self.port = free.getsockname()[1]
		sites = os.path.abspath(frappe.local.sites_path)
		self.site = frappe.local.site
		self.process = subprocess.Popen(
			[
				os.path.join(sites, "..", "env", "bin", "gunicorn"),
				f"--chdir={sites}",
				f"--bind=127.0.0.1:{self.port}",
				"--workers=1",
				"--threads=2",
				"--worker-class=gthread",
				"--preload",
				"ury.public_gate:application",
			],
			env={**os.environ, "FORWARDED_ALLOW_IPS": "*", "GUNICORN_CMD_ARGS": "--forwarder-headers="},
			stdout=subprocess.DEVNULL,
			stderr=subprocess.DEVNULL,
		)
		for _try in range(150):
			if self.process.poll() is not None:
				raise RuntimeError("the web server did not start")
			try:
				socket.create_connection(("127.0.0.1", self.port), timeout=1).close()
				return
			except OSError:
				time.sleep(0.2)
		self.stop()
		raise RuntimeError("the web server does not answer")

	def stop(self):
		self.process.terminate()
		self.process.wait(timeout=30)

	def request(self, http_method, path, headers=None, body=None, form=None):
		"""(status, headers, text); redirects are not followed."""
		headers = {"X-Frappe-Site-Name": self.site, "Accept": "application/json", **(headers or {})}
		if form is not None:
			body, headers["Content-Type"] = urlencode(form), "application/x-www-form-urlencoded"
		elif body is not None:
			body, headers["Content-Type"] = json.dumps(body), "application/json"
		connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
		try:
			connection.request(http_method, path, body=body, headers=headers)
			response = connection.getresponse()
			return response.status, response.msg, response.read().decode("utf-8", "replace")
		finally:
			connection.close()


def session_cookie(headers):
	"""The value of the login cookie the answer sets, or None when it sets none or the one of a guest."""
	for line in headers.get_all("Set-Cookie") or []:
		if line.startswith("sid="):
			value = line.split(";", 1)[0][4:]
			return value if value not in ("", "Guest") else None
	return None


class PublicEntranceCase(test_self_ordering_table.SelfOrderingCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.server = WebServer()
		cls.addClassCleanup(cls.server.stop)


class TestAGuestThroughThePublicEntrance(PublicEntranceCase):
	def call(self, http_method, name, **arguments):
		if http_method == "GET":
			status, _headers, text = self.server.request("GET", f"{METHOD}{name}?{urlencode(arguments)}", PUBLIC)
		else:
			status, _headers, text = self.server.request("POST", METHOD + name, PUBLIC, body=arguments)
		self.assertEqual(status, 200, f"{name}: {text[:300]}")
		return json.loads(text)["message"]

	def test_a_guest_orders(self):
		self.staff_open()
		frappe.db.commit()
		with as_user("Administrator"):
			token = generate_qr_token(PROFILE, TABLE)
		session = self.call("GET", "get_ordering_context", token=token)["session"]
		self.assertTrue(self.call("GET", "get_customer_menu", session=session)["items"])
		self.call("POST", "preview_customer_cart", session=session, items=[{"item": FOOD_ITEM, "qty": 1}])
		order = self.call("POST", "add_customer_items", session=session, items=[{"item": FOOD_ITEM, "qty": 1}])
		self.assertEqual(self.call("GET", "get_customer_order", session=session)["invoice"], order["invoice"])
		self.assertEqual(self.call("GET", "get_order_status", session=session)["invoice"], order["invoice"])
		frappe.db.rollback()  # see what the server committed
		self.assertEqual(frappe.db.get_value("POS Invoice", order["invoice"], "restaurant_table"), TABLE)

	def test_the_ordering_page_is_served(self):
		status, _headers, _text = self.server.request("GET", "/order", {**PUBLIC, "Accept": "text/html"})
		self.assertEqual(status, 200)


class TestWhatTheShopEntrancesKeep(PublicEntranceCase):
	def sign_in(self, headers=None):
		status, answer, _text = self.server.request(
			"POST", "/api/method/login", headers, form={"usr": CASHIER, "pwd": PASSWORD}
		)
		sid = session_cookie(answer)
		if sid:
			self.addCleanup(self._end_that_login, sid)
		return status, sid

	def _end_that_login(self, sid):
		"""Only the login this test made."""
		frappe.db.delete("Sessions", {"sid": sid})
		frappe.cache.hdel("session", sid)
		frappe.db.commit()

	def logins(self):
		frappe.db.rollback()
		return frappe.db.sql("select count(*) from tabSessions where user = %s", CASHIER)[0][0]

	def test_signing_in_is_for_the_shop_entrances(self):
		status, sid = self.sign_in()
		self.assertEqual(status, 200)
		self.assertTrue(sid)
		before = self.logins()
		self.assertEqual(self.sign_in(PUBLIC), (404, None))
		self.assertEqual(self.logins(), before)

	def test_a_staff_login_opens_nothing_more_at_the_public_entrance(self):
		_status, sid = self.sign_in()
		path = "/api/method/frappe.auth.get_logged_user"
		status, _headers, text = self.server.request("GET", path, {"Cookie": f"sid={sid}"})
		self.assertEqual((status, json.loads(text)["message"]), (200, CASHIER))
		status, _headers, text = self.server.request("GET", path, {**PUBLIC, "Cookie": f"sid={sid}"})
		self.assertEqual(status, 404)
		self.assertNotIn(CASHIER, text)

	def test_the_shop_entrances_are_served_as_before(self):
		status, _headers, text = self.server.request("GET", "/api/method/ping")
		self.assertEqual(status, 200)
		self.assertIn("pong", text)


class TestWhatThePublicEntranceDoesNotOfferOverHttp(PublicEntranceCase):
	def assert_not_found(self, http_method, path, headers=None, **sent):
		status, _headers, text = self.server.request(http_method, path, {**PUBLIC, **(headers or {})}, **sent)
		self.assertEqual(status, 404, f"{path}: {text[:200]}")
		self.assertNotIn("pong", text)

	def test_the_rules_come_with_the_server(self):
		server = WebServer()
		self.addCleanup(server.stop)
		status, _headers, text = server.request("GET", "/api/method/ping", PUBLIC)
		self.assertEqual(status, 404, text[:200])

	def test_other_pages_and_apis(self):
		for path in ("/app", "/pos", "/login", "/api/method/ping", "/api/resource/User"):
			with self.subTest(path=path):
				self.assert_not_found("GET", path)

	def test_what_is_for_the_tablets_and_online_payment(self):
		self.assert_not_found("GET", METHOD + "get_ordering_context?device_id=x&device_credential=y")
		for name in sorted(public_entrance.NOT_OFFERED_METHODS):
			with self.subTest(name=name):
				self.assert_not_found("POST", METHOD + name, body={"session": "x"})
