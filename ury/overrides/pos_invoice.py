from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal

import frappe
from frappe import _
from frappe.utils import cint, flt
from erpnext.accounts.doctype.pos_invoice.pos_invoice import POSInvoice
from erpnext.controllers.taxes_and_totals import calculate_taxes_and_totals
from erpnext.stock.get_item_details import NOT_APPLICABLE_TAX

# POS Profile.custom_tax_rounding -> how the fraction of the tax is handled
ROUNDING_MODES = {
	"Round Down": ROUND_FLOOR,
	"Round Half Up": ROUND_HALF_UP,
	"Round Up": ROUND_CEILING,
}
DEFAULT_ROUNDING = "Round Down"


class URYPOSInvoice(POSInvoice):
	"""POS Invoice for URY.

	One change: the tax of every rate is calculated once per invoice from the total of
	that rate's taxable amounts and rounded as the shop configured (default: rounded
	down), instead of per item row (docs/design/jp-tax-design.md, 4.4).

	Whenever ERPNext is upgraded, compare `URYTaxesAndTotals.round_off_totals` with
	the parent method (see CLAUDE.md).
	"""

	def calculate_taxes_and_totals(self):
		# a pair tax found by a former calculation of this object is looked at again (the partner may have changed). Not
		# when the bill is being submitted (docstatus 1 while it is saved): that is not looked at again, it keeps it.
		if self.flags.get("merged_tax_auto") and self.docstatus == 0:
			self.flags.merged_tax_override = None
			self.flags.merged_tax_auto = False
		self._calculate_once()
		override = self._merged_pair_override()
		if override:
			# the bill made later takes its part of the tax of the merged bill, rounded once for the whole (2026-11-09)
			self.flags.merged_tax_override = override
			self.flags.merged_tax_auto = True
			self._calculate_once()

	def _calculate_once(self):
		self.validate_discount_on()
		self.flags.taxable_by_rate = {}
		self.flags.gross_by_rate = {}
		if price_mode_of(self) == TAX_INCLUSIVE:
			# the restaurant's menu prices include the tax: the rows of the tax template are inclusive for this bill
			# (the template itself stays as it is, so the two modes share it; docs/design/tax-inclusive-mode.md)
			for row in self.get("taxes") or []:
				if row.charge_type == "On Net Total":
					row.included_in_print_rate = 1
		# same as AccountsController.calculate_taxes_and_totals, with our calculation
		URYTaxesAndTotals(self)
		self.calculate_commission()
		self.calculate_contribution()

	def _merged_pair_override(self):
		"""For an open bill that is the LATER one of a merged pair: {tax account: its tax}, so that the two bills together have
		the tax of each rate rounded once (docs/design/jp-tax-design.md). None for every other bill (not merged, the bill made
		first, a bill that is paid or cancelled, or a pair tax that `merged_bill.apply_pair_tax` has set already).

		This keeps the amounts SAVED on both open bills equal to what the payment dialog, the receipt and the payment will
		say, so the detail, the list and the cards (which show the saved amounts) agree with them."""
		if self.flags.get("merged_tax_override") or self.docstatus != 0 or not self.name or self.get("is_return"):
			return None
		partner_name = self.get("custom_merged_pos_invoice")
		if not partner_name:
			return None
		row = frappe.db.get_value(
			"POS Invoice", partner_name, ["docstatus", "creation", "custom_merged_pos_invoice"], as_dict=True
		)
		if not row or row.docstatus == 2 or row.custom_merged_pos_invoice != self.name:
			return None
		if (str(self.get("creation") or ""), self.name) <= (str(row.creation), partner_name):
			return None  # this is the bill made first: it keeps the tax it rounds for itself

		partner = frappe.get_doc("POS Invoice", partner_name)
		# a discount on a merged bill is the same percentage on both bills
		partner.additional_discount_percentage = self.get("additional_discount_percentage")
		partner.discount_amount = 0
		partner._calculate_once()
		merged = merged_tax_by_account(partner, self)
		first = own_tax_by_account(partner)
		return {account: float(tax - first.get(account, 0)) for account, tax in merged.items()}

	def validate_discount_on(self):
		"""In Japan a discount on the whole order is taken off the amount without tax
		(Net Total), so the tax of each rate is calculated on what is left. ERPNext's
		default, a discount on the grand total, shares the discount out over the tax rows
		and cannot be rounded per rate: refuse it instead of calculating it silently.

		The POS Profile decides: ERPNext copies its `apply_discount_on` to the invoice only
		when the POS fields are set for a new document, and URY creates its invoices
		without that, so the invoice would keep the field's default (Grand Total)."""
		if not is_japanese(self):
			return
		profile_value = self.get("pos_profile") and frappe.get_cached_value(
			"POS Profile", self.pos_profile, "apply_discount_on"
		)
		if profile_value:
			self.apply_discount_on = profile_value
		if not (self.get("discount_amount") or self.get("additional_discount_percentage")):
			return
		if self.get("apply_discount_on") != "Grand Total":
			return
		frappe.throw(
			_("A discount on the whole order must be applied on Net Total. Set 'Apply Discount On' of POS Profile {0} to Net Total.").format(
				frappe.bold(self.get("pos_profile") or "")
			),
			title=_("Discount"),
		)


TAX_INCLUSIVE = "Tax Inclusive"
TAX_EXCLUSIVE = "Tax Exclusive"


def price_mode_of(doc):
	"""The price mode of the restaurant an invoice belongs to (URY Restaurant.price_mode); Tax Exclusive when the
	restaurant has none, which is what every site had before the setting existed."""
	restaurant = doc.get("restaurant")
	if not restaurant and doc.get("pos_profile"):
		restaurant = frappe.get_cached_value("POS Profile", doc.pos_profile, "restaurant")
	mode = restaurant and frappe.get_cached_value("URY Restaurant", restaurant, "price_mode")
	return mode if mode == TAX_INCLUSIVE else TAX_EXCLUSIVE


def is_inclusive(doc):
	"""True for an invoice whose prices include the tax (its tax rows are inclusive). Read from the saved rows, so a bill
	keeps the mode it was made in when the setting is changed later."""
	return any(
		row.get("charge_type") == "On Net Total" and cint(row.get("included_in_print_rate")) for row in doc.get("taxes") or []
	)


def tax_of_gross(gross, rate, precision, mode):
	"""The tax contained in `gross` (tax included) at `rate` percent, cut the way the shop configured."""
	quantum = Decimal(1).scaleb(-precision)
	return (Decimal(str(gross)) * Decimal(str(rate)) / (100 + Decimal(str(rate)))).quantize(quantum, rounding=ROUNDING_MODES[mode])


def is_japanese(doc):
	return doc.get("currency") == "JPY" and frappe.get_cached_value("Company", doc.company, "country") == "Japan"


class URYTaxesAndTotals(calculate_taxes_and_totals):
	def round_off_totals(self, tax):
		rounded = self.tax_rounded_by_rate(tax)
		if rounded is None:
			return super().round_off_totals(tax)

		tax.tax_amount = tax.tax_amount_after_discount_amount = rounded

	def calculate_totals(self):
		if price_mode_of(self.doc) == TAX_INCLUSIVE:
			self.rebuild_inclusive_totals()
		super().calculate_totals()

	def rebuild_inclusive_totals(self):
		"""Prices that include the tax (Tax Inclusive mode). ERPNext rounds the net amount of every line, so the net amounts
		plus the tax came to a yen or two more or less than the total the guest pays. Here the total is the sum of the
		prices; for each tax rate the tax in it is cut ONCE (as the shop configured), and the net amounts of the lines
		are the rest, shared out so that they add up exactly (the yen left over goes to the lines with the biggest
		fraction, ties to the first line). Net total + tax = total, always.

		An item that is not taxed at a row's rate (a service charge item with 0%) is its own net amount."""
		doc = self.doc
		rows = [t for t in doc.taxes if t.charge_type == "On Net Total" and cint(t.included_in_print_rate)]
		if not rows or not doc.items or doc.taxes[0].precision("tax_amount"):
			return  # the shop's currency has decimals: ERPNext's own calculation
		mode = self.rounding_mode()
		sign = -1 if doc.get("is_return") else 1
		discounted = self.discount_amount_applied
		override = doc.flags.get("merged_tax_override") or {}
		original = self.original_returned_whole() if doc.get("is_return") else None

		groups = {}  # (row index, rate) -> [(item, gross Decimal)]
		untaxed = []
		for item in self._items:
			rate_of_item = None
			for tax in rows:
				rate = self._get_tax_rate(tax, self._load_item_tax_rate(item.item_tax_rate))
				if rate != NOT_APPLICABLE_TAX and rate:
					rate_of_item = (tax.idx, Decimal(str(rate)))
					break
			gross = Decimal(repr(round(item.amount, 9)))
			if discounted:
				percentage = flt(doc.get("additional_discount_percentage"))
				if percentage:
					gross = gross * (100 - Decimal(str(percentage))) / 100
				else:
					# a discount amount has been taken off the net amount of the line: net x (1 + rate)
					base = Decimal(repr(round(item.net_amount, 9)))
					gross = base * (1 + (rate_of_item[1] / 100 if rate_of_item else 0))
			if rate_of_item:
				groups.setdefault(rate_of_item, []).append((item, gross))
			else:
				untaxed.append((item, gross))

		quantum = Decimal(1)
		tax_by_row, net_by_row, taxable_flags, gross_flags = {}, {}, {}, {}
		for (idx, rate), members in groups.items():
			# a discount in percent is cut down to the yen (docs/design/tax-inclusive-mode.md); amounts without one are whole yen
			cut = ROUND_FLOOR if discounted and flt(doc.get("additional_discount_percentage")) else ROUND_HALF_UP
			total = sum((abs(g) for _i, g in members), Decimal(0)).quantize(quantum, rounding=cut)
			account = doc.taxes[idx - 1].account_head
			if account in override:
				tax = Decimal(str(override[account]))
			elif original is not None and any(r.account_head == account for r in original.taxes):
				tax = sum((Decimal(str(r.tax_amount)) for r in original.taxes if r.account_head == account), Decimal(0))
			else:
				tax = tax_of_gross(total, rate, 0, mode)
			net_total = total - abs(tax)
			# the net amounts of the lines: floor of the exact share, the yen left over to the biggest fractions
			exact = [abs(g) * 100 / (100 + rate) for _i, g in members]
			floors = [e.to_integral_value(rounding=ROUND_FLOOR) for e in exact]
			left = int(net_total - sum(floors))
			order = sorted(range(len(members)), key=lambda k: (-(exact[k] - floors[k]), k))
			for k in order[: max(left, 0)]:
				floors[k] += 1
			for (item, _g), net in zip(members, floors):
				self._set_net(item, sign * net)
			tax_by_row[idx] = tax_by_row.get(idx, Decimal(0)) + abs(tax)
			net_by_row[idx] = net_by_row.get(idx, Decimal(0)) + net_total
			taxable_flags.setdefault(idx, {})[float(rate)] = float(sign * net_total)
			gross_flags.setdefault(idx, {})[float(rate)] = float(sign * total)
		for item, gross in untaxed:
			self._set_net(item, gross.quantize(quantum, rounding=ROUND_HALF_UP))

		doc.net_total = flt(sum(flt(item.net_amount) for item in self._items), doc.precision("net_total"))
		doc.base_net_total = flt(doc.net_total * doc.conversion_rate, doc.precision("base_net_total"))
		for i, tax in enumerate(doc.taxes):
			if tax.idx in tax_by_row:
				tax.tax_amount = tax.tax_amount_after_discount_amount = float(sign * tax_by_row[tax.idx])
				tax.net_amount = float(sign * net_by_row[tax.idx])
			elif tax in rows:
				tax.tax_amount = tax.tax_amount_after_discount_amount = 0.0
				tax.net_amount = 0.0
			self._set_in_company_currency(tax, ["tax_amount", "tax_amount_after_discount_amount", "net_amount"])
			self.set_cumulative_total(i, tax)
			self._set_in_company_currency(tax, ["total"])
		doc.flags.setdefault("taxable_by_rate", {}).update(taxable_flags)
		doc.flags.setdefault("gross_by_rate", {}).update(gross_flags)
		self.grand_total_diff = 0

	def _set_net(self, item, net):
		item.net_amount = flt(net, item.precision("net_amount"))
		item.net_rate = flt(item.net_amount / item.qty, item.precision("net_rate")) if item.qty else 0
		self._set_in_company_currency(item, ["net_rate", "net_amount"])

	def tax_rounded_by_rate(self, tax):
		"""The tax of the row, or None when ERPNext's own calculation applies."""
		doc = self.doc
		if tax.charge_type != "On Net Total" or tax.get("included_in_print_rate"):
			return None
		# A discount on the grand total is shared out by ERPNext after the taxes are known
		if doc.get("apply_discount_on") == "Grand Total" and (
			doc.get("discount_amount") or doc.get("additional_discount_percentage")
		):
			return None

		precision = tax.precision("tax_amount")
		quantum = Decimal(1).scaleb(-precision)
		mode = ROUNDING_MODES[self.rounding_mode()]

		net_by_rate = {}
		for item in self._items:
			rate = self._get_tax_rate(tax, self._load_item_tax_rate(item.item_tax_rate))
			# An item that is not taxed at this row's rate (the item tax template lists the
			# other rates with 0) adds to `tax.net_amount` but not to the tax of this rate.
			if rate == NOT_APPLICABLE_TAX or not rate:
				continue
			net_by_rate[Decimal(str(rate))] = net_by_rate.get(Decimal(str(rate)), Decimal(0)) + Decimal(
				repr(round(item.net_amount, 9))
			)

		# for the receipt and the preview: the amount each rate is calculated on
		self.doc.flags.setdefault("taxable_by_rate", {})[tax.idx] = {
			float(rate): float(net) for rate, net in net_by_rate.items()
		}

		if doc.get("is_return"):
			return self.tax_of_return(tax, net_by_rate, quantum, mode)

		total = sum(
			((net * rate / 100).quantize(quantum, rounding=mode) for rate, net in net_by_rate.items()),
			Decimal(0),
		)
		# a bill merged into another (会計合算) takes what is left of the tax of the two bills together
		# (`apply_pair_tax`): the tax of each rate is rounded once for the merged bill
		override = doc.flags.get("merged_tax_override") or {}
		if tax.account_head in override:
			return float(override[tax.account_head])
		return float(total)

	def tax_of_return(self, tax, net_by_rate, quantum, mode):
		"""The tax of a return (Credit Note), which has negative amounts. ERPNext would cut the NEGATIVE tax, -150.5 down to
		-151, a yen more than the 150 of the original, and the cash paid back would be a yen more than was paid.

		* the whole invoice: exactly the tax of the original, row by row (also the bill made later of a merged pair, whose
		  tax is its part of the tax of the merged bill);
		* a part: the tax of the absolute amount, cut once per rate as the shop configured, then made negative."""
		original = self.original_returned_whole()
		if original:
			rows = [row for row in original.taxes if row.account_head == tax.account_head]
			if rows:
				return -float(sum(Decimal(str(row.tax_amount)) for row in rows))
		total = sum(
			((abs(net) * rate / 100).quantize(quantum, rounding=mode) for rate, net in net_by_rate.items()),
			Decimal(0),
		)
		return -float(total)

	def original_returned_whole(self):
		"""The invoice this return gives back as a whole (every dish and quantity, the same discount, nothing returned before),
		or None: a part of an invoice, or a return of what is left after a part."""
		doc = self.doc
		against = doc.get("return_against")
		if not against:
			return None
		original = frappe.get_doc("POS Invoice", against)
		if original.docstatus != 1:
			return None
		sold, given_back = {}, {}
		for row in original.items:
			sold[row.item_code] = sold.get(row.item_code, 0) + row.qty
		for row in doc.items:
			given_back[row.item_code] = given_back.get(row.item_code, 0) - row.qty
		if sold != given_back:
			return None
		if abs(flt(doc.get("discount_amount"))) != flt(original.get("discount_amount")) or flt(
			doc.get("additional_discount_percentage")
		) != flt(original.get("additional_discount_percentage")):
			return None
		earlier = frappe.db.exists(
			"POS Invoice", {"return_against": against, "docstatus": 1, "name": ("!=", doc.get("name") or "")}
		)
		return None if earlier else original

	def rounding_mode(self):
		profile = self.doc.get("pos_profile")
		mode = profile and frappe.get_cached_value("POS Profile", profile, "custom_tax_rounding")
		return mode if mode in ROUNDING_MODES else DEFAULT_ROUNDING


def tax_of_rate(net, rate, precision, mode):
	"""The tax of `net` at `rate` percent, cut the way the shop configured (`mode` is a key of ROUNDING_MODES)."""
	quantum = Decimal(1).scaleb(-precision)
	return (Decimal(str(net)) * Decimal(str(rate)) / 100).quantize(quantum, rounding=ROUNDING_MODES[mode])


def rounding_mode_of(doc):
	profile = doc.get("pos_profile")
	mode = profile and frappe.get_cached_value("POS Profile", profile, "custom_tax_rounding")
	return mode if mode in ROUNDING_MODES else DEFAULT_ROUNDING


def net_by_rate_of(doc):
	"""{tax account: {rate: net amount}} of an invoice that has just been calculated. In Tax Inclusive mode it is the amount
	WITH the tax (what the tax is cut from), see `tax_of_base`."""
	taxable = doc.flags.get("gross_by_rate" if price_mode_of(doc) == TAX_INCLUSIVE else "taxable_by_rate") or {}
	result = {}
	for tax in doc.taxes:
		for rate, net in (taxable.get(tax.idx) or {}).items():
			account = result.setdefault(tax.account_head, {})
			account[rate] = account.get(rate, 0) + net
	return result


def tax_of_base(doc, amount, rate, precision, mode):
	"""The tax of one rate from `net_by_rate_of`: from the net amount (Tax Exclusive) or cut out of the total with the
	tax (Tax Inclusive)."""
	if price_mode_of(doc) == TAX_INCLUSIVE:
		return tax_of_gross(amount, rate, precision, mode)
	return tax_of_rate(amount, rate, precision, mode)


def merged_tax_by_account(first, second):
	"""The tax of each tax account for the two invoices as ONE bill: the net amounts of each rate added, the tax of the
	rate cut once. {account: tax}. Both invoices must have been calculated."""
	mode = rounding_mode_of(first)
	net_first, net_second = net_by_rate_of(first), net_by_rate_of(second)
	precision = (first.taxes or second.taxes)[0].precision("tax_amount") if (first.taxes or second.taxes) else 0
	result = {}
	for account in set(net_first) | set(net_second):
		rates = set(net_first.get(account, {})) | set(net_second.get(account, {}))
		result[account] = sum(
			(
				tax_of_base(first, net_first.get(account, {}).get(rate, 0) + net_second.get(account, {}).get(rate, 0), rate, precision, mode)
				for rate in rates
			),
			Decimal(0),
		)
	return result


def own_tax_by_account(doc):
	"""The tax of each tax account of one invoice as it was rounded for itself."""
	mode = rounding_mode_of(doc)
	precision = doc.taxes[0].precision("tax_amount") if doc.taxes else 0
	return {
		account: sum((tax_of_base(doc, net, rate, precision, mode) for rate, net in by_rate.items()), Decimal(0))
		for account, by_rate in net_by_rate_of(doc).items()
	}
