"""Shortcuts on the URY workspace: the bills and the shifts (POS Invoice, POS Opening / Closing Entry) and the guest
ordering (its profile, with the button that prints the table QR codes, the devices and the sessions).

A new site gets them from ury/ury/workspace/ury/ury.json. That file's `modified` is deliberately NOT raised: Frappe
would then delete the workspace of an existing site and import the file again, and what the user added would be gone.
So an existing site gets them here, only the ones it does not have; nothing on the workspace is removed.
"""

import json

import frappe

DOCTYPES = (
	"POS Invoice", "POS Opening Entry", "POS Closing Entry",
	"URY Self Ordering Profile", "URY Ordering Device", "URY Ordering Session",
)


def execute():
	if not frappe.db.exists("Workspace", "URY"):
		return
	workspace = frappe.get_doc("Workspace", "URY")
	there = {row.link_to for row in workspace.shortcuts}
	missing = [doctype for doctype in DOCTYPES if doctype not in there]
	if not missing:
		return
	content = json.loads(workspace.content or "[]")
	for doctype in missing:
		workspace.append("shortcuts", {"type": "DocType", "link_to": doctype, "label": doctype})
		content.append(block(doctype))
	workspace.content = json.dumps(content, separators=(",", ":"))
	workspace.save(ignore_permissions=True)


def block(doctype):
	return {"id": "ury_" + frappe.scrub(doctype), "type": "shortcut", "data": {"shortcut_name": doctype, "col": 3}}
