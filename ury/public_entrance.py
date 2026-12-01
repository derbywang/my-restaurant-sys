"""What the public entrance offers: the guests' ordering page.

Pure rules, no Frappe: `ury.public_gate` applies them. The shop's own entrances are not marked and are not looked at.
Tests: ury/test_public_gate.py. The list of methods is the one the ordering page calls (self-order/src/lib/api.ts), without
those that are not offered at the public entrance: the tablets of the tables and online payment.
"""

# the header nginx puts on a request of the public entrance, and takes off every other request
ENTRANCE_HEADER = "X-Ury-Entrance"

HTTP_METHODS = ("GET", "HEAD", "POST")
PAGE = "/order"
API_PREFIX = "/api/method/ury.ury.api.self_ordering."

GUEST_METHODS = frozenset(
	(
		"get_ordering_context",
		"get_customer_menu",
		"get_customer_product",
		"set_session_language",
		"get_customer_order",
		"preview_customer_cart",
		"confirm_age",
		"add_customer_items",
		"request_bill",
		"request_assistance",
		"get_order_status",
	)
)

# called by the ordering page, not offered at the public entrance
NOT_OFFERED_METHODS = frozenset(
	("device_status", "create_payment_request", "get_payment_status", "share_payment_link")
)

# an argument the public entrance does not take, whatever its value
CALL_ARGUMENT = "cmd"

# the arguments with which a tablet or kiosk of the shop asks for its ordering context
DEVICE_ARGUMENTS = ("device_id", "device_credential")


def is_marked(headers):
	"""Whether the request came through the public entrance. Any value of the header counts."""
	return bool(headers.get(ENTRANCE_HEADER))


def why_not(http_method, path, arguments):
	"""None when the public entrance offers what is asked for, else a short word for what it is not.

	`path` is the path the server routes by, `arguments` are the arguments as the server has read them."""
	if http_method not in HTTP_METHODS:
		return "http method"
	if CALL_ARGUMENT in arguments:
		return "arguments"
	if path == PAGE or path.startswith(PAGE + "/"):
		if ".." in path.split("/"):
			return "path"
		# the page that sets up a tablet, wherever in the ordering page it is opened
		if path.rstrip("/").endswith("/setup"):
			return "setup page"
		return None
	if path.startswith(API_PREFIX):
		method = path[len(API_PREFIX) :]
		if method not in GUEST_METHODS:
			return "method"
		if method == "get_ordering_context" and any(name in arguments for name in DEVICE_ARGUMENTS):
			return "device"
		return None
	return "path"
