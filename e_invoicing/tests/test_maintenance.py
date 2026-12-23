import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from e_invoicing import maintenance


class TestLeftoverRows(unittest.TestCase):
	def run_cleanup(self, existing=(), **kwargs):
		output = io.StringIO()
		with patch.object(maintenance, "frappe") as frappe, redirect_stdout(output):
			frappe.db.exists.side_effect = lambda doctype, name: name in existing
			frappe.get_all.side_effect = lambda table, filters, pluck: [f"{table}/{filters['parent']}"]
			maintenance.leftover_invoice_rows(["F-TEST-1", "F-TEST-2"], **kwargs)
		return frappe, output.getvalue()

	def test_lists_by_default(self):
		frappe, output = self.run_cleanup()
		frappe.db.delete.assert_not_called()
		self.assertEqual(output.count("would delete"), 4)

	def test_deletes_only_the_listed_rows(self):
		frappe, _output = self.run_cleanup(delete=1)
		self.assertEqual(frappe.db.delete.call_count, 4)
		for call in frappe.db.delete.call_args_list:
			table, filters = call.args
			self.assertIn(table, ("Sales Taxes and Charges", "Payment Schedule"))
			self.assertIn(filters["parent"], ("F-TEST-1", "F-TEST-2"))
			self.assertEqual(filters["parenttype"], "Sales Invoice")
			self.assertEqual(filters["name"], ("in", [f"{table}/{filters['parent']}"]))

	def test_existing_invoice_is_not_touched(self):
		frappe, _output = self.run_cleanup(existing=("F-TEST-1",), delete=1)
		parents = {call.args[1]["parent"] for call in frappe.db.delete.call_args_list}
		self.assertEqual(parents, {"F-TEST-2"})


class FakeFile(SimpleNamespace):
	"""Behaves like Frappe's File when is_private is set: moves the file, refuses to overwrite."""

	def save(self):
		file_name = self.file_url.rsplit("/", 1)[-1]
		target = self.site / "private" / "files" / file_name
		if self.fails or target.exists():
			raise FileExistsError(file_name)
		(self.site / "public" / "files" / file_name).rename(target)
		self.file_url = f"/private/files/{file_name}"
		self.record.update(file_url=self.file_url, is_private=1)


class TestProtectFacturxFiles(unittest.TestCase):
	def setUp(self):
		folder = tempfile.TemporaryDirectory()
		self.addCleanup(folder.cleanup)
		self.site = Path(folder.name)
		self.public = self.site / "public" / "files"
		self.private = self.site / "private" / "files"
		self.public.mkdir(parents=True)
		self.private.mkdir(parents=True)
		self.records = []
		self.fails = False

	def add(self, file_name, attached_to=None, on_disk=True):
		if on_disk:
			(self.public / file_name).write_text(f"public {file_name}")
		if attached_to:
			url = f"/files/{file_name}"
			self.records.append(
				{"name": f"id-{file_name}", "file_url": url, "is_private": 0, "invoice": attached_to}
			)

	def run_cleanup(self, **kwargs):
		def get_all(doctype, filters, fields=None, pluck=None):
			if pluck:
				return [r["file_url"] for r in self.records if r["invoice"] == filters["attached_to_name"]]
			return [SimpleNamespace(**r) for r in self.records if not r["is_private"]]

		def get_doc(doctype, name):
			record = next(r for r in self.records if r["name"] == name)
			return FakeFile(**record, site=self.site, record=record, fails=self.fails)

		output = io.StringIO()
		with patch.object(maintenance, "frappe") as frappe, redirect_stdout(output):
			frappe.get_site_path.side_effect = lambda *parts: str(self.site.joinpath(*parts))
			frappe.get_all.side_effect = get_all
			frappe.get_doc.side_effect = get_doc
			frappe.db.exists.side_effect = lambda doctype, filters: any(
				r["file_url"] == filters["file_url"] for r in self.records
			)
			maintenance.protect_facturx_files(**kwargs)
		return output.getvalue()

	def names(self, folder):
		return sorted(path.name for path in folder.iterdir())

	def test_lists_by_default(self):
		self.add("F-1_Factur-Xabc123.pdf", attached_to="F-1")
		self.add("F-1_Factur-X.pdf")
		output = self.run_cleanup()
		self.assertIn("would make private: F-1_Factur-Xabc123.pdf", output)
		self.assertIn("would delete copy: F-1_Factur-X.pdf", output)
		self.assertEqual(self.names(self.public), ["F-1_Factur-X.pdf", "F-1_Factur-Xabc123.pdf"])
		self.assertEqual(self.names(self.private), [])

	def test_moves_attached_files_and_deletes_copies(self):
		self.add("F-1_Factur-Xabc123.pdf", attached_to="F-1")
		self.add("F-1_Factur-X.pdf")
		self.add("logo.png")
		self.run_cleanup(apply=1)
		self.assertEqual(self.names(self.public), ["logo.png"])
		self.assertEqual(self.names(self.private), ["F-1_Factur-Xabc123.pdf"])

	def test_only_copy_of_an_invoice_is_kept(self):
		self.add("F-1_Factur-X.pdf")
		self.assertIn("PROBLEM F-1_Factur-X.pdf", self.run_cleanup(apply=1))
		self.assertEqual(self.names(self.public), ["F-1_Factur-X.pdf"])

	def test_copy_is_kept_when_the_attached_file_is_missing(self):
		self.add("F-1_Factur-Xabc123.pdf", attached_to="F-1", on_disk=False)
		self.add("F-1_Factur-X.pdf")
		self.assertEqual(self.run_cleanup(apply=1).count("PROBLEM"), 2)
		self.assertEqual(self.names(self.public), ["F-1_Factur-X.pdf"])

	def test_name_clash_keeps_both_files(self):
		self.add("F-1_Factur-X.pdf", attached_to="F-1")
		(self.private / "F-1_Factur-X.pdf").write_text("other")
		self.run_cleanup(apply=1)
		self.assertEqual(self.names(self.public), [])
		self.assertEqual((self.private / "F-1_Factur-X.pdf").read_text(), "other")
		self.assertEqual((self.private / "F-1_Factur-X-1.pdf").read_text(), "public F-1_Factur-X.pdf")

	def test_failed_move_restores_the_name(self):
		self.fails = True
		self.add("F-1_Factur-X.pdf", attached_to="F-1")
		(self.private / "F-1_Factur-X.pdf").write_text("other")
		self.assertIn("PROBLEM", self.run_cleanup(apply=1))
		self.assertEqual(self.names(self.public), ["F-1_Factur-X.pdf"])
