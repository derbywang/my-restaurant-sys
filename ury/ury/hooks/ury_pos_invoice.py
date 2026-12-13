import frappe
from ury.ury.api.branch_realtime import publish_to_branch
from datetime import datetime
from frappe.utils import now_datetime, get_time, now, get_datetime
from ury.ury.api.pos_permissions import can_reduce_sent_items
from ury.ury.api.service_item import correctable_service_item
from ury.ury.hooks.ury_bill_change import record_bill_change
from ury.ury.hooks.ury_pos_invoice_return import clear_links_of_the_sale, validate_return
from ury.ury.doctype.ury_order.ury_order import (
    _get_table_group,
    _has_open_pos_invoices_for_cluster,
    release_merge_cluster_tables,
    release_table_of_invoice,
)


def before_insert(doc, method):
    pos_invoice_naming(doc, method)
    order_type_update(doc, method)
    restrict_existing_order(doc, method)


def before_validate(doc, method):
    # Must run before ERPNext's own validate: that is where the per-item tax
    # template is picked, using the tax category of the document.
    set_tax_category(doc, method)
    clear_links_of_the_sale(doc)


def validate(doc, method):
    validate_return(doc)
    validate_invoice(doc, method)
    validate_customer(doc, method)
    validate_price_list(doc, method)
    record_bill_change(doc)  # the band of the bill; never stops the save


def before_submit(doc, method):
    calculate_and_set_times(doc, method)
    validate_invoice_print(doc, method)
    ro_reload_submit(doc, method)


def on_trash(doc, method):
    table_status_delete(doc, method)
    _resolve_service_requests(doc)


def _resolve_service_requests(doc):
    """The order is paid, cancelled or deleted: a guest's 「お会計」 call about it is done."""
    from ury.ury.api.service_requests import resolve_requests_of_invoice

    resolve_requests_of_invoice(doc.name)


def tax_category_for_order(doc):
    """Tax Category for the order type, from the restaurant's settings.

    None when the restaurant has no category configured (sites without
    order-type based tax are left alone) or the order type is not set.
    """
    if not doc.order_type or not doc.restaurant:
        return None
    dine_in, takeaway = frappe.db.get_value(
        "URY Restaurant", doc.restaurant, ["dine_in_tax_category", "takeaway_tax_category"]
    ) or (None, None)
    return (dine_in if doc.order_type == "Dine In" else takeaway) or None


def set_tax_category(doc, method):
    """Set tax_category from the order type, and make the items pick their tax again.

    ERPNext keeps an item's existing item_tax_template as long as it is valid for the
    item at all, whatever the tax category (get_item_details._get_item_tax_template),
    so the templates must be cleared for the new category to take effect.
    """
    if doc.get("is_return"):
        return
    category = tax_category_for_order(doc)
    if not category or doc.tax_category == category:
        return

    doc.tax_category = category
    for item in doc.get("items"):
        item.item_tax_template = None
        item.item_tax_rate = None


def validate_invoice(doc, method):
    if doc.waiter == None or doc.waiter == "":
        doc.waiter = doc.modified_by
    if getattr(frappe.flags, "ury_bill_split", False):
        return
    # a bill that is printed may only be changed by someone who may take dishes back. Not a return: it takes dishes back
    # by nature, has its own rules (ury_pos_invoice_return) and is not in the database when it is first saved
    if not doc.get("is_return") and doc.invoice_printed == 1 and doc.pos_profile and not can_reduce_sent_items(doc.pos_profile):
        # Get the original items from db
        original_doc = frappe.get_doc("POS Invoice", doc.name)
        
        # Create dictionaries to store both quantities and names
        original_items = {
            item.item_code: {"qty": item.qty, "name": item.item_name} 
            for item in original_doc.items
        }
        current_items = {
            item.item_code: {"qty": item.qty, "name": item.item_name} 
            for item in doc.items
        }
        # the service charge line is not a dish: who may settle the bill may correct it
        original_items.pop(correctable_service_item(doc.restaurant), None)
          
        # Check for removed items
        removed_items = set(original_items.keys()) - set(current_items.keys())
        
        # Check for quantity reductions
        reduced_qty_items = []
        for item_code, item_data in original_items.items():
            if (item_code in current_items and 
                current_items[item_code]["qty"] < item_data["qty"]):
                reduced_qty_items.append(
                    f"{item_data['name']} (qty reduced from {item_data['qty']} "
                    f"to {current_items[item_code]['qty']})"
                )
        
        if removed_items or reduced_qty_items:
            error_msg = []
            if removed_items:
                removed_item_names = [
                    original_items[item_code]["name"] 
                    for item_code in removed_items
                ]
                error_msg.append(f"Removed items: {', '.join(removed_item_names)}")
            if reduced_qty_items:
                error_msg.append(f"Modified quantities: {', '.join(reduced_qty_items)}")
                
            frappe.throw(
                ("Cannot modify items after invoice is printed.\n{0}")
                .format("\n".join(error_msg))
            )


def validate_customer(doc, method):
    if doc.customer_name == None or doc.customer_name == "":
        frappe.throw(
            (" Failed to load data , Please Refresh the page ").format(
                doc.customer_name
            )
        )


def calculate_and_set_times(doc, method):
    doc.arrived_time = doc.creation

    current_time = now_datetime()
    
    creation_time = get_datetime(doc.creation)
    
    time_difference = current_time - creation_time
    
    total_seconds = int(time_difference.total_seconds())
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    
    formatted_spend_time = f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    doc.total_spend_time = formatted_spend_time


def validate_invoice_print(doc, method):
    # Check if the invoice has been printed
    invoice_printed = frappe.db.get_value("POS Invoice", doc.name, "invoice_printed")

    # If the invoice is associated with a restaurant table and hasn't been printed
    if doc.restaurant_table and invoice_printed == 0:
        frappe.throw(
            "Printing the invoice is mandatory before submitting. Please print the invoice."
        )


def table_status_delete(doc, method):
    # cancelling or deleting a return says nothing about the guests who sit at its table now
    if doc.restaurant_table and not doc.get("is_return"):
        release_table_of_invoice(doc.name, doc.restaurant_table)


def pos_invoice_naming(doc, method):
    pos_profile = frappe.get_doc("POS Profile", doc.pos_profile)
    restaurant = pos_profile.restaurant

    if not doc.restaurant_table:
        doc.naming_series = frappe.db.get_value(
            "URY Restaurant", restaurant, "invoice_series_prefix"
        )
        
        if doc.order_type == "Aggregators":
            doc.naming_series = frappe.db.get_value(
                "URY Restaurant", restaurant, "aggregator_series_prefix"
            )
    


def order_type_update(doc, method):
    if doc.restaurant_table:
        if not doc.order_type:
            is_take_away = frappe.db.get_value(
                "URY Table", doc.restaurant_table, "is_take_away"
            )
            if is_take_away == 1:
                doc.order_type = "Take Away"
            else:
                doc.order_type = "Dine In"
    


# reload restaurant order page if submitted invoice is open there
def ro_reload_submit(doc, method):
    publish_to_branch("reload_ro", {"name": doc.name}, doc.branch)


def validate_price_list(doc, method):
        
    if doc.restaurant:
        
        if doc.restaurant_table:
            room = frappe.db.get_value("URY Table", doc.restaurant_table, "restaurant_room")
            menu_name = (
                frappe.db.get_value("URY Restaurant", doc.restaurant, "active_menu")
                if not frappe.db.get_value(
                    "URY Restaurant", doc.restaurant, "room_wise_menu"
                )
                else frappe.db.get_value(
                    "Menu for Room", {"parent": doc.restaurant, "room": room}, "menu"
                )
            )

            doc.selling_price_list = frappe.db.get_value(
                "Price List", dict(restaurant_menu=menu_name, enabled=1)
            )
        
        if doc.order_type == "Aggregators":
            price_list = frappe.db.get_value("Aggregator Settings",
                {"customer": doc.customer, "parent": doc.branch, "parenttype": "Branch"},
                "price_list",
                )
            
            if not price_list:
                frappe.throw(f"Price list for customer {doc.customer} in branch {doc.branch} not found in Aggregator Settings.")
                
            doc.selling_price_list = price_list
            
        else:
            menu_name = frappe.db.get_value("URY Restaurant", doc.restaurant, "active_menu") 

            doc.selling_price_list = frappe.db.get_value(
                "Price List", dict(restaurant_menu=menu_name, enabled=1)
            )
            

def restrict_existing_order(doc, event):
    # a return carries the table of the bill it gives back; it is not an order of the guests who sit there now
    if not doc.restaurant_table or doc.get("is_return"):
        return

    if getattr(frappe.flags, "ury_bill_split", False):
        return

    if doc.get("custom_split_from"):
        source = frappe.db.get_value(
            "POS Invoice",
            doc.custom_split_from,
            ["docstatus", "restaurant_table"],
            as_dict=True,
        )
        if (
            source
            and source.docstatus == 0
            and (source.restaurant_table or "") == (doc.restaurant_table or "")
        ):
            return

    invoice_exist = frappe.db.exists(
        "POS Invoice",
        {
            "restaurant_table": doc.restaurant_table,
            "docstatus": 0,
            "invoice_printed": 0,
        },
    )
    if invoice_exist:
        frappe.throw(
            ("Table {0} has an existing invoice").format(doc.restaurant_table)
        )

def sync_merged_invoice(doc):
    if getattr(frappe.flags, "in_bill_merge_sync", False):
        return

    linked_invoice = doc.custom_merged_pos_invoice
    if not linked_invoice:
        return

    frappe.flags.in_bill_merge_sync = True

    try:
        if not frappe.db.exists("POS Invoice", linked_invoice):
            return

        target = frappe.get_doc("POS Invoice", linked_invoice)

        # sync invoice printed
        target.invoice_printed = doc.invoice_printed

        # sync payment
        if doc.paid_amount > 0 and not getattr(doc.flags, "ignore_payment_sync", False):

            target.set("payments", [])

            for p in doc.payments:
                target.append("payments", {
                    "mode_of_payment": p.mode_of_payment,
                    "amount": target.rounded_total,
                    "base_amount": target.rounded_total,
                    "account": getattr(p, "account", None)
                })

            target.paid_amount = target.rounded_total

        # sync submit/payment status
        if doc.docstatus == 1 and target.docstatus == 0:
            # the other bill is submitted from a document loaded here: it takes its part of the tax of the merged
            # bill again (the tax of each rate is rounded once for the whole), or the submit would calculate its own
            _apply_pair_tax_for_submit(doc, target)

            target.flags.ignore_validate_update_after_submit = True

            if target.docstatus == 0:
                target.save(ignore_permissions=True)
                target.submit()

        elif target.docstatus == 0:
            # a paid or cancelled bill is not saved again
            target.save(ignore_permissions=True)

        publish_to_branch(
            "pos_invoice_updated",
            {
                "name": target.name,
                "docstatus": target.docstatus,
                "paid_amount": target.paid_amount,
                "invoice_printed": target.invoice_printed
            },
            target.branch,
        )

    except Exception:
        frappe.log_error(
            frappe.get_traceback(),
            "Merged Invoice Sync Failed"
        )

    finally:
        frappe.flags.in_bill_merge_sync = False


def _apply_pair_tax_for_submit(paid, target):
    from ury.ury.api.merged_bill import apply_pair_tax

    calculated = frappe.get_doc(paid.as_dict())
    calculated.calculate_taxes_and_totals()
    target.calculate_taxes_and_totals()
    apply_pair_tax(calculated, target)
    # the change is worked out again from the final amounts (see make_invoice): the bill paid first holds all of it
    target.change_amount = 0
    target.base_change_amount = 0


def refresh_merged_snapshot(doc):
    """Keep what the merged order shows of this one (its total and its items) current.

    `custom_merged_total` and the detail rows of the other order are copies taken when the
    bills were merged; without this, an item added later is missing from them.
    """
    partner = doc.get("custom_merged_pos_invoice")
    if not partner or doc.docstatus != 0:
        return
    if frappe.db.get_value("POS Invoice", partner, "docstatus") != 0:
        return
    frappe.db.set_value(
        "POS Invoice", partner, "custom_merged_total", doc.rounded_total or doc.grand_total, update_modified=False
    )
    frappe.db.delete("URY Merged POS Invoice Detail", {"parent": partner, "parenttype": "POS Invoice"})
    for idx, item in enumerate(doc.items, start=1):
        frappe.get_doc(
            {
                "doctype": "URY Merged POS Invoice Detail",
                "parent": partner,
                "parenttype": "POS Invoice",
                "parentfield": "custom_merged_pos_invoice_details",
                "idx": idx,
                "item_code": item.item_code,
                "item_name": item.item_name,
                "qty": item.qty,
                "rate": item.rate,
                "amount": item.amount,
            }
        ).db_insert()


def on_update(doc, method):
    refresh_merged_snapshot(doc)
    sync_merged_invoice(doc)


def on_submit(doc, method):
    sync_merged_invoice(doc)
    release_merged_tables(doc)
    _resolve_service_requests(doc)

def release_merged_tables(doc):

    invoices = [doc]

    if doc.custom_merged_pos_invoice:
        try:
            invoices.append(
                frappe.get_doc(
                    "POS Invoice",
                    doc.custom_merged_pos_invoice
                )
            )
        except Exception:
            pass

    for invoice in invoices:

        # only release dine in tables
        if invoice.order_type != "Dine In":
            continue

        if not invoice.restaurant_table:
            continue

        # The bill of the last guests may be paid after the next guests were seated and have an order
        # that is not printed yet: their table is not free.
        if _has_open_pos_invoices_for_cluster(
            _get_table_group(invoice.restaurant_table, invoice.get("custom_merged_tables"))
        ):
            continue

        frappe.db.set_value(
            "URY Table",
            invoice.restaurant_table,
            {
                "occupied": 0,
                "latest_invoice_time": None,
            },
            update_modified=False,
        )