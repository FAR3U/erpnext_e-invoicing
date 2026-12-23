"""These tests run the real erpnext_france functions, after the fixes are applied to them."""

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from erpnext_france.controllers import down_payment_invoice, sales_order
from erpnext_france.erpnext_france.overrides.doctype import sales_invoice_down_payment

from e_invoicing import erpnext_france_fixes as fixes


class FakeInvoice(SimpleNamespace):
	def get(self, key, default=None):
		return getattr(self, key, default)

	def precision(self, fieldname):
		return 2


def make_invoice(**kwargs):
	values = {
		"is_down_payment_invoice": 0,
		"rounded_total": 1000.0,
		"outstanding_amount": 0.0,
		"conversion_rate": 1.0,
		"payments": [],
		"advances": [],
		"set_status": MagicMock(),
		"save": MagicMock(),
	}
	values.update(kwargs)
	return FakeInvoice(**values)


class TestErpnextFranceFixes(unittest.TestCase):
	def setUp(self):
		self.missing = fixes.apply_fixes()

	def test_every_fix_finds_its_target(self):
		self.assertEqual(self.missing, [])

	def test_applying_twice_does_not_wrap_twice(self):
		before = down_payment_invoice.set_paid_amount_of_linked_invoice
		fixes.apply_fixes()
		self.assertIs(down_payment_invoice.set_paid_amount_of_linked_invoice, before)

	def submit_payment(self, invoice, paid_amount, is_final_invoice):
		payment = SimpleNamespace(
			get=lambda key, default=None: [
				SimpleNamespace(
					reference_doctype="Sales Invoice",
					reference_name="SINV-1",
					get=lambda k, d=None: {
						"reference_doctype": "Sales Invoice",
						"reference_name": "SINV-1",
					}.get(k, d),
				)
			],
			paid_amount=paid_amount,
		)
		with (
			patch.object(down_payment_invoice, "frappe") as upstream_frappe,
			patch.object(fixes, "frappe") as our_frappe,
		):
			upstream_frappe.get_cached_doc.return_value = invoice
			our_frappe.db.exists.return_value = "row" if is_final_invoice else None
			down_payment_invoice.set_paid_amount_of_linked_invoice(payment, "on_submit")

	def test_second_partial_payment_keeps_ledger_outstanding(self):
		# 400 then 600 on 1000: the payment ledger has already set the outstanding amount to 0
		invoice = make_invoice(outstanding_amount=0.0)
		self.submit_payment(invoice, 600.0, is_final_invoice=False)
		self.assertEqual(invoice.outstanding_amount, 0.0)
		invoice.save.assert_not_called()

	def test_payment_for_several_invoices_keeps_ledger_outstanding(self):
		invoice = make_invoice(outstanding_amount=0.0)
		self.submit_payment(invoice, 3000.0, is_final_invoice=False)
		self.assertEqual(invoice.outstanding_amount, 0.0)

	def test_final_invoice_of_a_down_payment_is_unchanged(self):
		advance = SimpleNamespace(reference_type="Payment Entry", advance_amount=300.0, is_down_payment=1)
		invoice = make_invoice(outstanding_amount=700.0, advances=[advance])
		self.submit_payment(invoice, 700.0, is_final_invoice=True)
		self.assertEqual(invoice.outstanding_amount, 0.0)
		invoice.save.assert_called_once()

	def test_payment_without_reference_is_accepted(self):
		payment = SimpleNamespace(get=lambda key, default=None: [], paid_amount=10.0)
		down_payment_invoice.set_paid_amount_of_linked_invoice(payment, "on_submit")

	def test_submit_no_longer_renames_and_commits(self):
		self.assertIs(
			sales_invoice_down_payment.rename_temporarily_named_docs, fixes.skip_rename_during_submit
		)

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
		get_asset = sales_invoice_down_payment.SalesInvoiceDownPayment.get_asset
		with patch.object(fixes, "frappe") as frappe:
			get_asset(None, SimpleNamespace(asset="ASSET-1"))
			frappe.get_doc.assert_called_once_with("Asset", "ASSET-1")

	def sell(self, **values):
		"""Submit an invoice, and return the steps in the order in which they ran."""
		steps = []

		class SalesInvoice(SimpleNamespace):
			def get_asset(self, item):
				return "upstream"

			def process_asset_depreciation(self):
				steps.append("depreciation")

			def on_submit(self):
				steps.append("entries")

		fixes.sell_assets_like_erpnext(SalesInvoice)
		invoice = SalesInvoice(**{"is_pos": 0, "is_return": 0, **values})
		self.assertEqual(invoice.get_asset(None), "upstream")
		invoice.on_submit()
		return steps

	def test_a_sold_asset_is_depreciated_before_the_entries(self):
		self.assertEqual(self.sell(), ["depreciation", "entries"])
		# ERPNext's own on_submit does it for these
		self.assertEqual(self.sell(is_return=1), ["entries"])
		self.assertEqual(self.sell(is_pos=1), ["entries"])

	def test_nothing_is_added_once_erpnext_france_does_it(self):
		class SalesInvoice:
			def on_submit(self):
				self.process_asset_depreciation()

		original = SalesInvoice.on_submit
		self.assertIs(fixes.sell_assets_like_erpnext(SalesInvoice).on_submit, original)

	def test_entries_of_a_sold_asset_have_the_date_of_the_invoice(self):
		original = MagicMock(__name__="get_gl_entries_on_asset_disposal")
		with patch.object(fixes, "frappe") as frappe:
			frappe.db.get_value.return_value = "2027-03-31"
			fixes.use_invoice_date(original)("A", 100, None, "Sales Invoice", "F-1")
		original.assert_called_once_with("A", 100, None, "Sales Invoice", "F-1", "2027-03-31")

	def test_migrate_no_longer_resets_settings(self):
		from erpnext_france import setup

		with patch.object(setup, "set_default_stock_settings") as reset:
			setup.setup_migrate()
			reset.assert_not_called()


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


class TestDueDates(unittest.TestCase):
	def details(self, before_invoice):
		original = MagicMock(return_value="erpnext_france")
		fixed = fixes.use_erpnext_due_dates(original)
		with (
			patch("frappe.get_cached_doc", return_value={"payment_terms_before_invoice": before_invoice}),
			patch("erpnext.controllers.accounts_controller.get_payment_term_details", return_value="erpnext"),
		):
			return fixed("30 jours", posting_date="2026-12-23", bill_date="2026-12-20")

	def test_ordinary_term_uses_erpnext(self):
		self.assertEqual(self.details(before_invoice=0), "erpnext")

	def test_term_before_invoice_is_unchanged(self):
		self.assertEqual(self.details(before_invoice=1), "erpnext_france")


class TestUpstreamChanges(unittest.TestCase):
	def test_missing_function_is_reported_and_does_not_block(self):
		broken = ("X", "erpnext_france.controllers.sales_order", "no_longer_there", lambda original: original)
		with patch.object(fixes, "FIXES", (broken,)), patch.object(fixes, "_missing", None):
			self.assertEqual(
				fixes.apply_fixes(), ["X: erpnext_france.controllers.sales_order.no_longer_there"]
			)
