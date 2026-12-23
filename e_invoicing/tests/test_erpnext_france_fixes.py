"""These tests run the real erpnext_france functions, after the fixes are applied to them."""

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from erpnext_france.controllers import sales_order
from erpnext_france.erpnext_france.overrides.doctype import sales_invoice_france

from e_invoicing import erpnext_france_fixes as fixes


class TestErpnextFranceFixes(unittest.TestCase):
	def setUp(self):
		self.missing = fixes.apply_fixes()

	def test_every_fix_finds_its_target(self):
		self.assertEqual(self.missing, [])

	def test_applying_twice_does_not_wrap_twice(self):
		before = sales_order.verify_sales_orders_terms
		fixes.apply_fixes()
		self.assertIs(sales_order.verify_sales_orders_terms, before)

	def verify_terms(self, order, get_all):
		# verify_sales_orders_terms has its own copy of the globals: patch the real frappe
		with (
			patch("frappe.get_all", side_effect=get_all),
			patch("frappe.get_list", side_effect=PermissionError),
			patch("frappe.throw", side_effect=ValueError),
		):
			sales_order.verify_sales_orders_terms(order, "before_update_after_submit")

	def test_user_without_payment_access_can_edit_order(self):
		order = MagicMock()
		order.get_doc_before_save.return_value = SimpleNamespace(name="SO-1", payment_schedule=[])
		self.verify_terms(order, lambda *args, **kwargs: [])

	def test_term_already_paid_cannot_be_deleted(self):
		term = SimpleNamespace(name="row-1", payment_term="30%")
		order = MagicMock(payment_schedule=[])
		order.get_doc_before_save.return_value = SimpleNamespace(name="SO-1", payment_schedule=[term])

		def get_all(doctype, *args, **kwargs):
			if doctype == "Payment Entry Reference":
				return [SimpleNamespace(parent="PAY-1", payment_term="30%")]
			return [SimpleNamespace(name="PAY-1")]

		with self.assertRaises(ValueError):
			self.verify_terms(order, get_all)

	def test_invoice_with_an_asset_can_be_submitted(self):
		get_asset = sales_invoice_france.SalesInvoiceFrance.get_asset
		with patch.object(fixes, "frappe") as frappe:
			get_asset(None, SimpleNamespace(asset="ASSET-1"))
			frappe.get_doc.assert_called_once_with("Asset", "ASSET-1")

	def test_get_asset_from_upstream_is_kept(self):
		class SalesInvoice:
			def get_asset(self, item):
				return "upstream"

			def set_asset_status(self, asset):
				pass

		self.assertEqual(fixes.repair_asset_sale(SalesInvoice)().get_asset(None), "upstream")

	def test_only_a_sold_asset_keeps_its_disposal_date(self):
		class SalesInvoice:
			def __init__(self, is_return, docstatus):
				self.is_return, self.docstatus = is_return, docstatus

			def get_disposal_date(self):
				return "2027-03-31"

			def set_asset_status(self, asset):
				asset.status_set = True

		fixes.repair_asset_sale(SalesInvoice)
		for is_return, docstatus, date in (
			(0, 1, "2027-03-31"),
			(0, 2, None),
			(1, 1, None),
			(1, 2, "2027-03-31"),
		):
			asset = MagicMock()
			SalesInvoice(is_return, docstatus).set_asset_status(asset)
			asset.db_set.assert_called_once_with("disposal_date", date)
			self.assertIs(asset.status_set, True)

	def test_a_sold_asset_is_not_depreciated_again(self):
		# The call of erpnext_france lacks an argument that ERPNext now requires
		self.assertIsNone(sales_invoice_france.depreciate_asset("ASSET", "2027-03-31"))

	def test_entries_of_a_sold_asset_have_the_date_of_the_invoice(self):
		original = MagicMock(__name__="get_gl_entries_on_asset_disposal")
		with patch.object(fixes, "frappe") as frappe:
			frappe.db.get_value.return_value = "2027-03-31"
			fixes.use_invoice_date(original)("A", 100, None, "Sales Invoice", "F-1")
		original.assert_called_once_with("A", 100, None, "Sales Invoice", "F-1", "2027-03-31")


class TestPermissions(unittest.TestCase):
	def test_restricted_method_checks_the_role_first(self):
		original = MagicMock(__name__="export_data", return_value="data")
		restricted = fixes.only_for("Accounts Manager")(original)
		with patch.object(fixes, "frappe") as frappe:
			self.assertEqual(restricted(company="X"), "data")
			original.assert_called_once_with(company="X")
			frappe.only_for.side_effect = PermissionError
			with self.assertRaises(PermissionError):
				restricted(company="X")
			original.assert_called_once()

	def test_payments_are_listed_only_for_a_readable_document(self):
		original = MagicMock(__name__="payment_entry_ref")
		with patch.object(fixes, "frappe") as frappe:
			frappe.whitelist = lambda: lambda function: function
			listed = fixes.check_reference_permission(original)
			frappe.has_permission.side_effect = PermissionError
			with self.assertRaises(PermissionError):
				listed("Sales Order", "SO-1")
			original.assert_not_called()


class TestUpstreamChanges(unittest.TestCase):
	def test_missing_function_is_reported_and_does_not_block(self):
		broken = ("X", "erpnext_france.controllers.sales_order", "no_longer_there", lambda original: original)
		with patch.object(fixes, "FIXES", (broken,)), patch.object(fixes, "_missing", None):
			self.assertEqual(
				fixes.apply_fixes(), ["X: erpnext_france.controllers.sales_order.no_longer_there"]
			)

	def test_a_document_is_recalculated_only_with_the_right_to_change_it(self):
		original = MagicMock(__name__="recompute_ecopart_taxes")
		with patch.object(fixes, "frappe") as frappe:
			frappe.whitelist = lambda: lambda function: function
			recompute = fixes.check_write_permission(original)
			recompute("Q-1")
			original.assert_called_once_with("Q-1", "Quotation")
			frappe.has_permission.side_effect = PermissionError
			with self.assertRaises(PermissionError):
				recompute("Q-1")
			original.assert_called_once()
