"""Let ERPNext calculate the VAT of sales documents when erpnext_france has nothing to add.

On every save, erpnext_france deletes all tax rows and writes the VAT back as fixed amounts, even
without ecotax. That is wrong with a discount on the whole invoice, prices including VAT, freight or
a shipping rule, and the amount no longer follows changes on a submitted order.

ERPNext's own calculation is used only when it is certain to charge the same VAT accounts, that is:
sales documents, with a tax template, without ecotax or down payment, where the template of the
document and those of its items use the same accounts. Everything else keeps the erpnext_france
behaviour. Purchases always do.
"""

import functools

import frappe
from frappe.utils import cint, flt

SALES_DOCTYPES = ("Quotation", "Sales Order", "Sales Invoice")


def get_template_rows(doc):
	"""Return the tax rows ERPNext should calculate for `doc`, or None to leave it to erpnext_france."""
	if doc.doctype not in SALES_DOCTYPES or not doc.get("taxes_and_charges") or not doc.get("items"):
		return None

	if cint(doc.get("is_down_payment_invoice")) or cint(doc.get("is_consolidated")):
		return None

	if any(cint(tax.get("ecotax")) for tax in doc.get("taxes")):
		return None

	rows = frappe.get_cached_doc("Sales Taxes and Charges Template", doc.taxes_and_charges).taxes
	if not rows or any(row.charge_type != "On Net Total" for row in rows):
		return None

	charged_accounts = {row.account_head for row in rows if flt(row.rate)}
	all_accounts = {row.account_head for row in rows}

	for item in doc.get("items"):
		if item.item_code:
			item_doc = frappe.get_cached_doc("Item", item.item_code)
			if item_doc.get("eco_part") or cint(item_doc.get("is_down_payment_item")):
				return None

		if item.get("item_tax_template"):
			item_accounts = {
				tax.tax_type
				for tax in frappe.get_cached_doc("Item Tax Template", item.item_tax_template).taxes
			}
			# An account missing from the document would not be charged,
			# and one missing from the item would be charged in addition to the item's own rate.
			if not (charged_accounts <= item_accounts <= all_accounts):
				return None

	return rows


def is_fixed_vat_row(tax):
	"""True for a VAT row written by erpnext_france."""
	return tax.charge_type == "Actual" and cint(tax.get("dont_recompute_tax")) and not cint(tax.get("ecotax"))


def restore_vat_rows(doc, method=None):
	"""Before validation, replace the fixed VAT amounts with the rows of the tax template."""
	rows = get_template_rows(doc)
	if not rows:
		return

	accounts = {row.account_head for row in rows}
	kept = [
		tax for tax in doc.get("taxes") if not (is_fixed_vat_row(tax) and tax.account_head in accounts)
	]
	present = {tax.account_head for tax in kept}
	missing = [row for row in rows if row.account_head not in present]
	if not missing:
		return

	# The rows are only added when nothing depends on the position of another row
	if any(tax.get("row_id") for tax in kept):
		return

	doc.set("taxes", [])
	for row in missing:
		doc.append(
			"taxes",
			{
				"charge_type": row.charge_type,
				"account_head": row.account_head,
				"description": row.description,
				"rate": row.rate,
				"cost_center": row.get("cost_center"),
				"included_in_print_rate": row.get("included_in_print_rate"),
			},
		)
	for tax in kept:
		tax.idx = None
		doc.append("taxes", tax)


def keep_erpnext_vat(original):
	"""Skip the rebuild of tax rows when ERPNext has already calculated them."""

	@functools.wraps(original)
	def before_save(doc, method=None):
		# An invoice merged from the point of sale already has its final amounts
		if cint(doc.get("is_consolidated")):
			return

		rows = get_template_rows(doc)
		if rows:
			taxes = doc.get("taxes")
			present = {tax.account_head for tax in taxes if not is_fixed_vat_row(tax)}
			if {row.account_head for row in rows} <= present and not any(map(is_fixed_vat_row, taxes)):
				return

		return original(doc, method)

	return before_save
