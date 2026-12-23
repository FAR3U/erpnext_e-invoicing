import frappe

from e_invoicing.catalog import get_entries

no_cache = 1


def get_context(context):
	context.no_cache = 1
	context.title = "Catalogue"
	context.entries = get_entries()
	context.categories = sorted({entry.category for entry in context.entries})
	company = frappe.defaults.get_global_default("company")
	context.email = frappe.db.get_value("Company", company, "email") if company else None
