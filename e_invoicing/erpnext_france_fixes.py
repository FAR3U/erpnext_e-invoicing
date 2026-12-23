"""Fixes for bugs in erpnext_france, kept here so that updating that app does not remove them.

Frappe hooks can add to another app but not remove from it, so each fix replaces one function or
class attribute of erpnext_france in memory. Its files are never changed. The fixes call the original
function where possible, so changes made upstream still apply.

`apply_fixes` runs from hooks.py and does the work once per process. If an update removes or renames
a function, that fix is skipped and reported by `bench migrate`.

They are written for the version-15 branch of erpnext_france of December 2026. The IDs are those of our
review; a missing one is a bug that erpnext_france has fixed since.
"""

import functools
import types
from importlib import import_module
from threading import RLock

import frappe

from e_invoicing.transaction_log import get_report_data, hash_stored_data
from e_invoicing.vat import keep_erpnext_vat, restore_vat_rows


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


def repair_asset_sale(sales_invoice):
	"""Let an invoice that sells a fixed asset be submitted, then cancelled.

	erpnext_france calls `get_asset`, which ERPNext no longer has. It also writes the disposal date as
	if every invoice was being submitted, so a cancelled sale would leave its date on the asset.
	"""
	if not hasattr(sales_invoice, "get_asset"):
		sales_invoice.get_asset = lambda self, item: frappe.get_doc("Asset", item.asset)

	original = sales_invoice.set_asset_status

	@functools.wraps(original)
	def set_asset_status(self, asset):
		sold = self.docstatus == (2 if self.is_return else 1)
		asset.db_set("disposal_date", self.get_disposal_date() if sold else None)
		return original(self, asset)

	sales_invoice.set_asset_status = set_asset_status
	return sales_invoice


def do_nothing(original):
	"""Do not depreciate a sold asset a second time.

	ERPNext does it in `process_asset_depreciation`, before the accounting entries. The original does
	it again while it builds them, with calls that fail since ERPNext added an argument.
	"""

	@functools.wraps(original)
	def already_done(*args, **kwargs):
		return None

	return already_done


def use_invoice_date(original):
	"""Date the entries of a sold asset like its invoice. The original leaves the date of the day."""

	@functools.wraps(original)
	def get_gl_entries(
		asset, selling_amount=0, finance_book=None, voucher_type=None, voucher_no=None, date=None
	):
		date = date or frappe.db.get_value(voucher_type, voucher_no, "posting_date")
		return original(asset, selling_amount, finance_book, voucher_type, voucher_no, date)

	return get_gl_entries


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


def check_write_permission(original):
	"""Only recalculate a document that the user can change: the original saves it without checking."""

	@frappe.whitelist()
	@functools.wraps(original)
	def recompute_ecopart_taxes(docname, doctype="Quotation"):
		frappe.has_permission(doctype, "write", docname, throw=True)
		return original(docname, doctype)

	return recompute_ecopart_taxes


def check_reference_permission(original):
	"""Only list the payments of a document that the user can read."""

	@frappe.whitelist()
	@functools.wraps(original)
	def payment_entry_ref(reference_doctype, reference_name):
		frappe.has_permission(reference_doctype, "read", reference_name, throw=True)
		return original(reference_doctype, reference_name)

	return payment_entry_ref


SALES_INVOICE = "erpnext_france.erpnext_france.overrides.doctype.sales_invoice_france"
ACCOUNTS_ROLES = ("Accounts User", "Accounts Manager", "System Manager")
DOCTYPES = "erpnext_france.erpnext_france.doctype"
REPORTS = "erpnext_france.erpnext_france.report"

# (ID, module, function or class, fix)
FIXES = (
	("F1", "erpnext_france.controllers.taxes", "before_save", keep_erpnext_vat),
	(
		"F3d",
		"erpnext_france.controllers.sales_order",
		"verify_sales_orders_terms",
		check_terms_without_payment_access,
	),
	("F4", f"{DOCTYPES}.transaction_log.transaction_log", "TransactionLog", hash_stored_data),
	("F4", f"{REPORTS}.transaction_log_report.transaction_log_report", "get_data", get_report_data),
	("F7", SALES_INVOICE, "SalesInvoiceFrance", repair_asset_sale),
	("F7", SALES_INVOICE, "depreciate_asset", do_nothing),
	("F7", SALES_INVOICE, "reset_depreciation_schedule", do_nothing),
	("F7", SALES_INVOICE, "reverse_depreciation_entry_made_after_disposal", do_nothing),
	("F7", SALES_INVOICE, "get_gl_entries_on_asset_disposal", use_invoice_date),
	("F7", SALES_INVOICE, "get_gl_entries_on_asset_regain", use_invoice_date),
	("F9", "erpnext_france.controllers.taxes", "recompute_ecopart_taxes", check_write_permission),
	*(
		("F9", "erpnext_france.regional.france.sepa_utils", name, only_for(*ACCOUNTS_ROLES))
		for name in (
			"add_invoice_to_sepa_bordereau",
			"add_invoices_to_sepa_bordereau_bulk",
			"reconcile_bank_transaction_to_sepa_line",
		)
	),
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
		only_for(*ACCOUNTS_ROLES),
	),
	(
		"F9",
		"erpnext_france.controllers.mark_gl_entry_as_exported",
		"mark_gl_entry_as_exported",
		only_for(*ACCOUNTS_ROLES),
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
		print(
			f"WARNING: erpnext_france fixes not applied, check e_invoicing/erpnext_france_fixes.py:\n{message}"
		)
		frappe.log_error(title="erpnext_france fixes not applied", message=message)

	# F10: the erpnext_france version has wrong opening balances and ignores user restrictions
	if frappe.db.get_value("Report", "General Ledger", "module") not in (None, "Accounts"):
		frappe.db.set_value("Report", "General Ledger", "module", "Accounts")
