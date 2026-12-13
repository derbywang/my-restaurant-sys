# Run on the test site:
# bench --site ury-test.localhost run-tests --module ury.setup.test_workspace_shortcuts
"""The shortcuts of the URY workspace: in the file for a new site, added by a patch on an existing one."""

import json

import frappe

from ury.patches.v3_0 import add_workspace_shortcuts
from ury.setup.test_site import URYTestCase


def definition():
	with open(frappe.get_app_path("ury", "ury", "workspace", "ury", "ury.json"), encoding="utf-8") as file:
		return json.load(file)


def shortcuts_in(content):
	return [block["data"]["shortcut_name"] for block in json.loads(content) if block["type"] == "shortcut"]


class TestTheWorkspaceShortcuts(URYTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)

	def workspace(self):
		return frappe.get_doc("Workspace", "URY")

	def as_before(self):
		"""The workspace of a site of before, with a shortcut its user added."""
		workspace = self.workspace()
		workspace.set("shortcuts", [])
		workspace.append("shortcuts", {"type": "DocType", "link_to": "Item", "label": "Item"})
		content = [block for block in json.loads(workspace.content) if block["type"] != "shortcut"]
		content.append({"id": "users_own", "type": "shortcut", "data": {"shortcut_name": "Item", "col": 3}})
		workspace.content = json.dumps(content)
		workspace.save(ignore_permissions=True)
		return content

	def test_a_new_site_has_them_from_the_file(self):
		file = definition()
		self.assertEqual([row["link_to"] for row in file["shortcuts"]], list(add_workspace_shortcuts.DOCTYPES))
		self.assertEqual(shortcuts_in(file["content"]), list(add_workspace_shortcuts.DOCTYPES))

	def test_an_existing_site_gets_them_and_keeps_its_own(self):
		before = self.as_before()
		add_workspace_shortcuts.execute()
		workspace = self.workspace()
		wanted = ["Item", *add_workspace_shortcuts.DOCTYPES]
		self.assertEqual([row.link_to for row in workspace.shortcuts], wanted)
		self.assertEqual(shortcuts_in(workspace.content), wanted)
		self.assertEqual(json.loads(workspace.content)[: len(before)], before)
		self.assertEqual([row.label for row in workspace.links][0], "URY Setup")
		self.assertEqual([row.custom_block_name for row in workspace.custom_blocks], ["URY POS"])

	def test_twice_adds_nothing(self):
		self.as_before()
		add_workspace_shortcuts.execute()
		content = self.workspace().content
		add_workspace_shortcuts.execute()
		self.assertEqual(self.workspace().content, content)
		self.assertEqual(len(self.workspace().shortcuts), 1 + len(add_workspace_shortcuts.DOCTYPES))

	def test_one_the_user_added_already_is_not_added_again(self):
		self.as_before()
		workspace = self.workspace()
		workspace.append("shortcuts", {"type": "DocType", "link_to": "POS Invoice", "label": "お会計"})
		workspace.save(ignore_permissions=True)
		add_workspace_shortcuts.execute()
		links = [row.link_to for row in self.workspace().shortcuts]
		self.assertEqual(links.count("POS Invoice"), 1)
		self.assertEqual(len(links), 1 + len(add_workspace_shortcuts.DOCTYPES))
