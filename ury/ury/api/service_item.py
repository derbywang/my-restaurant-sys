"""The service charge item (URY Restaurant: service_charge_item).

The shop enters a service charge as 「1 yen item × the amount」. That line is money, not a dish: it has no kitchen ticket,
it is not part of the subtotal of the bill and its quantity may be far above what a dish may have. A restaurant without
the setting has no such item and nothing changes. The values are read with `.get`, so a site that is not migrated yet
behaves like a restaurant without the setting.
"""

import frappe

# what the POS lets a cashier enter for this item only (the other items stop at 99)
MAX_SERVICE_QUANTITY = 99999


def service_item_of(restaurant):
	if not restaurant:
		return None
	return frappe.get_cached_doc("URY Restaurant", restaurant).get("service_charge_item") or None


def service_items_of_branch(branch):
	"""The service charge items of the restaurants of a branch."""
	if not branch:
		return set()
	items = {service_item_of(name) for name in frappe.get_all("URY Restaurant", filters={"branch": branch}, pluck="name")}
	return items - {None}


def correctable_service_item(restaurant):
	"""The service charge item when the user may settle bills, else None. Its line is money, not a dish: who takes the money
	may lower or remove it, also where nobody may take a dish back (POS Profile `remove_items` off). The rule for dishes is
	not changed."""
	from ury.ury.api.pos_permissions import can_bill

	item = service_item_of(restaurant)
	return item if item and can_bill() else None
