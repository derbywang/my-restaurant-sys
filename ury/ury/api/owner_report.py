"""Manual entrances of the owner's daily report: look at it, or send it now. For the System Manager only (the
owner's address is a secret and a send is seen by the owner)."""

import frappe

from ury.ury.owner_report import aggregate, service


def require_system_manager():
	"""The decision is the role System Manager (Administrator has it); not the report permission of the managers."""
	if "System Manager" not in frappe.get_roles():
		frappe.throw("Only the System Manager may use the owner report.", frappe.PermissionError)


@frappe.whitelist(methods=["GET"])
def preview_owner_report(day=None):
	"""The report of a business day (default: the last finished one) as text. Sends nothing, writes nothing."""
	require_system_manager()
	return service.preview(day)


@frappe.whitelist(methods=["POST"])
def send_owner_report_now(day=None, target="preview", force=0):
	"""Send the report now. `target` "preview" (the address for looking at it; the default) or "owner".
	A day already sent to the owner is not sent again unless `force` is 1 (it is counted in the log)."""
	require_system_manager()
	day = day or aggregate.previous_business_day(cutoff=service.settings()["cutoff"])
	return {"day": str(frappe.utils.getdate(day)), **service.deliver(day, target, scheduled=False, force=bool(frappe.utils.cint(force)))}
