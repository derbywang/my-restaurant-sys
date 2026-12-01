"""The web server's entry module on the shop's server: `ury.public_gate:application` in place of
`frappe.app:application` (nothing uses it yet).

It applies the rules of `ury.public_entrance` to a request once Frappe has read its arguments. A request of the shop's own
entrances is not changed.

When it starts it looks whether Frappe still has the shape this relies on, and does not start otherwise (when upgrading
Frappe, run ury/test_public_gate.py).
"""

import inspect

import frappe.app
from werkzeug.exceptions import NotFound

from ury import public_entrance


def check_frappe(app_module=frappe.app):
	"""The shape of `frappe.app` this module relies on."""
	for name in ("make_form_dict", "init_request", "application"):
		if not callable(getattr(app_module, name, None)):
			raise RuntimeError(f"ury.public_gate: frappe.app.{name} is not there")
	source = inspect.getsource(app_module.init_request)
	read, login = source.find("make_form_dict(request)"), source.find("HTTPRequest()")
	if read < 0 or login < 0 or read > login:
		raise RuntimeError("ury.public_gate: frappe.app.init_request is not the shape this module relies on")


def check_request(request, arguments):
	"""Answer "not found" to a request of the public entrance that the rules do not let through."""
	if not public_entrance.is_marked(request.headers):
		return
	try:
		reason = public_entrance.why_not(request.method, request.path, arguments)
	except Exception:
		reason = "check failed"
	if reason:
		raise NotFound


def install(app_module=frappe.app):
	"""Wrap `make_form_dict` once."""
	if getattr(app_module.make_form_dict, "_ury_gate", False):
		return
	check_frappe(app_module)
	read_arguments = app_module.make_form_dict

	def make_form_dict(request):
		read_arguments(request)
		check_request(request, frappe.local.form_dict)

	make_form_dict._ury_gate = True
	app_module.make_form_dict = make_form_dict


install()
application = frappe.app.application
