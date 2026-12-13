import frappe
import os
import click
from frappe import _

from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from ury.role_permissions import setup_role_permissions

def after_install():
    create_custom_fields(get_custom_fields())
    create_custom_fields(get_bill_custom_fields())
    add_roles_to_administrator()
    setup_role_permissions()

def add_roles_to_administrator():
    try:
        user = frappe.get_doc("User", "Administrator")
        user.add_roles("URY Cashier", "URY Manager", "URY Captain","URY Admin")
    except Exception as e:
        frappe.log_error(f"Failed to add URY roles to Administrator: {e}", "URY Setup Error")
        
def before_uninstall():
	delete_custom_fields(get_custom_fields())
 
def get_bill_custom_fields():
	"""The fields of the bill handed over before payment (URY JP Bill); also added by the patch add_bill_fields."""
	return {
		"POS Invoice": [
			{
				"fieldname": "custom_bill_change",
				"fieldtype": "Data",
				"label": "Bill Change",
				"insert_after": "invoice_printed",
				"read_only": 1,
				"hidden": 1,
				"no_copy": 1,
				"translatable": 0,
			}
		],
		"User": [
			{
				"fieldname": "custom_staff_number",
				"fieldtype": "Data",
				"label": "Staff Number",
				"insert_after": "full_name",
				"translatable": 0,
			}
		],
	}


def get_custom_fields():
	"""URY specific custom fields that need to be added to the masters in ERPNext"""
	return {
		"Item": [
			{
				"fieldname": "custom_translations",
				"fieldtype": "Table",
				"label": "Names in Other Languages (ordering page)",
				"options": "URY Translation Row",
				"insert_after": "item_name",
				"description": "What the guests read on the ordering page in another language. Without a row for their language the item name above is shown.",
			},
		],
     	"POS Invoice": [
				{
					"fieldname": "mobile_number",
					"fieldtype": "Data",
					"fetch_from": "customer.mobile_number",
					"label": "Mobile Number",
					"insert_after": "customer_name",
					"translatable": 0,
				},
				{
					"fieldname": "order_info",
					"fieldtype": "Section Break",
					"label": "Order Info",
					"insert_after": "return_against",
				},
				{
					"fieldname": "order_type",
					"fieldtype": "Select",
					"label": "Order Type",
					"options": '\nDine In\nPhone In\nTake Away\nDelivery\nAggregators',
					"insert_after": "order_info",
					"translatable": 0
				},
				{
					"fieldname": "waiter",
					"fieldtype": "Data",
					"label": "Waiter",
					"read_only": 1,
					"insert_after": "order_type",
					"translatable": 0
				},
				{
					"fieldname": "column_break_rwbwf",
					"fieldtype": "Column Break",
					"insert_after": "invoice_printed"
				},
				{
					"fieldname": "no_of_pax",
					"fieldtype": "Data",
					"label": "Pax",
					"insert_after": "column_break_rwbwf",
					"read_only": 1,
					"translatable": 0
				},
				{
					"fieldname": "cashier",
					"fieldtype": "Data",
					"label": "Cashier",
					"insert_after": "no_of_pax",
					"read_only": 1,
					"translatable": 0
				},
				{
					"fieldname": "invoice_printed",
					"fieldtype": "Check",
					"label": "Invoice Printed",
					"insert_after": "waiter",
					"read_only": 1,
				},
				{
					"fieldname": "invoice_created",
					"fieldtype": "Check",
					"label": "Invoice Created",
					"insert_after": "cashier",
					"read_only": 1,
					"hidden": 1,
				},
				{
					"fieldname": "restaurant_info",
					"fieldtype": "Section Break",
					"label": "Restaurant Info",
					"insert_after": "custom_aggregator_id",
				},
				{
					"fieldname": "restaurant",
					"fetch_from": "pos_profile.restaurant",
					"fieldtype": "Link",
					"insert_after": "restaurant_info",
					"label": "Restaurant",
					"options": "URY Restaurant",
					"read_only": 1,
				},
				{
					"fieldname": "branch",
					"fetch_from": "pos_profile.branch",
					"fetch_if_empty": 1,
					"fieldtype": "Link",
					"insert_after": "restaurant",
					"label": "Branch",
					"options": "Branch",
					"read_only": 1,
				},
				{
					"fieldname": "restaurant_table",
					"fieldtype": "Link",
					"insert_after": "branch",
					"label": "Restaurant Table",
					"options": "URY Table",
					"read_only": 1,
				},
				{
					"fieldname": "custom_merged_tables",
					"fieldtype": "Data",
					"insert_after": "restaurant_table",
					"label": "Merged Tables",
				},
				{
					"fieldname": "custom_split_from",
					"fieldtype": "Link",
					"insert_after": "custom_merged_tables",
					"label": "Split From",
					"options": "POS Invoice",
					"read_only": 1,
				},
				{
					"fieldname": "custom_split_group",
					"fieldtype": "Data",
					"insert_after": "custom_split_from",
					"label": "Split Group",
					"read_only": 1,
				},
				{
					"fieldname": "column_break_gd1mq",
					"fieldtype": "Column Break",
					"insert_after": "custom_restaurant_room",
				},
				{
					"fieldname": "arrived_time",
					"fieldtype": "Data",
					"insert_after": "column_break_gd1mq",
					"label": "Arrived Time"
				},
				{
					"fieldname": "total_spend_time",
					"fieldtype": "Data",
					"insert_after": "arrived_time",
					"label": "Total Spend Time"
				},
				{
					"fieldname": "self_ordering_info",
					"fieldtype": "Section Break",
					"label": "Self Ordering Info",
					"insert_after": "total_spend_time",
					"collapsible": 1,
				},
				{
					"fieldname": "custom_order_source",
					"fieldtype": "Select",
					"default": "POS",
					"options": "\nPOS\nCaptain\nQR Table\nQR Pickup\nKiosk\nTable Tablet",
					"label": "Order Source",
					"insert_after": "self_ordering_info",
					"read_only": 1,
					"translatable": 0,
				},
				{
					"fieldname": "column_break_selford",
					"fieldtype": "Column Break",
					"insert_after": "custom_order_source",
				},
				{
					"fieldname": "custom_ordering_device",
					"fieldtype": "Link",
					"options": "URY Ordering Device",
					"label": "Ordering Device",
					"insert_after": "column_break_selford",
					"read_only": 1,
				},
				{
					"fieldname": "custom_ordering_session",
					"fieldtype": "Link",
					"options": "URY Ordering Session",
					"label": "Ordering Session",
					"insert_after": "custom_ordering_device",
					"read_only": 1,
				}
				],

		"Sales Invoice": [
					{
					"fieldname": "mobile_number",
					"fieldtype": "Data",
					"fetch_from": "customer.mobile_number",
					"label": "Mobile Number",
					"insert_after": "customer_name",
					"translatable": 0,
				},
				{
					"fieldname": "order_info",
					"fieldtype": "Section Break",
					"label": "Order Info",
					"insert_after": "amended_from",
				},
				{
					"fieldname": "order_type",
					"fieldtype": "Select",
					"default": "Dine In",
					"options": "URY Restaurant",
					"label": "Order Type",
					"options": "\nDine In\nTake Away\nDelivery\nPhone In\nAggregators",
					"insert_after": "order_info",
					"translatable": 0
				},
				{
					"fieldname": "waiter",
					"fieldtype": "Data",
					"label": "Waiter",
					"read_only": 1,
					"insert_after": "order_type",
					"translatable": 0
				},
				{
					"fieldname": "column_break_rwbwf",
					"fieldtype": "Column Break",
					"insert_after": "waiter"
				},
				{
					"fieldname": "no_of_pax",
					"fieldtype": "Int",
					"label": "Pax",
					"insert_after": "column_break_bc56k",
					"read_only": 1,
					"translatable": 0
				},
				{
					"fieldname": "cashier",
					"fieldtype": "Data",
					"label": "Cashier",
					"insert_after": "no_of_pax",
					"read_only": 1,
					"translatable": 0
				},
				{
					"fieldname": "restaurant_info",
					"fieldtype": "Section Break",
					"label": "Restaurant Info",
					"insert_after": "cashier",
				},
				{
					"fieldname": "restaurant",
					"fieldtype": "Link",
					"insert_after": "restaurant_info",
					"label": "Restaurant",
					"options": "URY Restaurant",
					"read_only": 0,
				},
				{
					"fieldname": "branch",
					"fieldtype": "Link",
					"insert_after": "restaurant",
					"label": "Branch",
					"options": "Branch",
					"read_only": 0,
				},
				{
					"fieldname": "restaurant_table",
					"fieldtype": "Link",
					"insert_after": "branch",
					"label": "Restaurant Table",
					"options": "URY Table",
					"read_only": 0,
				},
				{
					"fieldname": "column_break_gd1mq",
					"fieldtype": "Column Break",
					"insert_after": "restaurant_table",
				},
				{
					"fieldname": "arrived_time",
					"fieldtype": "Data",
					"insert_after": "column_break_hnrk9",
					"label": "Arrived Time"
				},
				{
					"fieldname": "total_spend_time",
					"fieldtype": "Data",
					"insert_after": "arrived_time",
					"label": "Total Spend Time"
				}
				],

		"POS Profile": [
			{
				"fieldname": "custom_tax_rounding",
				"fieldtype": "Select",
				"label": "Tax Rounding",
				"options": "Round Down\nRound Half Up\nRound Up",
				"default": "Round Down",
				"insert_after": "apply_discount_on",
				"description": "How the fraction of the tax is handled. The tax of each rate is calculated once per invoice.",
			},
			{
				"fieldname": "restaurant_info",
				"fieldtype": "Section Break",
				"label": "Restaurant Info",
				"insert_after": "company_address",
			},
			{
				"fieldname": "restaurant",
				"fieldtype": "Link",
				"insert_after": "restaurant_info",
				"label": "Restaurant",
				"options": "URY Restaurant",
			},
			{
				"fieldname": "column_break_c10ag",
				"fieldtype": "Column Break",
				"insert_after": "restaurant",
			},
			{
				"fetch_from": "restaurant.branch" ,
				"fieldname": "branch",
				"fieldtype": "Link",
				"insert_after": "column_break_c10ag",
				"label": "Branch",
				"options": "Branch"
			},
			{
				"fieldname": "printer_info",
				"fieldtype": "Section Break",
				"label": "Printer Info",
				"insert_after": "branch",
			},
			{
				"depends_on": "eval:doc.qz_print != 1;" , 
				"fieldname": "printer_settings",
				"fieldtype": "Table",
				"insert_after": "printer_info",
				"label": "Printer Settings",
				"options": "URY Printer Settings"
			},
			{
				"fieldname": "qz_print",
				"fieldtype": "Check",
				"label": "QZ Print",
				"insert_after": "printer_settings"
			},
			{
				"depends_on": "qz_print",
				"fieldname": "qz_host",
				"fieldtype": "Data",
				"insert_after": "qz_print",
				"label": "QZ Host",
				"translatable": 0,
			}
		],
  
		"POS Opening Entry": [
			{
				"fieldname": "restaurant_info",
				"fieldtype": "Section Break",
				"label": "Restaurant Info",
				"insert_after": "user",
			},
			{
				"fieldname": "restaurant",
				"fetch_from": "pos_profile.restaurant",
				"fieldtype": "Link",
				"insert_after": "restaurant_info",
				"label": "Restaurant",
				"options": "URY Restaurant",
				"reqd": 1
			},
			{
				"fieldname": "column_break_e3dky",
				"fieldtype": "Column Break",
				"insert_after": "restaurant",
			},
			{	
				"fieldname": "branch",
				"fetch_from": "pos_profile.branch",
				"fieldtype": "Link",
				"insert_after": "column_break_e3dky",
				"label": "Branch",
				"options": "Branch",
				"reqd": 1
			}
		],

		"Price List": [
			{
				"fieldname": "restaurant_menu",
				"fieldtype": "Link",
				"options": "URY Menu",
				"label": "Restaurant Menu",
				"insert_after": "currency",
			}
		],
  
		"Branch": [
			{
				"fieldname": "user",
				"fieldtype": "Table",
				"options": "URY User",
				"label": "User",
				"insert_after": "branch",
				"reqd": 1
			}
		],

		"Customer": [
			{
				"fieldname": "mobile_number",
				"fieldtype": "Data",
				"label": "Mobile Number",
				"insert_after": "customer_type",
				"translatable": 0,
			},
		],

		"POS Invoice Item": [
			{
				"fieldname": "comment",
				"fieldtype": "Data",
				"label": "Comment",
				"insert_after": "qty",
				"translatable": 0
			}
		],

		"URY KOT": [
			{
				"fieldname": "custom_merged_tables",
				"fieldtype": "Data",
				"insert_after": "restaurant_table",
				"label": "Merged Tables",
				"read_only": 1,
			},
		],
     
    }
 
def delete_custom_fields(custom_fields):
    for doctype, fields in custom_fields.items():
        frappe.db.delete(
			"Custom Field",
			{
				"fieldname": ("in", [field["fieldname"] for field in fields]),
				"dt": doctype,
			},
		)
        
        frappe.clear_cache(doctype=doctype)
 
 
    
