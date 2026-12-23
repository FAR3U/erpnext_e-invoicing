"""Optional default due date of sales invoices, and due dates that follow the terms and the date of a draft."""

import frappe
from erpnext.accounts.party import get_payment_terms_template
from erpnext.controllers.accounts_controller import get_discount_date, get_due_date
from erpnext_france.controllers.party import compute_france_due_date, get_payment_terms
from frappe.utils import add_days, cint, flt, getdate


def get_default_credit_days():
	"""Return the days given to an invoice without payment terms. 0 leaves the due date to ERPNext."""
	return cint(frappe.db.get_single_value("Factur-X Settings", "default_credit_days"))


def before_validate(doc, method=None):
	"""Set the due dates before ERPNext copies the latest one of the payment schedule to the invoice."""
	if doc.get("is_return") or doc.get("is_pos") or doc.get("is_paid") or doc.get("is_opening") == "Yes":
		return

	if doc.is_new():
		if doc.doctype == "Sales Invoice":
			set_default_due_date(doc)
	else:
		update_due_dates(doc)


def set_default_due_date(doc):
	"""Give a new sales invoice without payment terms the default days, unless a due date was chosen."""
	credit_days = get_default_credit_days()
	if not credit_days:
		return
	if doc.get("is_down_payment_invoice") or doc.get("amended_from") or not doc.get("customer"):
		return
	if frappe.flags.in_import and doc.get("due_date"):
		return

	posting_date = get_posting_date(doc)
	# A form opened before midnight still holds the date of the day before
	immediate = {posting_date, getdate(doc.get("posting_date"))}
	rows = doc.get("payment_schedule") or []
	if len(rows) > 1 or any(row.get("payment_term") for row in rows):
		return
	if any(date and getdate(date) not in immediate for date in [doc.get("due_date"), *_due_dates(rows)]):
		return
	if _has_payment_terms(doc):
		return

	doc.due_date = add_days(posting_date, credit_days)
	for row in rows:
		row.due_date = doc.due_date


def update_due_dates(doc):
	"""Recalculate the due dates of a draft when its terms or date changed.

	ERPNext only does this in the browser: on the server it keeps any payment schedule that has rows.
	Dates that do not match the terms were chosen by hand, and are kept.
	"""
	previous = doc.get_doc_before_save()
	rows = doc.get("payment_schedule") or []
	# With this flag the schedule comes from the order, not from the template
	if (
		not previous
		or previous.docstatus != 0
		or not rows
		or doc.get("ignore_default_payment_terms_template")
	):
		return

	template = doc.get("payment_terms_template") or None
	template_changed = template != (previous.get("payment_terms_template") or None)
	if template_changed and not template:
		# Terms are removed to set the dates by hand
		return

	posting_date = get_posting_date(doc)
	new = _dates(doc, posting_date)
	if template_changed and _signature(rows) == _signature(previous.get("payment_schedule") or []):
		_rebuild_schedule(doc, template, posting_date)
		return

	old = _dates(previous, getdate(previous.posting_date))
	# The browser calculates with the date in the form, which ERPNext may replace with today's date
	in_form = _dates(doc, getdate(doc.get("posting_date")))
	if new == old == in_form:
		return

	if all(row.get("due_date_based_on") or row.get("custom_due_date_based_on_france") for row in rows):
		if any(_follows_terms(rows, dates) for dates in (old, in_form)):
			_move_rows(doc, rows, new)
	elif len(rows) == 1 and not template and not rows[0].get("payment_term"):
		_move_single_date(doc, previous, old, in_form, new)


def get_posting_date(doc):
	"""Return the posting date the invoice will have: ERPNext uses today unless the user can edit it."""
	amended = doc.doctype == "Sales Invoice" and doc.is_new() and doc.get("amended_from")
	if doc.get("set_posting_time") or amended or frappe.flags.in_import:
		return getdate(doc.get("posting_date"))
	return getdate()


def _has_payment_terms(doc):
	if doc.get("payment_terms_template") or get_payment_terms_template(doc.customer, "Customer", doc.company):
		return True
	return any(item.get("sales_order") for item in doc.get("items") or []) and bool(
		cint(frappe.db.get_single_value("Accounts Settings", "automatically_fetch_payment_terms"))
	)


def _dates(doc, posting_date):
	"""Return the date the terms start from, then the earliest due date ERPNext accepts."""
	return getdate(doc.get("bill_date") or posting_date), posting_date


def _due_dates(rows):
	return [row.get("due_date") for row in rows]


def _signature(rows):
	return [
		(
			row.get("payment_term") or None,
			getdate(row.due_date) if row.get("due_date") else None,
			flt(row.get("invoice_portion"), 6),
		)
		for row in rows
	]


def _row_due_date(row, dates):
	start, earliest = dates
	# "End of the month" and the like exist only in erpnext_france
	due_date = compute_france_due_date(
		row.get("custom_due_date_based_on_france"),
		start,
		row.get("credit_days"),
		row.get("custom_end_of_month_day"),
	)
	return max(getdate(due_date or get_due_date(row, start)), earliest)


def _follows_terms(rows, dates):
	return all(row.get("due_date") and getdate(row.due_date) == _row_due_date(row, dates) for row in rows)


def _move_rows(doc, rows, dates):
	due_dates = [_row_due_date(row, dates) for row in rows]
	# ERPNext refuses two rows with the same date, which a late supplier bill can cause
	if len(set(due_dates)) < len(due_dates):
		return
	for index, row in enumerate(rows):
		row.due_date = due_dates[index]
		if row.get("discount_validity_based_on") and row.get("discount_date"):
			row.discount_date = get_discount_date(row, dates[0])
	doc.due_date = max(due_dates)


def _rebuild_schedule(doc, template, posting_date):
	# ERPNext calculates the amounts again from the portions, after the totals
	schedule = get_payment_terms(
		template,
		posting_date,
		doc.get("rounded_total") or doc.get("grand_total"),
		doc.get("base_rounded_total") or doc.get("base_grand_total"),
		getdate(doc.bill_date) if doc.get("bill_date") else None,
	)
	due_dates = [getdate(term.due_date) for term in schedule or [] if term.due_date]
	if not due_dates or len(set(due_dates)) < len(schedule):
		return
	doc.set("payment_schedule", [])
	for term in schedule:
		doc.append("payment_schedule", term)
	doc.due_date = max(due_dates)


def _move_single_date(doc, previous, old, in_form, new):
	"""Without terms, keep an immediate or a default due date the same after a change of date."""
	row = doc.payment_schedule[0]
	if not row.get("due_date") or not previous.get("due_date"):
		return

	current = getdate(row.due_date)
	# After a change of date, the browser makes the invoice due immediately
	if current not in (getdate(previous.due_date), max(in_form)):
		return

	for days in (0, get_default_credit_days()) if doc.doctype == "Sales Invoice" else (0,):
		if getdate(previous.due_date) == add_days(max(old), days):
			row.due_date = doc.due_date = add_days(max(new), days)
			return
