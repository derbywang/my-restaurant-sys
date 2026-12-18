"""The numbers of the owner's daily report (docs/design/owner-reports.md, v1).

`summarize` is a pure function over plain rows, so the rules (what is counted, how a return and the
change are treated, the self-check) can be tested without any document. `collect` reads the rows.

Rules:
- Only submitted invoices (`docstatus = 1`) are counted, and the business day does not depend on the
  closing of a shift (the `status` of an invoice is not looked at).
- The business day D runs from D `cutoff` to D+1 `cutoff` (site config `ury_owner_report_day_cutoff`, default
  05:00; the shop is open 24 hours, so midnight cannot be the border). An invoice belongs to the business day of
  its `posting_date` + `posting_time`: ERPNext sets them to "now" at every save, so for a submitted invoice they
  are the moment the payment was completed (an order started at 04:50 and paid at 05:10 is a sale of 05:10;
  `creation` is the start of the order and `modified` changes later, when a closing consolidates the invoice).
  A cutoff exactly at 05:00:00 belongs to the new day.
- A draft invoice is never counted; the ones not paid at the cutoff are reported as a count and an amount.
- Sales are the net amount including tax: the normal invoices minus the returns. The number of
  invoices counts the normal invoices only (`is_return = 0`). The average per invoice is the normal invoices'
  total (before the returns are taken off) divided by that number.
- Per payment method: the amounts of the payment rows; the change is taken out of the cash row.
- Self-check: the payments add up to the sales. A mismatch is reported, never hidden.
"""

from datetime import timedelta

import frappe
from frappe.utils import add_to_date, cint, flt, get_datetime, get_time, getdate, now_datetime

# the tolerance of the self-check: the amounts are whole yen
TOLERANCE = 0.5


DEFAULT_CUTOFF = "05:00"


def cutoff_delta(cutoff=DEFAULT_CUTOFF):
	"""The cutoff "HH:MM" as the time after midnight."""
	moment = get_time(cutoff or DEFAULT_CUTOFF)
	return timedelta(hours=moment.hour, minutes=moment.minute, seconds=moment.second)


def business_day_of(moment, cutoff=DEFAULT_CUTOFF):
	"""The business day a moment (a posting time) belongs to."""
	return getdate(get_datetime(moment) - cutoff_delta(cutoff))


def previous_business_day(now=None, cutoff=DEFAULT_CUTOFF):
	"""The latest business day that is over: with a cutoff at 05:00, 02:00 on the 17th is still the 16th, so the
	finished day is the 15th."""
	now = get_datetime(now) if now else now_datetime()
	return business_day_of(now, cutoff) - timedelta(days=1)


def window(day, cutoff=DEFAULT_CUTOFF):
	"""[start, end) of a business day."""
	start = get_datetime(f"{getdate(day)} 00:00:00") + cutoff_delta(cutoff)
	return start, start + timedelta(days=1)


def invoice_total(invoice):
	"""What the customer owes: the rounded total when there is one."""
	return flt(invoice.get("rounded_total")) or flt(invoice.get("grand_total"))


def summarize(invoices, payments, cash_modes=()):
	"""`invoices`: dicts (name, is_return, rounded_total, grand_total, change_amount); `payments`: dicts
	(parent, mode_of_payment, amount). Returns the numbers of one branch's business day."""
	sales = invoices_count = returns_count = 0
	returns_total = 0.0
	gross = 0.0
	by_mode = {}
	by_invoice = {}
	for p in payments:
		by_invoice.setdefault(p["parent"], []).append(p)

	for inv in invoices:
		total = invoice_total(inv)
		sales += total
		if cint(inv.get("is_return")):
			returns_count += 1
			returns_total += total
		else:
			invoices_count += 1
			gross += total

		rows = by_invoice.get(inv["name"], [])
		amounts = [[p["mode_of_payment"], flt(p["amount"])] for p in rows]
		change = flt(inv.get("change_amount"))
		if change and amounts:
			cash = [a for a in amounts if a[0] in cash_modes] or amounts[:1]
			cash[0][1] -= change
		for mode, amount in amounts:
			by_mode[mode] = by_mode.get(mode, 0.0) + amount

	paid = sum(by_mode.values())
	difference = paid - sales
	return {
		"sales": sales,
		"gross": gross,
		"invoices": invoices_count,
		"average": (gross / invoices_count) if invoices_count else 0.0,  # before the returns are taken off
		"returns": {"count": returns_count, "total": returns_total},
		"by_mode": sorted(by_mode.items(), key=lambda kv: -abs(kv[1])),
		"paid": paid,
		"difference": difference,
		"self_check_ok": abs(difference) < TOLERANCE,
	}


def open_shifts(branch, until):
	"""Shifts still open at the end of the business day (a note, not a number of the day)."""
	rows = frappe.get_all(
		"POS Opening Entry",
		filters={"docstatus": 1, "status": "Open", "branch": branch},
		fields=["name", "period_start_date"],
	)
	return len([r for r in rows if not r.period_start_date or get_datetime(r.period_start_date) < get_datetime(until)])


def cash_mode_names():
	return set(frappe.get_all("Mode of Payment", filters={"type": "Cash"}, pluck="name"))


def unpaid_at_cutoff(branch, start, end):
	"""The orders of the business day that were not paid when it ended, split by what happened until now:
	`still` = drafts (including the bills waiting for the payment), unpaid also now; `later` = invoices paid after
	the cutoff (they are a sale of the next business day). `count` / `total` are both together. What is not there
	any more (a draft that was deleted) is not seen, so a report made days later shows less than the one of the
	morning."""
	filters = {"creation": ["between", [start, end]], "is_return": 0}
	where = {"branch": branch or ["is", "not set"]}
	drafts = frappe.get_all("POS Invoice", filters={**filters, "docstatus": 0, **where}, fields=["rounded_total", "grand_total"])
	late = [
		r for r in frappe.get_all("POS Invoice", filters={**filters, "docstatus": 1, **where}, fields=["rounded_total", "grand_total", "posting_date", "posting_time"])
		if get_datetime(f"{r.posting_date} {r.posting_time}") >= end
	]

	def part(rows):
		return {"count": len(rows), "total": sum(invoice_total(r) for r in rows)}

	still, later = part(drafts), part(late)
	return {"count": still["count"] + later["count"], "total": still["total"] + later["total"], "still": still, "later": later}


def collect(day, cutoff=DEFAULT_CUTOFF):
	"""The report of a business day: one entry per branch that had invoices (or had an open shift)."""
	day = getdate(day)
	cash_modes = cash_mode_names()
	start, end = window(day, cutoff)
	fields = ["name", "branch", "is_return", "rounded_total", "grand_total", "change_amount", "posting_date", "posting_time"]
	candidates = frappe.get_all(
		"POS Invoice",
		filters={"docstatus": 1, "posting_date": ["between", [add_to_date(start, days=-1).date(), end.date()]]},
		fields=fields,
	)
	mine_all = [c for c in candidates if start <= get_datetime(f"{c.posting_date} {c.posting_time}") < end]
	opened = frappe.get_all("POS Opening Entry", filters={"docstatus": 1, "status": "Open"}, pluck="branch")
	branches = sorted({c.branch or "" for c in mine_all} | {b or "" for b in opened})

	result = []
	for branch in branches:
		mine = [c for c in mine_all if (c.branch or "") == branch]
		payments = (
			frappe.get_all("Sales Invoice Payment", parent_doctype="POS Invoice", filters={"parent": ["in", [m.name for m in mine]], "parenttype": "POS Invoice"}, fields=["parent", "mode_of_payment", "amount"])
			if mine
			else []
		)
		data = summarize(mine, payments, cash_modes)
		data["branch"] = branch
		data["open_shifts"] = open_shifts(branch or None, end)
		data["unpaid"] = unpaid_at_cutoff(branch, start, end)
		if mine or data["open_shifts"] or data["unpaid"]["count"]:
			result.append(data)
	return {"day": day, "cutoff": str(get_time(cutoff or DEFAULT_CUTOFF))[:5], "branches": result}
