"""Which invoices the job that runs every minute takes up (ury_kot_validation.kotValidationThread).

The job is for open orders that have no kitchen ticket. A return (Credit Note) that is still a draft is not an order:
nothing is cooked for it.

These tests are only about which invoices the job takes up. What it does with one (`process_invoice`) is not looked at
here; where a test needs the job to run through its list, that step is replaced.

These tests write data (orders, a payment, a return): run them on a trial site first (scripts/trial_run.sh).
"""

from unittest.mock import patch

import frappe
from frappe.utils import add_to_date, now_datetime

from ury.overrides.test_return_tax import ReturnTaxCase
from ury.setup.test_site import CASHIER, CUSTOMER, FOOD_ITEM, TABLES, as_user, place_order
from ury.ury.api.ury_kot_validation import get_unprocessed_invoices, kotValidationThread

PROCESS = "ury.ury.api.ury_kot_validation.process_invoice"


class TestWhichInvoicesTheJobTakesUp(ReturnTaxCase):
	def made_minutes_ago(self, invoice, minutes=2):
		"""The job looks at the drafts made between five minutes and one minute ago."""
		frappe.db.set_value(
			"POS Invoice", invoice, "creation", add_to_date(now_datetime(), minutes=-minutes), update_modified=False
		)
		frappe.db.commit()

	def open_order(self, table=1):
		return place_order(CASHIER, [(FOOD_ITEM, 1)], table=TABLES[table], customer=CUSTOMER)

	def draft_return(self):
		original = self.sale([(FOOD_ITEM, 1)])
		ret = self.build_return(original.name)
		with as_user(CASHIER):
			ret.flags.ignore_permissions = True
			ret.insert(ignore_permissions=True)
		frappe.db.commit()
		self.assertEqual((ret.docstatus, ret.is_return), (0, 1))
		return ret.name

	def looked_up(self):
		found = get_unprocessed_invoices(add_to_date(now_datetime(), minutes=-5), add_to_date(now_datetime(), minutes=-1))
		return {row.name for row in found}

	def handed_on_by_the_job(self):
		with patch(PROCESS) as process:
			kotValidationThread()
		return {call.args[0].name for call in process.call_args_list}

	def test_a_draft_return_is_not_taken_up(self):
		ret = self.draft_return()
		self.made_minutes_ago(ret)
		self.assertNotIn(ret, self.looked_up())
		self.assertNotIn(ret, self.handed_on_by_the_job())

	def test_an_open_order_is_taken_up_as_before_also_next_to_a_draft_return(self):
		ret = self.draft_return()
		order = self.open_order()
		self.made_minutes_ago(ret)
		self.made_minutes_ago(order)
		self.assertEqual(self.looked_up(), {order})
		self.assertEqual(self.handed_on_by_the_job(), {order})

	def test_the_time_the_job_looks_at_is_as_before(self):
		young, old = self.open_order(table=1), self.open_order(table=2)
		self.made_minutes_ago(young, minutes=0)
		self.made_minutes_ago(old, minutes=10)
		self.assertFalse(self.looked_up() & {young, old})

	def test_with_only_a_draft_return_nothing_is_made(self):
		"""Nothing is replaced here: the job runs as it is."""
		ret = self.draft_return()
		self.made_minutes_ago(ret)
		kotValidationThread()
		self.assertEqual(frappe.get_all("URY KOT", filters={"invoice": ret}), [])
