"""One-off cleanups, run by hand on the server with `bench execute`. Back up the site first.

Both functions only list what they would do, unless called with `delete` or `apply` set to 1. They
print problems instead of raising, because `bench execute` runs a function again when it fails.

	bench --site ERP execute e_invoicing.maintenance.leftover_invoice_rows
	bench --site ERP execute e_invoicing.maintenance.leftover_invoice_rows --kwargs "{'delete': 1}"
	bench --site ERP execute e_invoicing.maintenance.protect_facturx_files
	bench --site ERP execute e_invoicing.maintenance.protect_facturx_files --kwargs "{'apply': 1}"
"""

import re
from pathlib import Path

import frappe
from frappe.utils import cint

# Invoices removed in January 2026 without their child rows (D1 in Thoughts/REVIEW.md)
LEFTOVER_INVOICES = ("F-TEST-1", "F-TEST-2")
LEFTOVER_TABLES = ("Sales Taxes and Charges", "Payment Schedule")

# <invoice>_Factur-X.pdf, or with the 6-character suffix added by Frappe
FACTURX_FILE = re.compile(r"(?P<invoice>F-.+)_Factur-X(?:[0-9a-f]{6})?\.pdf")


def leftover_invoice_rows(delete=0):
	"""List, or delete, the child rows left by LEFTOVER_INVOICES. Skip an invoice that exists."""
	for invoice in LEFTOVER_INVOICES:
		if frappe.db.exists("Sales Invoice", invoice):
			print(f"{invoice}: this invoice exists, nothing touched. Check its taxes and payment schedule.")
			continue

		for table in LEFTOVER_TABLES:
			filters = {"parent": invoice, "parenttype": "Sales Invoice"}
			rows = frappe.get_all(table, filters=filters, pluck="name")
			if not rows:
				print(f"{invoice}: no leftover row in {table}")
				continue
			if cint(delete):
				frappe.db.delete(table, {**filters, "name": ("in", rows)})
			print(f"{invoice}: {'deleted' if cint(delete) else 'would delete'} {table} {', '.join(rows)}")

	if not cint(delete):
		print("Nothing was changed. Run again with --kwargs \"{'delete': 1}\" to delete.")


def protect_facturx_files(apply=0):
	"""List, or make private, the public Factur-X PDFs, and delete their unattached public copies."""
	apply = cint(apply)
	public = Path(frappe.get_site_path("public", "files"))

	files = frappe.get_all(
		"File",
		filters={"attached_to_doctype": "Sales Invoice", "is_private": 0, "file_url": ("like", "/files/%")},
		fields=["name", "file_url"],
	)
	for file in files:
		file_name = file.file_url.rsplit("/", 1)[-1]
		if not FACTURX_FILE.fullmatch(file_name):
			continue
		if not (public / file_name).is_file():
			print(f"PROBLEM {file_name}: attached but missing from public/files, left as is")
		elif apply:
			make_private(file.name, file_name)
		else:
			print(f"would make private: {file_name}")

	for path in sorted(public.glob("F-*_Factur-X*.pdf")):
		match = FACTURX_FILE.fullmatch(path.name)
		if not match or frappe.db.exists("File", {"file_url": f"/files/{path.name}"}):
			continue
		if not has_attached_pdf(match["invoice"]):
			print(f"PROBLEM {path.name}: not attached, but its invoice has no other PDF, left as is")
		elif apply:
			path.unlink()
			print(f"deleted copy: {path.name}")
		else:
			print(f"would delete copy: {path.name}")

	if not apply:
		print("Nothing was changed. Run again with --kwargs \"{'apply': 1}\" to apply.")


def make_private(name, file_name):
	"""Move one file to private/files through its File document, which updates its URL."""
	doc = frappe.get_doc("File", name)
	if cint(doc.is_private):
		# already updated by Frappe along with another File that has the same content
		return

	public = Path(frappe.get_site_path("public", "files"))
	private = Path(frappe.get_site_path("private", "files"))
	source = public / file_name
	renamed = None
	try:
		if (private / file_name).exists():
			# Frappe refuses to overwrite: keep both files, under different names
			renamed = free_name(file_name, public, private)
			source.rename(public / renamed)
			doc.file_url = f"/files/{renamed}"
			doc.file_name = renamed
		doc.is_private = 1
		doc.save()
		# commit each move, so that files and database stay in step if a later one fails
		frappe.db.commit()
	except Exception as e:
		frappe.db.rollback()
		if renamed and (public / renamed).exists():
			(public / renamed).rename(source)
		print(f"PROBLEM {file_name}: not moved ({e})")
	else:
		print(f"made private: {file_name}{f' as {renamed}' if renamed else ''}")


def free_name(file_name, *folders):
	"""Return a name based on `file_name` that is not used in any of the folders."""
	stem = file_name[: -len(".pdf")]
	number = 1
	while any((folder / f"{stem}-{number}.pdf").exists() for folder in folders):
		number += 1
	return f"{stem}-{number}.pdf"


def has_attached_pdf(invoice):
	"""Whether the invoice has an attached Factur-X PDF that is really on disk."""
	urls = frappe.get_all(
		"File",
		filters={"attached_to_doctype": "Sales Invoice", "attached_to_name": invoice},
		pluck="file_url",
	)
	for url in urls:
		url = url or ""
		folder = "private" if url.startswith("/private/files/") else "public"
		file_name = url.rsplit("/", 1)[-1]
		if "_Factur-X" in file_name and Path(frappe.get_site_path(folder, "files", file_name)).is_file():
			return True
	return False
