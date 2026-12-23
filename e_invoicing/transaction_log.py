"""Make the entries of the Transaction Log verifiable, and verify them.

erpnext_france hashes the data of a document, then Frappe cleans its HTML before storing it, so the
stored data no longer matches its hash. New entries are now cleaned before they are hashed, and carry
CHECKSUM_VERSION. Existing entries are never changed: they are reported as not verifiable.
"""

import functools
import hashlib

import frappe
from frappe.utils import cint, format_datetime

CHECKSUM_VERSION = "v1.1.0"


def clean_until_stable(value):
	"""Clean the HTML as Frappe does on insert, until cleaning it again changes nothing."""
	from frappe.utils.html_utils import sanitize_html

	for _attempt in range(10):
		cleaned = sanitize_html(value)
		if cleaned == value:
			return value
		value = cleaned

	frappe.throw("Transaction Log: the data could not be cleaned, so it could not be verified later.")


def hash_stored_data(transaction_log):
	"""Clean the data before it is hashed. `transaction_log` is the erpnext_france class."""
	original = transaction_log.before_insert

	@functools.wraps(original)
	def before_insert(self):
		self.data = clean_until_stable(self.data)
		original(self)
		self.checksum_version = CHECKSUM_VERSION

	transaction_log.before_insert = before_insert
	return transaction_log


def log_cancellation(doc, method=None):
	"""Add an entry when an invoice or a payment is cancelled. erpnext_france only logs submissions."""
	from erpnext_france.utils.transaction_log import create_transaction_log

	from e_invoicing.erpnext_france_fixes import apply_fixes

	apply_fixes()
	create_transaction_log(doc, method)


def sha256(*parts):
	return hashlib.sha256("".join(str(part) for part in parts).encode("utf-8")).hexdigest()


def check_logs(logs, last_index=None):
	"""Return a list of (log, status), in order. `last_index` is the last number that was assigned."""
	logs = sorted(logs, key=lambda log: cint(log.row_index))
	result = []
	previous = None

	for log in logs:
		index = cint(log.row_index)
		data_is_valid = sha256(log.row_index, log.timestamp, log.data) == log.transaction_hash
		chain_is_valid = sha256(log.transaction_hash, log.previous_hash) == log.chaining_hash

		if previous is None:
			linked = index == 1
		else:
			linked = index == cint(previous.row_index) + 1 and log.previous_hash == previous.chaining_hash

		if not chain_is_valid:
			status = "False: hash"
		elif not linked:
			status = "False: previous entry missing or different"
		elif not data_is_valid:
			if log.checksum_version == CHECKSUM_VERSION:
				status = "False: data"
			else:
				status = f"Chain correct, data not verifiable before {CHECKSUM_VERSION}"
		else:
			status = "True"

		result.append((log, status))
		previous = log

	if result and last_index and cint(result[-1][0].row_index) < cint(last_index):
		result[-1] = (result[-1][0], f"False: entries after this one are missing, up to {last_index}")

	return result


def verify():
	"""Verify the whole log. Run with: bench --site <site> execute e_invoicing.transaction_log.verify"""
	logs = frappe.get_all("Transaction Log", fields=["*"], limit_page_length=0)
	last = frappe.db.sql("select `current` from `tabSeries` where `name` = 'TRANSACTLOG'")
	checked = check_logs(logs, last[0][0] if last else None)
	return [
		{"row": log.row_index, "document": f"{log.reference_doctype} {log.document_name}", "status": status}
		for log, status in checked
	]


def get_report_data(original):
	"""Replace the data of the Transaction Log Report, which never checked the data itself."""

	@functools.wraps(original)
	def get_data(filters=None):
		logs = frappe.get_all("Transaction Log", fields=["*"], limit_page_length=0)
		last = frappe.db.sql("select `current` from `tabSeries` where `name` = 'TRANSACTLOG'")
		return [
			[
				status,
				frappe._(log.reference_doctype),
				log.document_name,
				log.owner,
				log.modified_by,
				format_datetime(log.timestamp, "YYYYMMDDHHmmss"),
			]
			for log, status in reversed(check_logs(logs, last[0][0] if last else None))
		]

	return get_data
