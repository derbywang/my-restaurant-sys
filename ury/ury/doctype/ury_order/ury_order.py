# Copyright (c) 2023, Tridz Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

import json
import frappe
from ury.ury.api.branch_realtime import publish_to_branch
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt
from erpnext.controllers.queries import item_query
from ury.ury_pos.api import getBranch, getBranchRoom, getRoom, posOpening
from ury.ury.api.merged_bill import allocate_payments, apply_pair_tax, check_change_is_cash, check_expected_total, lock_for_payment
from ury.ury.api.pos_permissions import DISCOUNT_ROLES, can_reduce_sent_items, require_billing_permission
from ury.ury.api.service_item import correctable_service_item
from ury.ury.api.ury_kot_generate import kot_execute
from ury.ury.api.ury_kot_generate import process_items_for_cancel_kot

from frappe import cache


class URYOrder(Document):
    pass

def _require_staff_for_tables(*tables):
    """Merging tables is for the staff who take orders, at the branch of the tables."""
    if frappe.session.user == "Guest" or not frappe.has_permission("POS Invoice", "create"):
        frappe.throw(_("Not permitted"), frappe.PermissionError)
    if frappe.session.user != "Administrator" and "System Manager" not in frappe.get_roles():
        branch = getBranch()
        for table in tables:
            if frappe.db.get_value("URY Table", table, "branch") != branch:
                frappe.throw(_("Not permitted for a table of another branch"), frappe.PermissionError)


@frappe.whitelist()
def merge_free_tables(table1, table2):
    """Merges two tables in the same room; allows one occupied and one free."""
    return merge_tables_batch(table1, [table2])


@frappe.whitelist()
def merge_tables_batch(anchor_table, tables):

    if isinstance(tables, str):
        tables = json.loads(tables)

    _require_staff_for_tables(anchor_table, *[t for t in tables if t])

    targets = list(
        dict.fromkeys(
            t
            for t in tables
            if t and t != anchor_table
        )
    )

    if not targets:
        frappe.throw(
            _("Select at least one table to merge.")
        )

    room = frappe.db.get_value(
        "URY Table",
        anchor_table,
        "restaurant_room",
    )

    if not room:
        frappe.throw(
            _("Table not found.")
        )

    # Start from anchor cluster only
    cluster, table_map = _get_merge_cluster(
        anchor_table
    )

    cluster = set(cluster)

    for target in targets:

        target_room = frappe.db.get_value(
            "URY Table",
            target,
            "restaurant_room",
        )

        if target_room != room:
            frappe.throw(
                _("Cannot merge tables from different rooms.")
            )

        target_cluster, _target_table_map = _get_merge_cluster(
            target
        )

        # Prevent importing another merged group
        if len(target_cluster) > 1:
            frappe.throw(
                _(
                    "Cannot merge an already merged table."
                )
            )

        # Prevent occupied table merge
        occupied = frappe.db.get_value(
            "URY Table",
            target,
            "occupied",
        )

        if occupied:
            frappe.throw(
                _("Occupied tables cannot be merged.")
            )

        cluster.add(target)

    if _count_separate_active_orders(cluster) > 1:
        frappe.throw(
            _(
                "Cannot merge tables with separate active orders."
            )
        )

    cluster = sorted(cluster)

    # Make relationships symmetric
    for table in cluster:

        partners = [
            t
            for t in cluster
            if t != table
        ]

        frappe.db.set_value(
            "URY Table",
            table,
            "merged_with",
            ",".join(partners)
            if partners
            else None,
            update_modified=False,
        )

    # Sync order only to selected cluster
    _sync_active_order_with_merge_cluster(
        anchor_table
    )

    _reconcile_open_invoices_for_tables(
        cluster
    )

    frappe.db.commit()

    return True
def _append_merged_partner(table_name, partner):
    merged = frappe.db.get_value(
        "URY Table",
        table_name,
        "merged_with"
    ) or ""
    partners = _parse_merged_with(merged)
    if partner not in partners:
        partners.append(partner)
    frappe.db.set_value(
        "URY Table",
        table_name,
        "merged_with",
        ",".join(sorted(set(partners))),
    )

def table_seated_at(invoice):
    """When the guests of this bill sat down: the creation of the first bill of their split group (a split makes
    new bills for the same guests, the clock must not start again), else the creation of the bill itself. This is
    the time the table shows (`URY Table.latest_invoice_time`)."""
    group = invoice.get("custom_split_group")
    if group:
        first = frappe.db.sql(
            "select min(creation) from `tabPOS Invoice` where custom_split_group = %s and docstatus < 2", group
        )
        if first and first[0][0]:
            return first[0][0]
    return invoice.creation


def _sync_active_order_with_merge_cluster(table):

    members = _get_cluster_table_names(table)

    invoices = frappe.get_all(
        "POS Invoice",
        filters={
            "docstatus": 0,
            "invoice_printed": 0,
        },
        fields=[
            "name",
            "restaurant_table",
            "creation",
        ],
    )

    active = [
        x
        for x in invoices
        if x.restaurant_table in members
    ]

    if not active:
        return

    primary = sorted(
        active,
        key=lambda x: x.creation
    )[0]

    merged_tables = ",".join(
        sorted(
            [
                x
                for x in members
                if x != primary.restaurant_table
            ]
        )
    )

    frappe.db.set_value(
        "POS Invoice",
        primary.name,
        "custom_merged_tables",
        merged_tables,
        update_modified=False,
    )

    for table_name in members:

        frappe.db.set_value(
            "URY Table",
            table_name,
            {
                "occupied": 1,
                "latest_invoice_time": table_seated_at(frappe.get_doc("POS Invoice", primary.name)),
            },
        )

def _parse_merged_with(merged_with):
    if not merged_with:
        return []
    return [partner.strip() for partner in merged_with.split(",") if partner.strip()]


def _table_has_active_order(table_name):
    return bool(
        frappe.db.exists(
            "POS Invoice",
            {
                "docstatus": 0,
                "restaurant_table": table_name,
                "invoice_printed": 0,
            },
        )
    )


def _count_separate_active_orders(table_names):
    return sum(1 for name in table_names if _table_has_active_order(name))


def _get_merge_cluster(table):
    room = frappe.db.get_value("URY Table", table, "restaurant_room")
    if not room:
        frappe.throw(_("Table not found."))

    room_tables = frappe.get_all(
        "URY Table",
        filters={"restaurant_room": room},
        fields=["name", "merged_with", "occupied"],
    )
    table_by_name = {row.name: row for row in room_tables}

    if table not in table_by_name:
        frappe.throw(_("Table not found."))

    visited = set()
    members = []
    queue = [table]

    while queue:
        name = queue.pop(0)
        if name in visited:
            continue
        visited.add(name)
        members.append(name)

        row = table_by_name.get(name)
        if not row:
            continue

        for partner in _parse_merged_with(row.merged_with):
            if partner in table_by_name and partner not in visited:
                queue.append(partner)

    return members, table_by_name


def _get_cluster_table_names(table):
    if not table:
        return []
    try:
        members, _table_map = _get_merge_cluster(table)
        return members
    except Exception:
        return [table]


def _merged_partners_for_primary(primary_table):
    if not primary_table:
        return []
    members = _get_cluster_table_names(primary_table)
    return sorted(name for name in members if name != primary_table)


def _merged_partners_csv(primary_table):
    partners = _merged_partners_for_primary(primary_table)
    return ",".join(partners) if partners else None


def _normalize_merged_partners_csv(csv_value):
    if not csv_value:
        return []
    return sorted(_parse_merged_with(csv_value))


def _reconcile_invoice_merged_tables(invoice, persist=False):
    """Align custom_merged_tables on an invoice with the live table merge cluster."""
    primary = invoice.get("restaurant_table")
    if not primary:
        return invoice

    expected = _merged_partners_for_primary(primary)
    current = _normalize_merged_partners_csv(invoice.get("custom_merged_tables"))

    if expected == current:
        return invoice

    partners_value = ",".join(expected) if expected else None
    invoice.custom_merged_tables = partners_value

    if persist and invoice.get("name"):
        frappe.db.set_value(
            "POS Invoice",
            invoice.name,
            "custom_merged_tables",
            partners_value,
            update_modified=False,
        )

    return invoice


def _open_invoice_names_for_table(table):
    names = set()
    for row in frappe.get_all(
        "POS Invoice",
        filters={"docstatus": 0, "restaurant_table": table},
        fields=["name"],
    ):
        names.add(row.name)
    for row in frappe.get_all(
        "POS Invoice",
        filters={"docstatus": 0, "custom_merged_tables": ["like", f"%{table}%"]},
        fields=["name"],
    ):
        names.add(row.name)
    return names


def _reconcile_open_invoices_for_tables(table_names):
    seen = set()
    for table in table_names:
        for invoice_name in _open_invoice_names_for_table(table):
            if invoice_name in seen:
                continue
            seen.add(invoice_name)
            invoice = frappe.get_doc("POS Invoice", invoice_name)
            _reconcile_invoice_merged_tables(invoice, persist=True)


# A table that is closed for self ordering: the guests' sessions of that opening stop being valid.
# Releasing a table (bill printed, paid, cancelled) closes it; so does a transfer and the shift closing.
SELF_ORDER_CLOSE_FIELDS = {
    "self_order_open": 0,
    "self_order_opened_at": None,
    "self_order_opened_by": None,
    "self_order_opening": None,
}

def self_order_close_fields():
    """The fields to reset when a table closes for self ordering. Empty until the migration that adds
    the columns has run, so code that is ahead of the schema (a deploy in progress, a site not yet
    migrated) can still print, cancel and transfer."""
    return SELF_ORDER_CLOSE_FIELDS if frappe.db.has_column("URY Table", "self_order_open") else {}


def table_release_fields():
    return {
        "occupied": 0,
        "latest_invoice_time": None,
        "merged_with": None,
        **self_order_close_fields(),
    }


def release_merge_cluster_tables(table_or_tables):

    if isinstance(table_or_tables, (list, tuple, set)):
        cluster = list(table_or_tables)
    else:
        cluster = _get_table_group(table_or_tables)

    for member in cluster:
        frappe.db.set_value(
            "URY Table",
            member,
            table_release_fields(),
            update_modified=False,
        )

    frappe.db.commit()

def other_unprinted_orders_on_table(invoice):
    """The open orders that are not printed and are not `invoice`, on its table or the tables put together with it: guests
    who are at the table now. Empty when the table has nobody else (printed bills are guests at the register, not at the table)."""
    table = invoice.get("restaurant_table")
    if not table:
        return []
    cluster = _get_table_group(table, invoice.get("custom_merged_tables"))
    return frappe.get_all(
        "POS Invoice",
        filters={"docstatus": 0, "invoice_printed": 0, "name": ["!=", invoice.name]},
        or_filters=[["restaurant_table", "in", cluster]] + [["custom_merged_tables", "like", f"%{name}%"] for name in cluster],
        pluck="name",
    )


def unprinted_split_parts_on_table(invoice_name):
    """The other parts of a split bill (会計分割) that are on the same table as this bill and are not printed yet.

    The table is not free while one of them is: its guests are still there and have not been given a bill. Empty
    for a bill that was not split, for a part that moved to another table, and for the bill this one was merged
    with (a merged pair is printed and paid together)."""
    row = frappe.db.get_value(
        "POS Invoice",
        invoice_name,
        ["custom_split_group", "restaurant_table", "custom_merged_tables", "custom_merged_pos_invoice"],
        as_dict=True,
    )
    if not row or not row.custom_split_group or not row.restaurant_table:
        return []
    cluster = _get_table_group(row.restaurant_table, row.custom_merged_tables)
    parts = frappe.get_all(
        "POS Invoice",
        filters={
            "custom_split_group": row.custom_split_group,
            "docstatus": 0,
            "invoice_printed": 0,
            "name": ["not in", [invoice_name, row.custom_merged_pos_invoice or ""]],
            "restaurant_table": ["in", cluster],
        },
        fields=["name", "custom_merged_pos_invoice"],
        order_by="creation asc",
    )
    # a part whose merged partner is printed is printed with it (the pair is billed together)
    return [
        part.name
        for part in parts
        if not (
            part.custom_merged_pos_invoice
            and frappe.db.get_value("POS Invoice", part.custom_merged_pos_invoice, "invoice_printed")
        )
    ]


def release_table_of_invoice(invoice_name, table):
    """Free the table (and close self ordering on it) unless another part of the same split bill is still unprinted
    on it. A bill that was not split frees it, as always. Returns True when the table was freed."""
    if not table or unprinted_split_parts_on_table(invoice_name):
        return False
    release_merge_cluster_tables(table)
    return True


def printed_bills_on_table(table):
    """The orders of the table (or of the tables put together with it) whose bill is printed and not paid.

    A take away table has none: several printed bills waiting there are the normal case."""
    if not table or frappe.db.get_value("URY Table", table, "is_take_away"):
        return []
    cluster = set(_get_table_group(table))
    rows = frappe.get_all(
        "POS Invoice",
        filters={"docstatus": 0, "invoice_printed": 1, "is_return": 0},
        or_filters=[["restaurant_table", "in", list(cluster)]] + [["custom_merged_tables", "like", f"%{name}%"] for name in cluster],
        fields=["name", "restaurant_table", "custom_merged_tables"],
        order_by="creation asc",
    )
    # `like` also finds T-10 for T-1: the names of the merged tables are compared whole
    return [
        row.name
        for row in rows
        if row.restaurant_table in cluster or cluster & set(_parse_merged_with(row.custom_merged_tables))
    ]


@frappe.whitelist()
def release_tables_after_print(invoice):

    invoice_doc = frappe.get_doc(
        "POS Invoice",
        invoice,
    )

    if not frappe.has_permission("POS Invoice", "write", doc=invoice_doc):
        frappe.throw(_("Not permitted to release tables for this invoice"), frappe.PermissionError)

    tables = _get_table_group(
        invoice_doc.restaurant_table,
        invoice_doc.custom_merged_tables,
    )

    for table in tables:

        frappe.db.set_value(
            "URY Table",
            table,
            {
                "occupied": 0,
                "latest_invoice_time": None,
            },
        )

    frappe.db.commit()

    return True


def _has_open_pos_invoices_for_cluster(tables):

    if not tables:
        return False

    for table in tables:

        invoices = frappe.get_all(
            "POS Invoice",
            filters={
                "docstatus": 0,
                "restaurant_table": table,
            },
            fields=[
                "name",
                "invoice_printed",
            ],
        )

        for inv in invoices:
            if inv.invoice_printed == 0:
                return True


        merged = frappe.get_all(
            "POS Invoice",
            filters={
                "docstatus": 0,
                "custom_merged_tables": ["like", f"%{table}%"],
            },
            fields=[
                "name",
                "invoice_printed",
            ],
        )

        for inv in merged:

            if inv.invoice_printed == 0:
                return True

    return False


@frappe.whitelist()
def unmerge_tables(table):

    _require_staff_for_tables(table)

    cluster = _get_cluster_table_names(
        table
    )

    if len(cluster) <= 1:
        frappe.throw(
            _("Table is not merged.")
        )

    if _has_open_pos_invoices_for_cluster(
        cluster
    ):
        frappe.throw(
            _("Cannot unmerge active tables.")
        )

    for member in cluster:

        frappe.db.set_value(
            "URY Table",
            member,
            "merged_with",
            None,
        )

    frappe.db.commit()

    return True


def _get_table_group(restaurant_table, custom_merged_tables=None):
    tables = _get_cluster_table_names(restaurant_table)
    if custom_merged_tables:
        for table_name in custom_merged_tables.split(","):
            table_name = table_name.strip()
            if table_name and table_name not in tables:
                tables.append(table_name)
    return tables


def _has_open_pos_invoices_for_tables(tables):
    return _has_open_pos_invoices_for_cluster(tables)


def _free_tables_if_no_open_invoices(
    restaurant_table,
    custom_merged_tables=None,
):

    if not restaurant_table:
        return

    tables = _get_table_group(
        restaurant_table,
        custom_merged_tables,
    )

    if _has_open_pos_invoices_for_cluster(tables):
        return

    release_merge_cluster_tables(tables)


def _copy_invoice_item_fields(item_row, qty):
    return dict(
        item_code=item_row.item_code,
        item_name=item_row.item_name,
        qty=qty,
        rate=item_row.rate,
        price_list_rate=item_row.price_list_rate,
        base_price_list_rate=item_row.base_price_list_rate,
        comment=item_row.get("comment"),
        custom_course=item_row.get("custom_course"),
        cost_center=item_row.cost_center,
        uom=item_row.uom,
        conversion_factor=item_row.conversion_factor,
        warehouse=item_row.warehouse,
    )


@frappe.whitelist()
def split_bill(source_invoice, items_to_move, customer=None):
    """Move selected line items from a printed draft bill to a new sibling POS Invoice."""
    require_billing_permission()
    if isinstance(items_to_move, str):
        items_to_move = json.loads(items_to_move)

    source = frappe.get_doc("POS Invoice", source_invoice)

    if not frappe.has_permission("POS Invoice", "write", doc=source):
        frappe.throw(_("Not permitted to split this invoice."), frappe.PermissionError)

    try:
        user_branch = getBranch()
    except frappe.ValidationError:
        if frappe.session.user == "Administrator" or "System Manager" in frappe.get_roles():
            user_branch = None
        else:
            raise

    if user_branch and source.branch != user_branch:
        frappe.throw(_("Not permitted to split invoices from another branch."), frappe.PermissionError)

    if source.docstatus != 0:
        frappe.throw(_("Only draft invoices can be split."))

    move_map = {
        row["name"]: float(row["qty"])
        for row in items_to_move
        if row.get("name") and float(row.get("qty", 0)) > 0
    }
    if not move_map:
        frappe.throw(_("Select at least one item to move."))

    total_moving_qty = 0.0
    total_remaining_qty = 0.0
    for item in source.items:
        move_qty = move_map.get(item.name, 0)
        if move_qty > item.qty:
            frappe.throw(
                _("Cannot move more than available quantity for {0}.").format(item.item_name)
            )
        total_moving_qty += move_qty
        total_remaining_qty += item.qty - move_qty

    if total_moving_qty <= 0:
        frappe.throw(_("Select at least one item to move."))
    if total_remaining_qty <= 0:
        frappe.throw(_("At least one item must remain on the original bill."))

    new_invoice = frappe.new_doc("POS Invoice")
    header_fields = [
        "is_pos",
        "update_stock",
        "naming_series",
        "restaurant",
        "branch",
        "restaurant_table",
        "custom_restaurant_room",
        "custom_merged_tables",
        "waiter",
        "cashier",
        "pos_profile",
        "order_type",
        "no_of_pax",
        "customer",
        "customer_name",
        "selling_price_list",
        "taxes_and_charges",
        "company",
        "currency",
        "conversion_rate",
        "price_list_currency",
    ]
    for field in header_fields:
        if source.get(field) is not None:
            new_invoice.set(field, source.get(field))

    # the discount percentage of the bill applies to what was moved as well
    new_invoice.additional_discount_percentage = source.additional_discount_percentage

    split_group = source.get("custom_split_group") or frappe.generate_hash(length=10)
    source.custom_split_group = split_group

    new_invoice.custom_split_from = source.name
    new_invoice.custom_split_group = split_group
    # the part that moves keeps what the band of the bill said
    new_invoice.custom_bill_change = source.get("custom_bill_change")
    new_invoice.invoice_printed = 0
    new_invoice.invoice_created = 0

    if customer:
        new_invoice.customer = customer
        new_invoice.customer_name = frappe.db.get_value("Customer", customer, "customer_name")
        new_invoice.mobile_number = frappe.db.get_value("Customer", customer, "mobile_no")

    items_to_remove = []
    for item in source.items:
        move_qty = move_map.get(item.name, 0)
        if move_qty <= 0:
            continue
        if move_qty >= item.qty:
            new_invoice.append("items", _copy_invoice_item_fields(item, item.qty))
            items_to_remove.append(item)
        else:
            new_invoice.append("items", _copy_invoice_item_fields(item, move_qty))
            item.qty -= move_qty

    for item in items_to_remove:
        source.remove(item)

    # The tax is worked out again for the new bill (T4: tax category of the order type, the tax of
    # each rate rounded once per bill): the rows of the taxes table are not copied, so the bill
    # needs its tax template (set_missing_values replaces it with the POS Profile's, usually
    # none). A bill without tax rows (no-tax aggregator orders) stays without.
    tax_template = None
    if source.taxes:
        tax_template = source.taxes_and_charges or frappe.db.get_value(
            "URY Restaurant", source.restaurant, "default_tax_template"
        )

    payment_mode = source.payments[0].mode_of_payment if source.payments else None

    frappe.flags.ury_bill_split = True
    try:
        source.set_missing_values()
        source.run_method("set_missing_values")
        source.calculate_taxes_and_totals()

        new_invoice.set_missing_values()
        new_invoice.run_method("set_missing_values")
        if tax_template:
            new_invoice.taxes_and_charges = tax_template
            new_invoice.set("taxes", [])
            new_invoice.set_taxes()
        new_invoice.calculate_taxes_and_totals()

        if payment_mode and new_invoice.invoice_created == 0:
            new_invoice.append(
                "payments",
                dict(mode_of_payment=payment_mode, amount=new_invoice.rounded_total),
            )
            new_invoice.invoice_created = 1

        new_invoice.insert()
        new_invoice.reload()
        frappe.db.set_value(
            "POS Invoice",
            new_invoice.name,
            {
                "custom_split_from": source.name,
                "custom_split_group": split_group,
            },
            update_modified=False,
        )
        source.save()
    finally:
        frappe.flags.ury_bill_split = False

    return {
        "source_invoice": source.name,
        "new_invoice": new_invoice.name,
    }



def _resolve_or_create_pos_invoice(table, invoiceNo, order_type, is_payment, check_permission=True, override_branch=None):
    """Find an existing draft POS Invoice or build a new (unsaved) one.

    Contains the same lookup/creation logic that used to live inline in
    `get_order_invoice`. When `check_permission` is True (the default, used
    by the staff-facing `get_order_invoice`), the same read-permission and
    branch-match checks `get_order_invoice` used to perform run at the exact
    same point they used to — immediately after an existing invoice is
    loaded, BEFORE any of the unconditional branch/restaurant/price-list
    resolution below — so an unauthorized caller still gets rejected before
    any of that extra work happens, not after.

    Pass `check_permission=False` for a customer-safe caller that has
    already authorized the request through its own mechanism (e.g. a
    verified ordering-session token) rather than a Frappe user session —
    `frappe.has_permission`/`getBranch()` assume a real staff session and
    are not meaningful for an elevated/technical caller.

    `override_branch` lets such a caller supply the branch directly for the
    no-`table` (pickup) path instead of relying on `getBranch()`, which
    resolves branch from `frappe.session.user`'s `URY User` assignment —
    meaningless for an elevated technical user with no such assignment.
    Ignored for the `table` path, which always derives branch from the table.

    Returns (invoice, invoice_name) where invoice_name is None when a new,
    unsaved invoice was created.
    """

    def _enforce_read_permission(invoice):
        if not check_permission:
            return
        if not frappe.has_permission("POS Invoice", "read", doc=invoice):
            frappe.throw(frappe._("Not permitted to view this order"), frappe.PermissionError)
        user_branch = getBranch()
        if invoice.branch and user_branch and invoice.branch != user_branch:
            frappe.throw(frappe._("Not permitted to view orders outside your active branch"), frappe.PermissionError)

    if table:
        filters = {"docstatus": 0}
        if invoiceNo:
            filters["name"] = invoiceNo
        elif is_payment != "Payments":
            filters["invoice_printed"] = 0

        or_filters = {
            "restaurant_table": table,
            "custom_merged_tables": ["like", f"%{table}%"]
        }

        invoices = frappe.get_all("POS Invoice", filters=filters, or_filters=or_filters, limit=1)
        invoice_name = invoices[0].name if invoices else None
        branch, menu_name, restaurant = get_restaurant_and_menu_name(table)

        if invoice_name:
            invoice = frappe.get_doc("POS Invoice", invoice_name)
            _enforce_read_permission(invoice)

            # Captain/waiter ownership + room-access validation (Phase 3): a
            # Captain without elevated/billing access may only view this
            # table's order if they're its assigned waiter and it's within
            # their assigned room. Skipped for a customer-safe/technical
            # caller (check_permission=False) the same way
            # _enforce_read_permission is above — getRoom()/frappe.session
            # assume a real staff session, meaningless for that caller.
            if check_permission:
                _enforce_order_access(
                    invoice, deny_message=frappe._("Not permitted to view this order")
                )

        else:
            invoice = frappe.new_doc("POS Invoice")

            invoice.naming_series = frappe.db.get_value(
                "URY Restaurant", restaurant, "invoice_series_prefix"
            )

            invoice.is_pos = 1
            invoice.update_stock = 1
            invoice.restaurant = restaurant
            invoice.branch = branch

            is_take_away = frappe.db.get_value("URY Table", table, "is_take_away")
            if is_take_away == 1:
                invoice.order_type = "Take Away"
            else:
                invoice.order_type= "Dine In"

        invoice.taxes_and_charges = frappe.db.get_value(
            "URY Restaurant", restaurant, "default_tax_template"
        )

        invoice.selling_price_list = frappe.db.get_value(
            "Price List", dict(restaurant_menu=menu_name, enabled=1)
        )

        if invoice_name and invoice.restaurant_table:
            _reconcile_invoice_merged_tables(invoice, persist=True)

    else:

        if is_payment == "Payments":
            invoice_name = frappe.get_value(
                "POS Invoice", dict(restaurant_table=table, docstatus=0, name=invoiceNo)
            )

        else:
            invoice_name = frappe.get_value(
                "POS Invoice", dict(docstatus=0, name=invoiceNo)
            )

        if invoice_name:
            invoice = frappe.get_doc("POS Invoice", invoice_name)
            _enforce_read_permission(invoice)

            # Same ownership + room-access validation as the table-lookup
            # branch above, skipped for a customer-safe/technical caller.
            if check_permission:
                _enforce_order_access(
                    invoice, deny_message=frappe._("Not permitted to view this order")
                )

        else:
            invoice = frappe.new_doc("POS Invoice")
            invoice.is_pos = 1
            invoice.update_stock = 1

        branch = override_branch or getBranch()
        restaurant = frappe.db.get_value("URY Restaurant", {"branch": branch}, "name")

        menu=get_menu_name(order_type)

        if (order_type == "Aggregators" and frappe.db.get_value("Branch", branch, "custom_no_taxes") == 0) or order_type != "Aggregators":
            invoice.taxes_and_charges = frappe.db.get_value("URY Restaurant", restaurant, "default_tax_template")

        invoice.selling_price_list = frappe.db.get_value(
            "Price List", dict(restaurant_menu=menu, enabled=1)
        )

        if invoice_name and invoice.restaurant_table:
            _reconcile_invoice_merged_tables(invoice, persist=True)

    return invoice, invoice_name


@frappe.whitelist()
def get_order_invoice(table=None, invoiceNo=None, order_type=None, is_payment=None):
    """returns the active invoice linked to the given table"""

    # check_permission defaults to True: read-permission and branch-match
    # checks run inside the helper, immediately after an existing invoice is
    # loaded — the same point they ran at before this function was split.
    invoice, invoice_name = _resolve_or_create_pos_invoice(table, invoiceNo, order_type, is_payment)
    return invoice


def price_items_for_invoice(items, price_list, pos_profile, branch, menu):
    """Resolve course and price for each item and build the invoice item dicts.

    Returns a list of dicts in the same shape previously passed directly to
    `invoice.append("items", ...)` inside `sync_order`. Does not append to
    the invoice itself.
    """
    priced_items = []

    for d in items:

        course = frappe.db.get_value("URY Menu Item", {"item": d.get("item"), "parent": menu}, "course")

        item_prices = frappe.db.get_list(
            "Item Price",
            filters={"item_code": d.get("item"), "price_list": price_list},
            fields=["price_list_rate"],
        )

        if not item_prices:
            frappe.throw(_("No item price found for Item: {0} in Price List: {1}. Please check the price list settings.").format(d.get("item"), price_list))

        else:
            priced_items.append(
                dict(
                    item_code=d.get("item"),
                    item_name=d.get("item_name"),
                    qty=d.get("qty"),
                    **({"custom_course": course} if course else {}),
                    comment=d.get("comment"),
                    rate = item_prices[0].price_list_rate,
                    price_list_rate = item_prices[0].price_list_rate,
                    base_price_list_rate = item_prices[0].price_list_rate,
                    cost_center = frappe.db.get_value(
                        "POS Profile", pos_profile, "cost_center"
                        ),
                )
            )

    return priced_items


def _has_role(user_roles, role_permitted_rows):
    """True if any role in `user_roles` appears in a POS Profile Table MultiSelect
    of "Role Permitted" rows (e.g. transfer_role_permissions, role_allowed_for_billing,
    role_restricted_for_table_order)."""
    return any(row.role in user_roles for row in (role_permitted_rows or []))


# Orders the guests placed themselves (self ordering). They have no waiter of their own: whoever of the
# branch's staff takes orders may serve them, add to them and change them like any order. Taking dishes
# back stays with can_reduce_sent_items (the cashier and the manager).
CUSTOMER_ORDER_SOURCES = ("QR Table", "QR Pickup", "Kiosk", "Table Tablet")


def _is_my_order(invoice):
    """The order is the user's own: the user is its waiter, or the guests placed it (self ordering)."""
    return (
        frappe.session.user == invoice.waiter
        or getattr(invoice, "custom_order_source", None) in CUSTOMER_ORDER_SOURCES
    )


def _order_ownership_flags(invoice, pos_profile_name=None):
    """Compute the same is_mine / has_elevated_access / is_billing_user /
    can_view / can_modify booleans that `get_table_order_context()` derives
    (Phase 2), for reuse by other endpoints (`get_order_invoice`, `sync_order`,
    `reprint_kot`) without touching that already-reviewed function's body.

    An "order" only has an owner to protect once it actually exists
    (`invoice.name` truthy) — mirrors the `if order: ... else: can_view = True`
    branch in `get_table_order_context()`.
    """
    order_exists = bool(invoice.name)
    is_mine = order_exists and _is_my_order(invoice)

    pos_profile_name = pos_profile_name or invoice.get("pos_profile")

    has_elevated_access = False
    is_billing_user = False
    if pos_profile_name:
        pos_profile = frappe.get_doc("POS Profile", pos_profile_name)
        user_roles = frappe.get_roles()
        has_elevated_access = _has_role(user_roles, pos_profile.transfer_role_permissions)
        is_billing_user = _has_role(user_roles, pos_profile.role_allowed_for_billing)

    # Administrator/System Manager is exempt from the ownership formula
    # itself, matching this file's own established convention for every
    # getBranch()/getRoom() call elsewhere (e.g. _enforce_order_access below).
    # Without this, an admin account not personally listed in the POS
    # Profile's transfer/billing role tables and not the order's waiter would
    # be hard-denied by checks that previously didn't exist at all.
    is_super_user = frappe.session.user == "Administrator" or "System Manager" in frappe.get_roles()

    # An order has no owner to protect: whoever of the branch may open it (the branch is checked where the order
    # is loaded; the room, when the user was given one, in _enforce_order_access).
    can_view = True

    invoice_billed = order_exists and bool(invoice.get("invoice_printed"))
    can_modify = is_super_user or (can_view and (not invoice_billed or is_billing_user))

    return {
        "is_mine": is_mine,
        "has_elevated_access": has_elevated_access,
        "is_billing_user": is_billing_user,
        "can_view": can_view,
        "can_modify": can_modify,
    }


def _enforce_order_access(invoice, pos_profile_name=None, require_modify=False, deny_message=None):
    """Fail-closed ownership + room-scoping gate for reading/modifying an
    existing order. Reuses `_order_ownership_flags()` (Phase 2's ownership
    formula) for the Captain/waiter check, then additionally requires the
    acting user's assigned room (via `getRoom()`, the same `URY User`
    source used elsewhere) to include the order's table room — unless the
    user already has elevated or billing access.
    """
    flags = _order_ownership_flags(invoice, pos_profile_name)
    allowed = flags["can_modify"] if require_modify else flags["can_view"]

    if not allowed:
        frappe.throw(
            deny_message or _("Not permitted to access this order"),
            frappe.PermissionError,
        )

    if flags["has_elevated_access"] or flags["is_billing_user"]:
        return flags

    table = invoice.get("restaurant_table")
    if not table:
        return flags

    table_room = frappe.db.get_value("URY Table", table, "restaurant_room")
    if not table_room:
        return flags

    try:
        assigned_rooms = {row.get("name") for row in getRoom()}
    except frappe.ValidationError:
        if frappe.session.user == "Administrator" or "System Manager" in frappe.get_roles():
            return flags
        raise

    # getRoom() returns room=None for a branch-level (not room-specific)
    # `URY User` assignment — that's "access to every room in the branch",
    # not "assigned to a room named None". Found via live E2E test: a real
    # branch-assigned Captain was wrongly denied here before this check.
    if None not in assigned_rooms and table_room not in assigned_rooms:
        frappe.throw(
            _("Not permitted to access orders outside your assigned room"),
            frappe.PermissionError,
        )

    return flags


def _has_eligible_captain_transfer_target(branch, room, exclude_user):
    """Whether at least one other user is assigned to `room` under `branch`,
    via the same `URY User` child-table (Branch.user) that captain_transfer()
    itself queries for room-scoped eligibility."""
    if not branch or not room:
        return False

    rows = frappe.db.sql(
        """
        SELECT user
        FROM `tabURY User`
        WHERE parent = %s AND room = %s AND user != %s
        """,
        (branch, room, exclude_user),
    )
    return bool(rows)


@frappe.whitelist()
def get_table_order_context(table):
    """Return table + active order + assignment + a computed permission map for `table`.

    This is the server-authoritative replacement for the ownership check V1
    performed client-side only (`urypos/src/stores/Table.js:379-397`): a
    Captain without elevated (`transfer_role_permissions`) or billing
    (`role_allowed_for_billing`) access may only view/modify a table's order
    if they are its assigned `waiter`. Combines Frappe DocType permission,
    branch/room scoping, and POS Profile capability fields into one payload
    so the frontend doesn't have to re-derive this per component.
    """
    if not table:
        frappe.throw(_("Please select a table"))

    table_doc = frappe.get_doc("URY Table", table)

    if not frappe.has_permission("URY Table", "read", doc=table_doc):
        frappe.throw(_("Not permitted to view this table"), frappe.PermissionError)

    denied_permissions = {
        "view": False,
        "modify": False,
        "reduce_items": False,
        "remove_items": False,
        "transfer_table": False,
        "transfer_captain": False,
        "print_bill": False,
        "reprint_kot": False,
        "settle": False,
        "cancel": False,
    }

    try:
        user_branch = getBranch()
    except frappe.ValidationError:
        if frappe.session.user == "Administrator" or "System Manager" in frappe.get_roles():
            user_branch = None
        else:
            raise

    # Branch scoping: deny outright (mirrors get_order_invoice's branch check)
    # rather than leaking table/order details for a table outside the user's
    # active branch.
    if user_branch and table_doc.branch != user_branch:
        return {
            "table": table_doc.as_dict(),
            "order": None,
            "assignment": None,
            "permissions": denied_permissions,
        }

    # Resolve the active order the same way get_order_invoice does: a draft,
    # not-yet-printed POS Invoice on this table or a table merged into it.
    invoices = frappe.get_all(
        "POS Invoice",
        filters={"docstatus": 0, "invoice_printed": 0},
        or_filters={
            "restaurant_table": table,
            "custom_merged_tables": ["like", f"%{table}%"],
        },
        limit=1,
    )
    invoice_name = invoices[0].name if invoices else None

    order = None
    invoice = None
    is_mine = False

    if invoice_name:
        invoice = frappe.get_doc("POS Invoice", invoice_name)

        if not frappe.has_permission("POS Invoice", "read", doc=invoice):
            frappe.throw(_("Not permitted to view this order"), frappe.PermissionError)

        if invoice.branch and user_branch and invoice.branch != user_branch:
            frappe.throw(
                _("Not permitted to view orders outside your active branch"),
                frappe.PermissionError,
            )

        order = invoice.as_dict()
        is_mine = _is_my_order(invoice)

    assignment = (
        {"waiter": invoice.waiter, "is_mine": is_mine} if invoice else None
    )

    pos_profile_name = invoice.pos_profile if invoice else None
    if not pos_profile_name:
        pos_profile_name = frappe.db.exists("POS Profile", {"branch": table_doc.branch})

    if not pos_profile_name:
        # No POS Profile resolvable for this table's branch: fail closed.
        return {
            "table": table_doc.as_dict(),
            "order": order,
            "assignment": assignment,
            "permissions": denied_permissions,
        }

    pos_profile = frappe.get_doc("POS Profile", pos_profile_name)
    user_roles = frappe.get_roles()

    has_elevated_access = _has_role(user_roles, pos_profile.transfer_role_permissions)
    is_billing_user = _has_role(user_roles, pos_profile.role_allowed_for_billing)

    # Ported V1 ownership check (Table.js:379-397): only applies once a table
    # is occupied. A free table has no owner to protect.
    # No owner to protect any more (2026-11): every captain of the branch may open the order. The branch was
    # checked above, the room (when the user was given one) is checked next.
    can_view = True

    # Room scoping: _enforce_order_access() (used by get_order_invoice/
    # sync_order) additionally requires the acting user's assigned room to
    # cover this table's room, unless elevated/billing — mirror that here so
    # this reported permission map can't say "view: true" for a table the
    # mutation APIs would then hard-deny on the next call.
    if can_view and order and not (has_elevated_access or is_billing_user):
        table_room = table_doc.restaurant_room
        if table_room:
            try:
                assigned_rooms = {row.get("name") for row in getRoom()}
            except frappe.ValidationError:
                assigned_rooms = set() if not (
                    frappe.session.user == "Administrator" or "System Manager" in user_roles
                ) else None
            # getRoom() returns room=None for a branch-level assignment —
            # that means access to every room in the branch, not "assigned
            # to a room named None" (found via live E2E test).
            if assigned_rooms is not None and None not in assigned_rooms and table_room not in assigned_rooms:
                can_view = False

    invoice_billed = bool(order) and order.get("invoice_printed") == 1
    can_modify = can_view and (not order or not invoice_billed or is_billing_user)

    # taking a sent dish back: the store allows it (POS Profile) and the user may cancel POS Invoices
    can_reduce_items = can_modify and can_reduce_sent_items(pos_profile.name)
    can_remove_items = can_reduce_items

    can_transfer_table = can_modify and has_elevated_access

    # captain_transfer() itself, when custom_enable_multiple_cashier is set,
    # only allows transferring to a captain assigned to the table's own room
    # (queried via the Branch.user "URY User" child table). Mirror that here
    # so the capability reflects whether a transfer is actually possible, not
    # just whether the role is elevated.
    can_transfer_captain = bool(order) and has_elevated_access
    if can_transfer_captain and pos_profile.custom_enable_multiple_cashier:
        can_transfer_captain = _has_eligible_captain_transfer_target(
            table_doc.branch, table_doc.restaurant_room, frappe.session.user
        )

    can_reprint_kot = (
        bool(order)
        and bool(pos_profile.custom_enable_kot_reprint)
        and can_view
    )

    # Gated by can_view (not just the bare DocType-level print permission)
    # so a Captain without ownership/elevated/billing access can't bypass the
    # ownership check above by printing another Captain's bill.
    can_print_bill = (
        bool(order)
        and can_view
        and frappe.has_permission("POS Invoice", "print", doc=invoice)
    )

    # Captain has no submit/cancel at the DocType level (see
    # ury/patches/v2_0/default_permissions.py), so these derive from real
    # permission checks rather than a hardcoded role check, and stay correct
    # if DocType permissions change later.
    can_settle = (
        bool(order)
        and is_billing_user
        and frappe.has_permission("POS Invoice", "submit", doc=invoice)
    )
    can_cancel = (
        bool(order)
        and is_billing_user
        and frappe.has_permission("POS Invoice", "cancel", doc=invoice)
    )

    permissions = {
        "view": can_view,
        "modify": can_modify,
        "reduce_items": can_reduce_items,
        "remove_items": can_remove_items,
        "transfer_table": can_transfer_table,
        "transfer_captain": can_transfer_captain,
        "print_bill": can_print_bill,
        "reprint_kot": can_reprint_kot,
        "settle": can_settle,
        "cancel": can_cancel,
    }

    return {
        "table": table_doc.as_dict(),
        "order": order,
        "assignment": assignment,
        "permissions": permissions,
    }


@frappe.whitelist()
def get_captain_context():
    """Return the current session's operational POS context: identity,
    roles, branch, assigned room(s), relevant POS Profile capability fields,
    and current POS opening state.

    Room assignment is sourced from `getRoom()` (`ury.ury_pos.api`), the same
    `URY User` child-table (Branch.user) source used elsewhere for
    branch/room resolution. POS opening state reuses `posOpening()` rather
    than re-deriving it. Field names mirror what the future
    `derivePOSCapabilities()` in `@ury/core` reads from POS Profile.
    """
    user = frappe.session.user
    user_roles = frappe.get_roles()

    try:
        branch = getBranch()
    except frappe.ValidationError:
        if user == "Administrator" or "System Manager" in user_roles:
            branch = None
        else:
            raise

    rooms = []
    if branch:
        try:
            rooms = getRoom()
        except frappe.ValidationError:
            rooms = []

    pos_profile_name = frappe.db.exists("POS Profile", {"branch": branch}) if branch else None

    pos_profile_context = None
    role_restricted_for_table_order = False

    if pos_profile_name:
        pos_profile = frappe.get_doc("POS Profile", pos_profile_name)

        role_restricted_for_table_order = _has_role(
            user_roles, pos_profile.role_restricted_for_table_order
        )

        pos_profile_context = {
            "name": pos_profile.name,
            "transfer_role_permissions": _has_role(
                user_roles, pos_profile.transfer_role_permissions
            ),
            "role_allowed_for_billing": _has_role(
                user_roles, pos_profile.role_allowed_for_billing
            ),
            "role_restricted_for_table_order": role_restricted_for_table_order,
            "remove_items": bool(pos_profile.remove_items),
            "show_image": bool(pos_profile.show_image),
            "custom_enable_kot_reprint": bool(pos_profile.custom_enable_kot_reprint),
            "custom_enable_multiple_cashier": bool(pos_profile.custom_enable_multiple_cashier),
        }

    opening_state = None
    if branch:
        try:
            # posOpening() returns 1 when no open POS Opening Entry exists for
            # the branch (and msgprints a notice in that case), 0 when open.
            opening_state = {"pos_open": posOpening() == 0}
        except Exception:
            opening_state = None

    return {
        "user": user,
        "roles": user_roles,
        "branch": branch,
        "rooms": rooms,
        "pos_profile": pos_profile_context,
        "role_restricted_for_table_order": role_restricted_for_table_order,
        "opening_state": opening_state,
    }


def _order_uses_table(invoice):
    """True when the table of this order is in use because of it: a dine in order, or any order on a
    take away table (`is_take_away`)."""
    if not invoice.restaurant_table:
        return False
    return invoice.order_type == "Dine In" or bool(
        frappe.db.get_value("URY Table", invoice.restaurant_table, "is_take_away")
    )


def check_sent_notes_unchanged(sent_notes, requested_items):
    """Refuse a change of the note of a dish that is already with the kitchen.

    The kitchen is told about quantities only, so a changed note would show on the screen and never reach
    the kitchen. A dish added now may carry its own note; to change a sent one it is taken back and added
    again (two requests, the first needs the permission to take dishes back). Within one dish: the lines
    that stay (same note) are matched first; if some sent quantity went away and some quantity with another
    note came in at the same time, a note was changed.

    `sent_notes` is [(item_code, qty, note)] of the order as saved, `requested_items` the lines of the request.
    """
    if not sent_notes:
        return

    sent, asked = {}, {}
    for item_code, qty, note in sent_notes:
        sent.setdefault(item_code, {})
        sent[item_code][note] = sent[item_code].get(note, 0) + qty
    for line in requested_items:
        note = (line.get("comment") or "").strip()
        notes = asked.setdefault(line.get("item"), {})
        notes[note] = notes.get(note, 0) + flt(line.get("qty"))

    for item_code, sent_by_note in sent.items():
        asked_by_note = asked.get(item_code, {})
        kept = {note: min(qty, asked_by_note.get(note, 0)) for note, qty in sent_by_note.items()}
        dropped = sum(qty - kept[note] for note, qty in sent_by_note.items())
        brought = sum(qty - kept.get(note, 0) for note, qty in asked_by_note.items())
        if dropped > 0 and brought > 0:
            frappe.throw(
                _("This dish has already been sent to the kitchen. The note cannot be changed here."),
                title="Sent note locked",
            )


@frappe.whitelist()
def sync_order(
    items,
    cashier,
    owner,
    mode_of_payment,
    customer,
    no_of_pax,
    last_invoice,
    waiter,
    pos_profile,
    last_modified_time=None,
    table=None,
    invoice=None,
    comments=None,
    order_type=None,
    aggregator_id=None,
    room=None,
    merged_tables=None,
    new_guests=None
):
    
    user_role = frappe.get_roles()
    posprofile = frappe.get_doc("POS Profile", pos_profile)
    
    billing_user = any(
        role.role in user_role for role in posprofile.role_allowed_for_billing
    )

    # Check if the last invoice was already billed
    if (
        last_invoice
        and frappe.db.get_value("POS Invoice", last_invoice, "invoice_printed") == 1
        and (not billing_user)
    ):
        frappe.msgprint(
            title="Invoice Already Billed",
            indicator="red",
            msg=("This order has already been billed. Please reload the page."),
        )
        return {"status": "Failure"}

    updating_invoice = bool(invoice)  # the caller names the order it changes
    invoice = get_order_invoice(table, invoice,order_type)

    if invoice.name and not frappe.has_permission("POS Invoice", "write", doc=invoice):
        frappe.throw(_("Not permitted to modify this order"), frappe.PermissionError)

    # Every captain of the branch may change an open order (get_order_invoice checked the branch and the room);
    # an order whose bill was printed only by someone with billing access.
    elevated_user = _has_role(user_role, posprofile.transfer_role_permissions)
    if invoice.name:
        if bool(invoice.invoice_printed) and not billing_user:
            frappe.throw(
                _("This order has already been billed and cannot be modified."),
                frappe.PermissionError,
            )

    # role_restricted_for_table_order enforcement + requested-table
    # branch/room validation. Applies to both new and existing orders since
    # `table` reflects the table currently being requested, not just the
    # invoice's already-persisted restaurant_table.
    if table:
        table_branch, table_room = frappe.db.get_value(
            "URY Table", table, ["branch", "restaurant_room"]
        ) or (None, None)

        if not table_branch:
            frappe.throw(_("Table not found."), frappe.PermissionError)

        try:
            requesting_user_branch = getBranch()
        except frappe.ValidationError:
            if frappe.session.user == "Administrator" or "System Manager" in user_role:
                requesting_user_branch = None
            else:
                raise

        if requesting_user_branch and table_branch != requesting_user_branch:
            frappe.throw(
                _("Not permitted to take orders for a table outside your active branch."),
                frappe.PermissionError,
            )

        if table_room and not (elevated_user or billing_user):
            try:
                assigned_rooms = {row.get("name") for row in getRoom()}
            except frappe.ValidationError:
                if frappe.session.user == "Administrator" or "System Manager" in user_role:
                    assigned_rooms = None
                else:
                    raise

            # getRoom() returns room=None for a branch-level assignment —
            # that means access to every room in the branch, not "assigned
            # to a room named None" (found via live E2E test: this exact
            # throw wrongly blocked a real branch-assigned Captain).
            if assigned_rooms is not None and None not in assigned_rooms and table_room not in assigned_rooms:
                frappe.throw(
                    _("Not permitted to take orders for a table outside your assigned room."),
                    frappe.PermissionError,
                )

    if last_invoice and last_modified_time:
        lastModifiedTime = invoice.modified
        from datetime import datetime

        if isinstance(last_modified_time, str):
            try:
                last_modified_time = datetime.strptime(
                    last_modified_time, "%Y-%m-%d %H:%M:%S.%f"
                )
            except ValueError:
                last_modified_time = datetime.strptime(
                    last_modified_time, "%Y-%m-%d %H:%M:%S"
                )
        if isinstance(lastModifiedTime, str):
            try:
                lastModifiedTime = datetime.strptime(
                    lastModifiedTime, "%Y-%m-%d %H:%M:%S.%f"
                )
            except ValueError:
                lastModifiedTime = datetime.strptime(
                    lastModifiedTime, "%Y-%m-%d %H:%M:%S"
                )
        if lastModifiedTime != last_modified_time:
            frappe.msgprint(
                title="Order has been modified",
                indicator="red",
                msg=(
                    "This order has been modified. Please reload the page to retrieve the latest edits."
                ),
            )
            return {"status": "Failure"}
    elif not updating_invoice:
        # A new order for a table that already has an unprinted order. Not for a change of the order
        # the caller names: the order list sends no modified time, and a captain or a manager (not a
        # billing user of the POS Profile) changing their own order is no second order on the table.
        if invoice.name and invoice.invoice_printed == 0 and not billing_user:
            frappe.msgprint(
                title="Table occupied ",
                indicator="red",
                msg=("{0} is already occupied . Please refresh the page.").format(
                    table
                ),
            )
            return {"status": "Failure"}

    # A second bill on a table whose bill is printed and not paid: right for the next guests, a mistake when it is an
    # addition of the same guests (the printed bill stays, and the kitchen gets every line of the cart again). The
    # caller says which it is (`new_guests`); nothing is written before that.
    if not invoice.name and not cint(new_guests):
        printed = printed_bills_on_table(table)
        if printed:
            return {"status": "Failure", "reason": "printed_bill_on_table", "invoices": printed}

    if not customer:
        frappe.throw("Please enter valid customer details")
    else:
        invoice.customer = customer

    if order_type:
        invoice.order_type = order_type

    # role_restricted_for_table_order blocks the Dine-In/table-order path
    # entirely for this role, regardless of ownership/elevated access.
    if invoice.order_type == "Dine In" and _has_role(
        user_role, posprofile.role_restricted_for_table_order
    ):
        frappe.throw(
            _("You are not permitted to take Dine In table orders."),
            frappe.PermissionError,
        )

    customerdoc = frappe.get_doc("Customer", customer)
    invoice.mobile_number = customerdoc.mobile_number
    if comments:
        invoice.custom_comments = comments
    invoice.no_of_pax = no_of_pax
    invoice.pos_profile = pos_profile
    
    # Secure server-side attribution of cashier and waiter
    multiple_cashier = posprofile.custom_enable_multiple_cashier
    if multiple_cashier:
        pos_opening_list = frappe.db.sql("""
            SELECT DISTINCT `tabPOS Opening Entry`.name 
            FROM `tabPOS Opening Entry`
            INNER JOIN `tabMultiple Rooms` 
            ON `tabMultiple Rooms`.parent = `tabPOS Opening Entry`.name
            WHERE `tabPOS Opening Entry`.branch = %s
            AND `tabPOS Opening Entry`.status = 'Open'
            AND `tabPOS Opening Entry`.docstatus = 1
            AND `tabMultiple Rooms`.room = %s
        """, (invoice.branch, room), as_dict=True)

        pos_opened_cashier = frappe.db.get_value("POS Opening Entry", pos_opening_list[0].name, "user") if pos_opening_list else None

        main_cashier = None
        for user_details in posprofile.applicable_for_users:
            if user_details.custom_main_cashier:
                main_cashier = user_details.user
        
        if frappe.session.user == main_cashier:
            invoice.cashier = main_cashier
        else:
            invoice.cashier = pos_opened_cashier
    else:
        invoice.cashier = posprofile.applicable_for_users[0].user if posprofile.applicable_for_users else frappe.session.user

    if not invoice.waiter:
        invoice.waiter = frappe.session.user

    invoice.custom_aggregator_id = aggregator_id
    invoice.custom_restaurant_room =room
    if not invoice.restaurant_table:
        invoice.restaurant_table = table

    if invoice.restaurant_table:
        _reconcile_invoice_merged_tables(invoice)
    
    if order_type == "Aggregators":
        price_list = frappe.db.get_value("Aggregator Settings",{"customer": customer, "parent": invoice.branch, "parenttype": "Branch"},"price_list",)
        
        if not price_list:
            frappe.throw(f"Price list for customer {customer} in branch {invoice.branch} not found in Aggregator Settings.")
    else:
        price_list = invoice.selling_price_list

    # dummy payment
    if invoice.invoice_created == 0:
        invoice.append(
            "payments",
            dict(mode_of_payment=mode_of_payment, amount=invoice.grand_total),
        )
        invoice.invoice_created = 1

    past_item = []
    sent_notes = []  # (item_code, qty, note) of the lines the kitchen already has
    for item in invoice.items:
        previous_item = {
            "item_code": item.item_code,
            "item_name": item.item_name,
            "qty": item.qty,
            # the note of the saved row: the difference for the kitchen is worked out for each dish and note
            "comments": (item.comment or "").strip(),
        }
        past_item.append(previous_item)
        sent_notes.append((item.item_code, flt(item.qty), (item.comment or "").strip()))
        

    # Conditional checking for 'items' type:
    # - 'ury': JSON passed, hence using isinstance
    # - 'ury_pos': Already formatted list, hence using else
    if isinstance(items, str):
        items = json.loads(items)

    # Reduction/removal permission: gate any decrease in a previously-sent
    # item's quantity (including full removal) by can_reduce_sent_items (the
    # POS Profile `remove_items` switch and the user's cancel permission),
    # matching Phase 2's can_reduce_items/can_remove_items derivation.
    if past_item and not can_reduce_sent_items(posprofile.name):
        requested_qty_by_item = {}
        for d in items:
            requested_qty_by_item[d.get("item")] = requested_qty_by_item.get(
                d.get("item"), 0
            ) + flt(d.get("qty"))

        # Aggregate previous qty per item too: a restaurant order can carry
        # the same item_code across multiple lines (different comments/
        # courses), so comparing the requested aggregate against each
        # previous LINE individually would let a real reduction slip through
        # as long as no single previous line's qty dropped on its own.
        previous_qty_by_item = {}
        for prev in past_item:
            previous_qty_by_item[prev["item_code"]] = previous_qty_by_item.get(
                prev["item_code"], 0
            ) + flt(prev["qty"])

        # a wrong service charge is corrected by whoever may settle the bill (it is not a dish)
        previous_qty_by_item.pop(correctable_service_item(invoice.restaurant), None)

        for item_code, prev_qty in previous_qty_by_item.items():
            if requested_qty_by_item.get(item_code, 0) < prev_qty:
                frappe.throw(
                    _("You are not permitted to reduce or remove items from this order."),
                    frappe.PermissionError,
                    title="Reduce not permitted",  # the POS recognises the refusal by this title
                )

    check_sent_notes_unchanged(sent_notes, items)

    # An order is not changed to no dish at all: the register shows nothing to save and the kitchen would be told nothing.
    # Taking the whole order back is the cancel of the order (one cancel ticket for everything). After the permission
    # check above: someone who may not take dishes back is told that first.
    if past_item and not items:
        frappe.throw(
            _("The last line of an order cannot be deleted. To cancel the whole order, cancel the order on the invoice screen."),
            title=_("Cannot delete the last line"),
        )

    invoice.items = []

    menu = frappe.db.get_value("URY Menu", {"branch": invoice.branch}, "name")

    priced_items = price_items_for_invoice(items, price_list, pos_profile, invoice.branch, menu)
    for item_dict in priced_items:
        invoice.append("items", item_dict)

    try:
        invoice.save()
    except Exception as e:
        frappe.throw(f"Error while updating order: {e}")   


    try:
        kot_execute(invoice.name, customer, table, items, past_item, comments)

    except Exception as e:
        # If an exception occurs (e.g., "kot" app not found), it will be caught here without affect the code execution.
        error_msg = f"KOT Creation Failes {str(e)}"            
        frappe.log_error(error_msg, "KOT Error")
        # the registers of the branch are told (the same way as for the guests' orders); this cannot change the order
        from ury.ury.api.kitchen_check import announce_ticket_problem

        announce_ticket_problem(invoice.branch, invoice.name, table)

    # table status: a table is in use for a dine in order, or when it is a take away table; a take away
    # (delivery, phone) order that was sent with a table of the dining room leaves that table free
    if invoice.invoice_printed == 0 and _order_uses_table(invoice):
        seated_at = table_seated_at(invoice)
        frappe.db.set_value(
            "URY Table", invoice.restaurant_table, {"occupied": 1, "latest_invoice_time": seated_at}
        )
        if invoice.custom_merged_tables:
            for merged_table in invoice.custom_merged_tables.split(","):
                frappe.db.set_value(
                    "URY Table", merged_table.strip(), {"occupied": 1, "latest_invoice_time": seated_at}
                )

    return invoice.as_dict()


@frappe.whitelist()
def item_query_restaurant(
    doctype="Item",
    txt="",
    searchfield="name",
    start=0,
    page_len=20,
    filters=None,
    as_dict=False,
):
    """Return items that are selected in active menu of the restaurant"""
    restaurant, menu = get_restaurant_and_menu_name(filters["table"])
    items = frappe.db.get_all("URY Menu Item", ["item"], dict(parent=menu, disabled=0))
    del filters["table"]
    filters["name"] = ("in", [d.item for d in items])

    return item_query("Item", txt, searchfield, start, page_len, filters, as_dict)


@frappe.whitelist()
def get_restaurant_and_menu_name(table):
    if not table:
        frappe.throw(_("Please select a table"))

    restaurant, branch, room = frappe.get_value(
        "URY Table",
        table,
        ["restaurant", "branch", "restaurant_room"],
    )
    room_wise_menu = frappe.db.get_value(
        "URY Restaurant",
        restaurant,
        "room_wise_menu",
    )

    if not room_wise_menu:
        menu = frappe.db.get_value("URY Restaurant", restaurant, "active_menu")
    else:
        menu = frappe.db.get_value(
            "Menu for Room",
            {"parent": restaurant, "room": room},
            "menu",
        )

    if not menu:
        frappe.throw(
            _("Please set an active menu for Restaurant {0}").format(restaurant)
        )

    return branch, menu, restaurant

@frappe.whitelist()
def get_menu_name(order_type):
    branch = getBranch()
    restaurant = frappe.get_value(
        "URY Restaurant",
        {"branch": branch},
        "name",
    )
    order_type_wise_menu = frappe.db.get_value(
            "URY Restaurant", restaurant, "order_type_wise_menu"
        )
    
    if order_type_wise_menu:
        menu = frappe.db.get_value(
            "Order Type Menu",
            {"parent": restaurant, "order_type": order_type},
            "menu"
        )
        if not menu:
            menu = frappe.db.get_value("URY Restaurant", restaurant, "active_menu")
    else:
        menu = frappe.db.get_value("URY Restaurant", restaurant, "active_menu")   
    return menu  
    

@frappe.whitelist()
def pos_opening_check():
    
    user = frappe.session.user
    # Handle the administrator case differently
    if user == "Administrator":
        return {
            "opening_exists": False,  # Assuming no POS opening entry is needed for Administrator
            "cashier": None,
            "pos_profile": None,
        }
    
    details = getBranchRoom()
    room = details[0].get('name')    # 'Beach'
    branch = details[0].get('branch') # 'Beach'
    
    pos_opening_list = frappe.db.sql("""
        SELECT DISTINCT `tabPOS Opening Entry`.name 
        FROM `tabPOS Opening Entry`
        INNER JOIN `tabMultiple Rooms` 
        ON `tabMultiple Rooms`.parent = `tabPOS Opening Entry`.name
        WHERE `tabPOS Opening Entry`.branch = %s
        AND `tabPOS Opening Entry`.status = 'Open'
        AND `tabPOS Opening Entry`.docstatus = 1
        AND `tabMultiple Rooms`.room = %s
    """, (branch, room), as_dict=True)
    
    
    result = {
        "opening_exists": len(pos_opening_list) > 0,
        "cashier": None,
        "pos_profile": None,
    }

    if result["opening_exists"]:
        # If POS opening entry exists, fetch the cashier from the first entry
        opening_entry = frappe.get_doc("POS Opening Entry", pos_opening_list[0].name)
        result["cashier"] = (
            opening_entry.user
        )  # Fetch values from POS Profile linked to POS Opening Entry
        result["pos_profile"] = opening_entry.pos_profile
        
    return result


@frappe.whitelist()
def table_transfer(table, newTable, invoice):
    current_table = frappe.get_doc("URY Table", table)
    pos_invoice = frappe.get_doc("POS Invoice", invoice)
    new_table = frappe.get_doc("URY Table", newTable)

    if not frappe.has_permission("POS Invoice", "write", doc=pos_invoice):
        frappe.throw(_("Not permitted to transfer this order"), frappe.PermissionError)

    # Explicit server-side transfer-permission check (POS Profile
    # transfer_role_permissions) — the frontend's canCaptainTransfer() is UX
    # only and must not be relied on for authorization.
    if not pos_invoice.pos_profile:
        frappe.throw(
            _("Cannot verify transfer permission: order has no POS Profile."),
            frappe.PermissionError,
        )

    pos_profile_doc = frappe.get_doc("POS Profile", pos_invoice.pos_profile)
    if not _has_role(frappe.get_roles(), pos_profile_doc.transfer_role_permissions):
        frappe.throw(
            _("You are not permitted to transfer tables."),
            frappe.PermissionError,
        )

    merge_members, _table_map = _get_merge_cluster(table)
    if len(merge_members) > 1:
        frappe.throw(_("Table transfer is not allowed for merged tables. Unmerge first."))

    if current_table.branch != new_table.branch:
        frappe.throw(_("Table transfer between different branches is restricted."))

    if new_table.occupied == 1:
        frappe.throw(f"Table {new_table.name} is already occupied")

    frappe.db.set_value(
        "URY Table",
        new_table.name,
        {"occupied": 1, "latest_invoice_time": table_seated_at(pos_invoice)},
    )
    # another part of the split bill that is not printed yet stays at the old table: it is still taken
    if not unprinted_split_parts_on_table(pos_invoice.name):
        frappe.db.set_value(
            "URY Table",
            current_table.name,
            {"occupied": 0, "latest_invoice_time": None, **self_order_close_fields()},
        )

    pos_invoice.restaurant_table = new_table.name
    pos_invoice.custom_restaurant_room = new_table.restaurant_room
    pos_invoice.save()

    try:
        change_table_in_kot(
            pos_invoice.name, new_table.name, pos_invoice.branch
        )
    except Exception:
        pass


@frappe.whitelist()
def captain_transfer(currentCaptain, newCaptain, invoice):
    pos_invoice_doc = frappe.get_doc("POS Invoice", invoice)

    # Invoice-write authorization: server-side, not just the frontend gate.
    if not frappe.has_permission("POS Invoice", "write", doc=pos_invoice_doc):
        frappe.throw(_("Not permitted to transfer this order"), frappe.PermissionError)

    pos_profile = pos_invoice_doc.pos_profile
    if not pos_profile:
        frappe.throw(
            _("Cannot verify transfer permission: order has no POS Profile."),
            frappe.PermissionError,
        )

    pos_profile_doc = frappe.get_doc("POS Profile", pos_profile)

    # Transfer-role authorization (POS Profile transfer_role_permissions),
    # same field/helper as table_transfer().
    if not _has_role(frappe.get_roles(), pos_profile_doc.transfer_role_permissions):
        frappe.throw(
            _("You are not permitted to transfer captains."),
            frappe.PermissionError,
        )

    multiple_cashier = pos_profile_doc.custom_enable_multiple_cashier
    branch = pos_invoice_doc.branch

    # Branch validation: the target user must actually belong to this
    # invoice's branch (via the same URY User child-table source used
    # elsewhere for branch/room resolution).
    new_captain_branch_rows = frappe.db.sql(
        """
            SELECT room
            FROM `tabURY User`
            WHERE parent=%s AND user=%s
        """,
        (branch, newCaptain),
        as_dict=True,
    )
    if not new_captain_branch_rows:
        frappe.throw(
            _("The selected user is not assigned to this branch."),
            frappe.PermissionError,
        )

    # Target-user eligibility: there's no dedicated "order-taking role"
    # config field, so — per PHASE0_PERMISSION_MATRIX.md's capability
    # derivation table (`canTakeTableOrders` = NOT role_restricted_for_
    # table_order) — reuse the same POS Profile field that already governs
    # whether a role may take table orders at all, rather than hard-coding a
    # role name.
    new_captain_roles = frappe.get_roles(newCaptain)
    if _has_role(new_captain_roles, pos_profile_doc.role_restricted_for_table_order):
        frappe.throw(
            _("The selected user is not permitted to take table orders."),
            frappe.PermissionError,
        )

    if multiple_cashier:
        table = pos_invoice_doc.restaurant_table
        current_room = frappe.get_value("URY Table", table, "restaurant_room")
        room_match = any(row["room"] == current_room for row in new_captain_branch_rows)
        if not room_match:
            frappe.throw(_("Captain transfer is not allowed between different rooms"))

    current_captain_doc = frappe.get_doc("User", currentCaptain)
    pos_invoice = pos_invoice_doc
    new_captain_doc = frappe.get_doc("User", newCaptain)

    # Update the waiter field of the POS Invoice
    pos_invoice.waiter = new_captain_doc.name
    pos_invoice.save()


@frappe.whitelist()
def customer_favourite_item(customer_name):
    if not frappe.has_permission("Customer", "read", customer_name):
        frappe.throw(_("Not permitted to access this Customer"), frappe.PermissionError)

    filters = {"customer": customer_name}
    try:
        branch = getBranch()
        if branch:
            filters["branch"] = branch
    except frappe.exceptions.ValidationError:
        pass

    pos = frappe.db.get_list(
        "POS Invoice", filters=filters, fields=["name"]
    )

    item_qty = {}

    for invoice in pos:
        pos_invoice = frappe.get_doc("POS Invoice", invoice)
        for item in pos_invoice.items:
            item_name = item.item_name
            item_qty[item_name] = item_qty.get(item_name, 0) + item.qty

    result = [
        {"item_name": item_name, "qty": qty}
        for item_name, qty in item_qty.items()
        if qty > 1
    ]
    result = sorted(result, key=lambda x: x["qty"], reverse=True)[:3]

    return result


def unmerge_bill(invoice):
    """Cancelling one of two merged bills unmerges the other (see ury.ury.api.merged_bill)."""
    from ury.ury.api.merged_bill import unmerge_pair

    partner = invoice.get("custom_merged_pos_invoice")
    if not partner or not frappe.db.exists("POS Invoice", partner):
        return
    if frappe.db.get_value("POS Invoice", partner, "custom_merged_pos_invoice") != invoice.name:
        return
    unmerge_pair(invoice.name, partner)


@frappe.whitelist()
def cancel_order(invoice_id, reason):
    pos_invoice = frappe.get_doc("POS Invoice", invoice_id)

    # Authorization gate: the session user must hold cancel rights on this
    # specific invoice before any mutation happens.
    if not frappe.has_permission("POS Invoice", "cancel", doc=pos_invoice):
        frappe.throw(
            _("You do not have permission to cancel this invoice."),
            frappe.PermissionError,
        )

    # Branch scoping: the invoice must belong to the session user's branch
    # (mirrors the getBranch() pattern used across the URY APIs).
    if frappe.session.user != "Administrator":
        user_branch = getBranch()
        if pos_invoice.branch != user_branch:
            frappe.throw(
                _("You are not allowed to cancel an invoice from another branch."),
                frappe.PermissionError,
            )

    # ERPNext does not cancel a bill that another submitted bill links to, and the paid bill is
    # not edited to get around that. Refuse before anything (tables, KOT) has been changed.
    if pos_invoice.docstatus == 1:
        paid_partner = frappe.db.get_value(
            "POS Invoice", {"custom_merged_pos_invoice": pos_invoice.name, "docstatus": 1}, "name"
        )
        if paid_partner:
            frappe.throw(
                _("{0} was paid together with {1} (merged bill) and cannot be cancelled on its own.").format(
                    pos_invoice.name, paid_partner
                )
            )

    # A merged bill is two orders paid as one. Cancelling one of them unmerges the other,
    # which becomes an ordinary bill for its own amount again.
    unmerge_bill(pos_invoice)

    # The parts that were split off this bill must not point at a cancelled bill (ERPNext refuses to save a bill that
    # links to a cancelled one, so they could take no more dishes): they take over the place of the bill in the group.
    frappe.db.set_value(
        "POS Invoice",
        {"custom_split_from": pos_invoice.name, "docstatus": 0},
        "custom_split_from",
        pos_invoice.get("custom_split_from") or None,
        update_modified=False,
    )

    # Release the full merge cluster, not only the primary table and CSV partners (not while another part of the
    # split bill is still unprinted on the table: its guests are still there). Nor while any other order that is not printed
    # is on the table (the next guests, seated after this bill was printed): paying looks at that too, and the table must
    # stay 使用中 with its self ordering open for them.
    if pos_invoice.restaurant_table and not other_unprinted_orders_on_table(pos_invoice):
        release_table_of_invoice(pos_invoice.name, pos_invoice.restaurant_table)

    try:
        cancel_kot(invoice_id)

    except Exception as e:
        # The order is cancelled all the same, but the kitchen may not have been told: leave a trace
        frappe.log_error(
            title="KOT Error",
            message=f"The cancel tickets of {invoice_id} could not be made: {e}\n{frappe.get_traceback()}",
        )

    # 已提交的订单走标准取消流程；草稿订单（进行中的订单）不能调用 cancel()，在 else 中直接改状态
    if pos_invoice.docstatus == 1:
        # Submitted invoice: cancel through the standard document workflow so
        # on_cancel hooks run and GL/payment reversals and audit entries are
        # produced (docstatus=2 on the invoice and its items).
        pos_invoice.cancel()
        pos_invoice.db_set("cancel_reason", reason)
    else:
        # Draft invoice: Frappe's standard workflow does not allow cancelling
        # drafts, so update the status directly as before.
        frappe.db.sql("""
            UPDATE `tabPOS Invoice Item`
            SET docstatus = 2
            WHERE parent = %s
        """, (invoice_id,))

        frappe.db.set_value("POS Invoice", invoice_id, "docstatus", 2)
        frappe.db.set_value("POS Invoice", invoice_id, "status", "Cancelled")
        frappe.db.set_value("POS Invoice", invoice_id, "cancel_reason", reason)

    # a guest's 「お会計」 call about this order is done (a draft is cancelled without the document events)
    from ury.ury.api.service_requests import resolve_requests_of_invoice

    resolve_requests_of_invoice(invoice_id)

# Roles permitted to authorize an additional discount when settling an order.
DISCOUNT_ALLOWED_ROLES = frozenset(
    {"URY Manager", "URY Cashier", "System Manager", "Administrator"}
)
MAX_DISCOUNT_PERCENTAGE = 100


def _validate_additional_discount(additional_discount, pos_profile):
    """Server-side authorization for the discount applied in make_invoice.

    The client-side gate (POS Profile "Enable Discount" checkbox) is only a
    UI convenience; this check is authoritative. Returns the sanitized
    discount percentage (0 when no discount is applied). Raises before any
    invoice state is mutated on failure.
    """
    if additional_discount in (None, ""):
        return 0

    try:
        discount = flt(additional_discount)
    except (TypeError, ValueError):
        frappe.throw(
            _("Invalid discount value: {0}").format(additional_discount),
            frappe.ValidationError,
        )

    if discount <= 0:
        return 0

    profile = frappe.get_doc("POS Profile", pos_profile)

    if not profile.custom_enable_discount:
        frappe.throw(
            _("Discounts are not enabled for POS Profile {0}.").format(pos_profile),
            frappe.PermissionError,
        )

    if discount > MAX_DISCOUNT_PERCENTAGE:
        frappe.throw(
            _("Discount of {0}% exceeds the maximum allowed discount of {1}%.").format(
                discount, MAX_DISCOUNT_PERCENTAGE
            )
        )

    if not DISCOUNT_ALLOWED_ROLES.intersection(frappe.get_roles()):
        frappe.throw(
            _("You do not have permission to apply a discount on this order."),
            frappe.PermissionError,
        )

    return discount


# Method for URY POS
@frappe.whitelist()
def make_invoice(customer, payments, cashier, pos_profile,owner, additionalDiscount=None, table=None, invoice=None, expected_total=None):
    """Settle an order. `expected_total` is the amount due the terminal showed (after the
    discount; both bills of a merged bill); when the bill has changed since, nothing is
    paid and AmountChanged is raised so the POS can show the new amount."""
    require_billing_permission()
    additionalDiscount = _validate_additional_discount(additionalDiscount, pos_profile)

    order_type =  invoice_name = frappe.get_value("POS Invoice",invoice , "order_type")
    invoice = get_order_invoice(table, invoice, order_type, "Payments")
    lock_for_payment(invoice)

    if table:
        restaurant = get_restaurant_and_menu_name(table)
        invoice.restaurant = restaurant

    invoice.customer = customer
    invoice.pos_profile = pos_profile
    
    if additionalDiscount:
        discount_val = frappe.utils.flt(additionalDiscount)
        if discount_val < 0 or discount_val > 100:
            frappe.throw(_("Discount percentage must be between 0 and 100"))
        
        pos_prof = frappe.get_cached_doc("POS Profile", pos_profile)
        if not pos_prof.get("allow_discount_change") and not pos_prof.get("custom_enable_discount"):
            frappe.throw(_("Discount is not allowed for this POS Profile"))
        
        allowed_roles = DISCOUNT_ROLES
        user_roles = set(frappe.get_roles(frappe.session.user))
        if not allowed_roles.intersection(user_roles):
            frappe.throw(_("Not permitted to apply discounts"), frappe.PermissionError)

        invoice.additional_discount_percentage = discount_val
    else:
        invoice.additional_discount_percentage = 0
        
    invoice.calculate_taxes_and_totals()

    invoice.set("payments", [])

    if invoice.custom_merged_pos_invoice:
        target = frappe.get_doc("POS Invoice", invoice.custom_merged_pos_invoice)
        # a discount on a merged bill is the same percentage on both orders
        target.additional_discount_percentage = invoice.additional_discount_percentage
        target.discount_amount = 0
        target.calculate_taxes_and_totals()
        # the tax of each rate is rounded once for the merged bill (the bill made later takes the difference)
        apply_pair_tax(invoice, target)

        doc_req = invoice.rounded_total
        target_req = target.rounded_total
        check_expected_total(expected_total, doc_req + target_req)
        
        target.set("payments", [])
        allocate_payments(invoice, target, payments)

        target.flags.ignore_payment_sync = True
        target.change_amount = 0
        target.base_change_amount = 0

        frappe.flags.in_bill_merge_sync = True
        try:
            target.save(ignore_permissions=True)
        finally:
            frappe.flags.in_bill_merge_sync = False
            
        invoice.flags.ignore_payment_sync = True
    else:
        check_expected_total(expected_total, invoice.rounded_total)
        check_change_is_cash(payments, invoice.rounded_total or invoice.grand_total)
        for d in payments:
            invoice.append(
                "payments", dict(mode_of_payment=d["mode_of_payment"], amount=d["amount"])
            )

    # ERPNext works out the change only while change_amount is 0 (POS Invoice.validate_change_amount): a value left by an
    # earlier save, made when the total was another one, would stay. Let it be worked out from the final amounts.
    invoice.change_amount = 0
    invoice.base_change_amount = 0
    # invoice.owner = owner
    invoice.save()
    try:
        invoice.submit()
    except frappe.PermissionError:
        raise
    except Exception as e:
        frappe.throw(f"Error while settling order: {e}")
        
    # Free the table when no other open drafts remain on this table group

    release_invoice = invoice

    # If this invoice is a secondary merged bill,
    # resolve the primary invoice that owns the tables.
    if (
        not release_invoice.restaurant_table
        and release_invoice.custom_merged_pos_invoice
    ):
        release_invoice = frappe.get_doc(
            "POS Invoice",
            release_invoice.custom_merged_pos_invoice,
        )

    if release_invoice.restaurant_table:
        _free_tables_if_no_open_invoices(
            release_invoice.restaurant_table,
            release_invoice.custom_merged_tables,
        )
        
        

# Cancel KOT Doc Creation
def cancel_kot(invoice_id):

    pos_invoice = frappe.get_doc("POS Invoice", invoice_id)
    pos_profile_id = pos_invoice.pos_profile
    pos_profile = frappe.get_doc("POS Profile", pos_profile_id)
    kot_naming_series = pos_profile.custom_kot_naming_series
    cancel_kot_naming_series = "CNCL-" + kot_naming_series

    items = []
    # Create a list of items for the canceled KOT
    for item in pos_invoice.items:
        order_item = {
            "item_code": item.get("item", item.get("item_code")),
            "qty": item.qty,
            "item_name": item.item_name,
            "comment": item.get("comment") or "",
        }
        items.append(order_item)

    if pos_invoice.restaurant_table:
        restaurant_table = pos_invoice.restaurant_table
    else:
        restaurant_table = None

    # Process items for a canceled KOT
    process_items_for_cancel_kot(
        invoice_id,
        pos_invoice.customer,
        restaurant_table,
        items,
        "",
        pos_profile_id,
        cancel_kot_naming_series,
        "Cancelled",
        items,
    )

    # Set the KOTs associated with the invoice as canceled
    kot_list = frappe.db.get_list(
        "URY KOT",
        filters={
            "invoice": invoice_id,
            "type": ("in", ("New Order", "Order Modified")),
            "docstatus": 1,
        },
        fields=("*"),
    )

    for item in kot_list:
        kot_doc = frappe.get_doc("URY KOT", item.name)
        kot_doc.docstatus = 2
        # A step of cancel_order, which has checked that the user may cancel this order: voiding the tickets
        # does not depend on the user's rights on the tickets (the manager has no cancel right on them)
        kot_doc.flags.ignore_permissions = True
        kot_doc.save()


def change_table_in_kot(invoice, new_table, branch):
    # Get a list of KOTs associated with the POS Invoice
    kot_list = frappe.get_all(
        "URY KOT",
        filters={
            "invoice": invoice,
            "docstatus": 1,
            "order_status": "Ready For Prepare",
            "verified": 0,
        },
    )

    # Update each KOT's restaurant_table and send a real-time update
    for kot in kot_list:
        frappe.db.set_value("URY KOT", kot.name, "restaurant_table", new_table)
        production = frappe.db.get_value("URY KOT", kot.name, "production")
        kot_channel = "{}_{}_{}".format("kot_update", branch, production)
        publish_to_branch(kot_channel, {}, branch)
