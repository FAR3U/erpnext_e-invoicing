"""Fixes for bugs in erpnext_france, kept here so that updating that app does not remove them.

Frappe hooks can add to another app but not remove from it, so each fix replaces one function or
class attribute of erpnext_france in memory. Its files are never changed. The fixes call the original
function where possible, so changes made upstream still apply.

`apply_fixes` runs from hooks.py and does the work once per process. If an update removes or renames
a function, that fix is skipped and reported by `bench migrate`.
"""

import functools
import types
from importlib import import_module
from threading import RLock

import frappe

from e_invoicing.transaction_log import get_report_data, hash_stored_data
from e_invoicing.vat import keep_erpnext_vat, restore_vat_rows


def use_ledger_outstanding(original):
	"""Do not overwrite the outstanding amount of an invoice when it is paid.

	ERPNext already calculates it from the Payment Ledger. The original recalculates it from the
	current payment only: 400 then 600 on an invoice of 1000 leaves 400. It is kept for the final
	invoice of a down payment, which relies on it.
	"""

	@functools.wraps(original)
	def set_paid_amount_of_linked_invoice(doc, method=None):
		references = doc.get("references") or []
		if not references or references[0].get("reference_doctype") != "Sales Invoice":
			return

		is_final_invoice = frappe.db.exists(
			"Sales Invoice Advance",
			{
				"parenttype": "Sales Invoice",
				"parent": references[0].get("reference_name"),
				"is_down_payment": 1,
			},
		)
		if is_final_invoice:
			return original(doc, method)

	return set_paid_amount_of_linked_invoice


def skip_rename_during_submit(doctype):
	"""Do nothing: the original commits in the middle of the submission of a Sales Invoice.

	If a later step failed, the invoice stayed submitted without its transaction log entry.
	ERPNext renames the entries every hour from its scheduler.
	"""


class FrappeWithoutListPermissions:
	"""The frappe module, with `get_list` replaced by `get_all`."""

	def __getattr__(self, name):
		return getattr(frappe, "get_all" if name == "get_list" else name)


def check_terms_without_payment_access(original):
	"""Let users who cannot read payments edit a submitted Sales Order.

	The original reads payments with the user's permissions, so it fails for them. This runs the same
	code without that restriction. Only this function is affected, not the rest of its module.
	"""
	function = types.FunctionType(
		original.__code__,
		{**original.__globals__, "frappe": FrappeWithoutListPermissions()},
		original.__name__,
		original.__defaults__,
		original.__closure__,
	)
	return functools.wraps(original)(function)


def add_get_asset(sales_invoice):
	"""Add the method that erpnext_france calls but ERPNext no longer has.

	Without it, an invoice with a fixed asset cannot be submitted.
	"""
	if not hasattr(sales_invoice, "get_asset"):
		sales_invoice.get_asset = lambda self, item: frappe.get_doc("Asset", item.asset)
	return sales_invoice


def use_erpnext_due_dates(original):
	"""Give a due date to the ordinary payment terms chosen by hand.

	The original only knows the terms used before invoicing. It is kept for those.
	"""

	# No functools.wraps: Frappe would read the original signature and drop `bill_date`
	@frappe.whitelist()
	def get_payment_term_details(
		term,
		posting_date=None,
		grand_total=None,
		base_grand_total=None,
		delivery_date=None,
		bill_date=None,
	):
		from erpnext.controllers.accounts_controller import get_payment_term_details as erpnext_details

		if isinstance(term, str):
			term_doc = frappe.get_cached_doc("Payment Term", term)
			if not term_doc.get("payment_terms_before_invoice"):
				return erpnext_details(term, posting_date, grand_total, base_grand_total, bill_date)

		return original(term, posting_date, grand_total, base_grand_total, delivery_date)

	return get_payment_term_details


def only_for(*roles):
	"""Restrict a method callable from the browser to some roles."""

	def fix(original):
		@frappe.whitelist()
		@functools.wraps(original)
		def restricted(*args, **kwargs):
			frappe.only_for(roles, message=True)
			return original(*args, **kwargs)

		return restricted

	return fix


def check_reference_permission(original):
	"""Only list the payments of a document that the user can read."""

	@frappe.whitelist()
	@functools.wraps(original)
	def payment_entry_ref(reference_doctype, reference_name):
		frappe.has_permission(reference_doctype, "read", reference_name, throw=True)
		return original(reference_doctype, reference_name)

	return payment_entry_ref


def keep_settings_on_migrate(original):
	"""Do not reset the stock, print and system settings on every migrate."""

	@functools.wraps(original)
	def setup_migrate():
		return None

	return setup_migrate


OVERRIDES = "erpnext_france.erpnext_france.overrides.doctype"
DOCTYPES = "erpnext_france.erpnext_france.doctype"
REPORTS = "erpnext_france.erpnext_france.report"

# (ID in Thoughts/REVIEW.md, module, function or class, fix)
FIXES = (
	("F1", "erpnext_france.controllers.taxes", "before_save", keep_erpnext_vat),
	(
		"F3a",
		"erpnext_france.controllers.down_payment_invoice",
		"set_paid_amount_of_linked_invoice",
		use_ledger_outstanding,
	),
	(
		"F3b",
		f"{OVERRIDES}.sales_invoice_down_payment",
		"rename_temporarily_named_docs",
		lambda original: skip_rename_during_submit,
	),
	(
		"F3d",
		"erpnext_france.controllers.sales_order",
		"verify_sales_orders_terms",
		check_terms_without_payment_access,
	),
	("F4", f"{DOCTYPES}.transaction_log.transaction_log", "TransactionLog", hash_stored_data),
	("F4", f"{REPORTS}.transaction_log_report.transaction_log_report", "get_data", get_report_data),
	("F5", "erpnext_france.controllers.party", "get_payment_term_details", use_erpnext_due_dates),
	("F7", f"{OVERRIDES}.sales_invoice_down_payment", "SalesInvoiceDownPayment", add_get_asset),
	(
		"F9",
		f"{DOCTYPES}.accounting_journal.accounting_journal",
		"accounting_journal_adjustment",
		only_for("Accounts Manager", "System Manager"),
	),
	(
		"F9",
		f"{DOCTYPES}.accounting_export.exporter",
		"export_data",
		only_for("Accounts User", "Accounts Manager", "System Manager"),
	),
	(
		"F9",
		"erpnext_france.controllers.mark_gl_entry_as_exported",
		"mark_gl_entry_as_exported",
		only_for("Accounts User", "Accounts Manager", "System Manager"),
	),
	(
		"F9",
		"erpnext_france.utils.create_tax_template",
		"create_tax_template",
		only_for("Accounts Manager", "System Manager"),
	),
	(
		"F9",
		"erpnext_france.setup",
		"make_payment_terms_fixtures",
		only_for("Accounts Manager", "System Manager"),
	),
	(
		"F9",
		"erpnext_france.controllers.payment_entry_ref",
		"payment_entry_ref",
		check_reference_permission,
	),
	("F11", "erpnext_france.setup", "setup_migrate", keep_settings_on_migrate),
)

_lock = RLock()
_missing = None


def apply_fixes(*args, **kwargs):
	"""Apply the fixes once per process. Return those whose function was not found."""
	global _missing

	if _missing is not None:
		return _missing

	with _lock:
		if _missing is None:
			missing = []
			for fix_id, module_name, attribute, fix in FIXES:
				try:
					module = import_module(module_name)
					setattr(module, attribute, fix(getattr(module, attribute)))
				except (ImportError, AttributeError):
					missing.append(f"{fix_id}: {module_name}.{attribute}")
			_missing = missing

	return _missing


def before_validate(doc, method=None):
	"""Restore the VAT rows, and cover code run outside a request or a job, such as bench console."""
	apply_fixes()
	restore_vat_rows(doc)


def after_migrate():
	"""Report the fixes made ineffective by an update, and keep ERPNext's General Ledger report."""
	missing = apply_fixes()
	if missing:
		message = "\n".join(missing)
		print(f"WARNING: erpnext_france fixes not applied, check e_invoicing/erpnext_france_fixes.py:\n{message}")
		frappe.log_error(title="erpnext_france fixes not applied", message=message)

	# F10: the erpnext_france version has wrong opening balances and ignores user restrictions
	if frappe.db.get_value("Report", "General Ledger", "module") not in (None, "Accounts"):
		frappe.db.set_value("Report", "General Ledger", "module", "Accounts")
