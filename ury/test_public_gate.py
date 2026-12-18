"""The rules of the public entrance. No site and no server: these tests read code and call pure functions.

`ury.public_gate` is not imported at the top: importing it puts the rules in front of Frappe in this process.
"""

import re
import unittest
from pathlib import Path
from types import SimpleNamespace

from werkzeug.exceptions import NotFound

from ury import public_entrance as entrance

REPO = Path(__file__).resolve().parent.parent
CONTEXT = entrance.API_PREFIX + "get_ordering_context"


class TestWhatThePublicEntranceLetsThrough(unittest.TestCase):
	def test_the_ordering_page(self):
		for path in ("/order", "/order/", "/order/anything"):
			with self.subTest(path=path):
				self.assertIsNone(entrance.why_not("GET", path, {}))

	def test_every_method_of_the_list(self):
		for name in entrance.GUEST_METHODS:
			with self.subTest(method=name):
				self.assertIsNone(entrance.why_not("POST", entrance.API_PREFIX + name, {"session": "x"}))

	def test_a_context_asked_for_with_a_code(self):
		self.assertIsNone(entrance.why_not("GET", CONTEXT, {"token": "x"}))

	def test_head_is_taken_like_get(self):
		self.assertIsNone(entrance.why_not("HEAD", "/order", {}))


class TestWhatThePublicEntranceDoesNotOffer(unittest.TestCase):
	def assert_not_offered(self, http_method, path, arguments=None):
		with self.subTest(http_method=http_method, path=path, arguments=arguments):
			self.assertIsNotNone(entrance.why_not(http_method, path, arguments or {}))

	def test_http_methods_other_than_get_head_and_post(self):
		for http_method in ("PUT", "DELETE", "PATCH", "OPTIONS"):
			self.assert_not_offered(http_method, "/order")

	def test_calls_in_another_form(self):
		for path in ("/order", entrance.API_PREFIX + "get_customer_menu"):
			self.assert_not_offered("POST", path, {entrance.CALL_ARGUMENT: "x"})

	def test_pages_and_apis_outside_the_ordering_page(self):
		for path in (
			"/", "/app", "/pos", "/ury", "/mosaic/x", "/login", "/orders", "/ORDER", "/order/../app",
			"/api/method/frappe.ping", "/api/resource/User", "/files/x", "/assets/x", "/socket.io/",
		):
			self.assert_not_offered("GET", path)

	def test_the_other_functions_of_the_ordering_module(self):
		source = (REPO / "ury" / "ury" / "api" / "self_ordering.py").read_text(encoding="utf-8")
		functions = set(re.findall(r"^def (\w+)", source, re.M)) - entrance.GUEST_METHODS
		self.assertTrue(entrance.NOT_OFFERED_METHODS <= functions)
		for name in sorted(functions) + ["a_method_that_does_not_exist", ""]:
			self.assert_not_offered("POST", entrance.API_PREFIX + name)

	def test_the_owner_report_is_not_reachable_from_the_public_entrance(self):
		"""The owner report (manual entrances, System Manager only) is not in any list of the ordering page, so the
		public entrance refuses it; and no list of the entrance names it."""
		source = (REPO / "ury" / "ury" / "api" / "owner_report.py").read_text(encoding="utf-8")
		functions = re.findall(r"^def (\w+)", source, re.M)
		self.assertIn("send_owner_report_now", functions)
		for name in functions:
			for http_method in ("GET", "POST"):
				self.assert_not_offered(http_method, f"/api/method/ury.ury.api.owner_report.{name}")
		listed = entrance.GUEST_METHODS | entrance.NOT_OFFERED_METHODS
		self.assertFalse([m for m in listed if "owner_report" in m])

	def test_a_method_is_taken_at_its_exact_path(self):
		method = "ury.ury.api.self_ordering.get_customer_menu"
		for path in ("/api/v1/method/" + method, "/api/v2/method/" + method, "/api/method/" + method + "/"):
			self.assert_not_offered("GET", path)

	def test_the_page_that_sets_up_a_tablet(self):
		for path in ("/order/setup", "/order/setup/", "/order/x/setup"):
			self.assert_not_offered("GET", path)

	def test_the_context_for_a_tablet(self):
		for arguments in ({"device_id": "x"}, {"device_credential": "x"}, {"token": "x", "device_id": "x"}):
			self.assert_not_offered("GET", CONTEXT, arguments)


def request(headers=None, http_method="GET", path="/app"):
	return SimpleNamespace(headers=headers or {}, method=http_method, path=path)


class TestWhichRequestsAreLookedAt(unittest.TestCase):
	def test_a_request_of_the_shop_is_left_alone(self):
		from ury import public_gate

		for headers in ({}, {entrance.ENTRANCE_HEADER: ""}):
			public_gate.check_request(request(headers, "PUT", "/app"), {entrance.CALL_ARGUMENT: "x"})

	def test_any_value_of_the_header_marks_the_request(self):
		from ury import public_gate

		for value in ("public", "0", "other"):
			with self.assertRaises(NotFound):
				public_gate.check_request(request({entrance.ENTRANCE_HEADER: value}), {})

	def test_when_the_rules_cannot_be_applied_nothing_is_offered(self):
		from ury import public_gate

		with self.assertRaises(NotFound):
			public_gate.check_request(request({entrance.ENTRANCE_HEADER: "public"}, "GET", "/order"), None)


class TestFrappeStillLooksAsTheRulesRelyOn(unittest.TestCase):
	def test_the_installed_frappe(self):
		import frappe.app
		from ury import public_gate

		public_gate.check_frappe(frappe.app)

	def test_a_changed_init_request_is_noticed(self):
		from ury import public_gate

		def init_request(request):
			HTTPRequest()  # noqa: F821 - only the text is read
			make_form_dict(request)  # noqa: F821

		changed = SimpleNamespace(make_form_dict=print, init_request=init_request, application=print)
		with self.assertRaises(RuntimeError):
			public_gate.check_frappe(changed)

	def test_a_missing_function_is_noticed(self):
		from ury import public_gate

		with self.assertRaises(RuntimeError):
			public_gate.check_frappe(SimpleNamespace(init_request=print, application=print))

	def test_the_rules_are_put_in_front_once(self):
		import frappe.app
		from ury import public_gate

		wrapped = frappe.app.make_form_dict
		public_gate.install()
		self.assertIs(frappe.app.make_form_dict, wrapped)
		self.assertTrue(wrapped._ury_gate)


class TestTheListFollowsTheOrderingPage(unittest.TestCase):
	def test_every_call_of_the_page_is_either_offered_or_named_as_not_offered(self):
		source = (REPO / "self-order" / "src" / "lib" / "api.ts").read_text(encoding="utf-8")
		called = set(re.findall(r"\$\{M\}\.([A-Za-z_]+)", source))
		self.assertEqual(called, entrance.GUEST_METHODS | entrance.NOT_OFFERED_METHODS)
		self.assertFalse(entrance.GUEST_METHODS & entrance.NOT_OFFERED_METHODS)

	def test_every_offered_method_is_open_to_a_guest(self):
		source = (REPO / "ury" / "ury" / "api" / "self_ordering.py").read_text(encoding="utf-8")
		open_to_guests = set(re.findall(r"@frappe\.whitelist\(allow_guest=True[^\n]*\)\s*\ndef (\w+)", source))
		self.assertLessEqual(entrance.GUEST_METHODS, open_to_guests)
