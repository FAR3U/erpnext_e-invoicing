"""Tests of the sending to Pennylane, with a simulated Pennylane. They need no database and no network."""

import unittest
from contextlib import nullcontext
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import frappe

from e_invoicing import pennylane
from e_invoicing.pennylane import CHECKING, ERROR, IMPORTING, INVALID, SENDING

NOW = datetime(2026, 12, 23, 15, 0)
ACCOUNT = {"id": 7, "name": "Test & Fils", "reg_no": "123456789"}


class Doc(frappe._dict):
	def db_set(self, values, **kwargs):
		self.update(values)

	def add_comment(self, kind, text):
		self.comments.append(text)


class FakePennylane:
	"""Keeps the calls, and answers like the documented API."""

	def __init__(self):
		self.calls = []
		self.account = dict(ACCOUNT)
		self.invoices = {}
		self.import_error = self.send_error = None

	def get_account(self):
		return self.account

	def find_invoice(self, number):
		return next((row for row in self.invoices.values() if row["invoice_number"] == number), None)

	def get_invoice(self, pennylane_id):
		if pennylane_id not in self.invoices:
			raise pennylane.PennylaneError("Not Found", 404)
		return self.invoices[pennylane_id]

	def import_invoice(self, file_name, content):
		self.calls.append("import")
		if self.import_error:
			raise self.import_error
		self.add("42")
		return 42

	def send_invoice(self, pennylane_id):
		self.calls.append("send")
		if self.send_error:
			raise self.send_error

	def add(self, pennylane_id, **values):
		self.invoices[pennylane_id] = {
			"id": int(pennylane_id),
			"invoice_number": "F-1",
			"currency_amount": "1200.0",
			"factur_x": True,
			"schematron_validation_status": "pending",
			"e_invoicing": None,
			**values,
		}


class PennylaneTestCase(unittest.TestCase):
	def setUp(self):
		self.client = FakePennylane()
		self.doc = Doc(name="F-1", company="Test & Fils", docstatus=1, grand_total=1200.0, comments=[])
		self.db = MagicMock()
		self.db.get_value.return_value = "12345678900012"
		self.build = MagicMock(return_value=b"pdf")
		for target, name, value in (
			(pennylane.frappe, "db", self.db),
			(pennylane, "get_client", lambda: self.client),
			(pennylane, "get_problems", lambda doc: []),
			(pennylane, "now_datetime", lambda: NOW),
			(pennylane, "get_datetime", lambda value: value),
			(pennylane, "add_to_date", lambda value, minutes: value + timedelta(minutes=minutes)),
			(pennylane, "lock", lambda name: nullcontext()),
			(pennylane, "reload_invoice", lambda name: self.doc),
			(pennylane.utils, "build_factur_x_pdf", self.build),
			(pennylane.utils, "save_factur_x_pdf", lambda doc, content: frappe._dict(file_name="F-1.pdf")),
		):
			patcher = patch.object(target, name, value)
			patcher.start()
			self.addCleanup(patcher.stop)


class TestSending(PennylaneTestCase):
	def test_import_then_check_then_send(self):
		pennylane.start(self.doc)
		self.assertEqual(self.client.calls, ["import"])
		self.assertEqual((self.doc.custom_pennylane_id, self.doc.custom_pennylane_status), ("42", CHECKING))

		self.assertFalse(pennylane.advance(self.doc, self.client))
		self.assertEqual(self.client.calls, ["import"])

		self.client.invoices["42"]["schematron_validation_status"] = "valid"
		self.assertTrue(pennylane.advance(self.doc, self.client))
		self.assertEqual(self.client.calls, ["import", "send"])
		self.assertEqual(self.doc.custom_pennylane_status, SENDING)

		# The platform may take a while to answer: never send twice
		self.assertTrue(pennylane.advance(self.doc, self.client))
		self.assertEqual(self.client.calls, ["import", "send"])
		with self.assertRaises(pennylane.PennylaneError):
			pennylane.start(self.doc)

		self.client.invoices["42"]["e_invoicing"] = {"status": "refused", "reason": "Doublon"}
		pennylane.advance(self.doc, self.client)
		self.assertEqual(self.doc.custom_pennylane_status, "Refusée par le client")
		self.assertEqual(self.doc.custom_pennylane_message, "Doublon")

	def test_invalid_file_is_not_sent(self):
		pennylane.start(self.doc)
		self.client.invoices["42"]["schematron_validation_status"] = "invalid"
		self.assertTrue(pennylane.advance(self.doc, self.client))
		self.assertEqual(self.client.calls, ["import"])
		self.assertEqual(self.doc.custom_pennylane_status, INVALID)

		# It must be deleted in Pennylane before a new import
		with self.assertRaises(pennylane.PennylaneError):
			pennylane.start(self.doc)
		self.client.invoices.clear()
		pennylane.start(self.doc)
		self.assertEqual(self.client.calls, ["import", "import"])

	def test_other_total_or_number_is_not_sent(self):
		for values in ({"currency_amount": "1000.0"}, {"invoice_number": "F-2"}, {"currency_amount": None}):
			self.client.add("42", schematron_validation_status="valid", **values)
			self.doc.update(custom_pennylane_id="42", custom_pennylane_status=CHECKING)
			self.assertTrue(pennylane.advance(self.doc, self.client))
			self.assertEqual(self.doc.custom_pennylane_status, ERROR)
		self.assertEqual(self.client.calls, [])

	def test_credit_note_amount_may_have_either_sign(self):
		self.doc.grand_total = -1200.0
		for amount in ("1200.00", "-1200.00"):
			self.assertTrue(
				pennylane.matches(self.doc, {"invoice_number": "F-1", "currency_amount": amount})
			)

	def test_not_ready_is_tried_again_and_a_refusal_is_kept(self):
		self.client.add("42", schematron_validation_status="valid")
		self.doc.update(custom_pennylane_id="42", custom_pennylane_status=CHECKING)
		self.client.send_error = pennylane.PennylaneError("not ready", 409)
		self.assertFalse(pennylane.advance(self.doc, self.client))
		self.assertEqual(self.doc.custom_pennylane_status, CHECKING)

		self.client.send_error = pennylane.PennylaneError("BR-FR-12", 422)
		self.assertTrue(pennylane.advance(self.doc, self.client))
		self.assertEqual(self.doc.custom_pennylane_status, ERROR)
		self.assertEqual(self.doc.custom_pennylane_message, "BR-FR-12")


class TestImport(PennylaneTestCase):
	def test_lost_answer_does_not_import_twice(self):
		self.client.import_error = pennylane.PennylaneUnavailable("timeout")
		with self.assertRaises(pennylane.PennylaneUnavailable):
			pennylane.start(self.doc)
		self.assertEqual(self.doc.custom_pennylane_status, IMPORTING)

		# Pennylane may still be reading the file
		with self.assertRaises(pennylane.PennylaneError):
			pennylane.start(self.doc)
		self.assertEqual(self.client.calls, ["import"])

		# It had worked: the invoice is found
		self.client.add("42")
		pennylane.start(self.doc)
		self.assertEqual(self.client.calls, ["import"])
		self.assertEqual((self.doc.custom_pennylane_id, self.doc.custom_pennylane_status), ("42", CHECKING))

	def test_lost_answer_can_be_tried_again_later(self):
		self.doc.update(
			custom_pennylane_status=IMPORTING,
			custom_pennylane_company="7",
			custom_pennylane_sent_on=NOW - timedelta(minutes=6),
		)
		pennylane.start(self.doc)
		self.assertEqual(self.client.calls, ["import"])

	def test_another_invoice_with_the_same_number_stops(self):
		self.client.add("9", currency_amount="50.0")
		with self.assertRaises(pennylane.PennylaneError):
			pennylane.start(self.doc)
		self.assertEqual(self.client.calls, [])

	def test_after_a_test_account_the_invoice_can_be_sent_for_real(self):
		self.client.account = {"id": 1, "name": "Test", "reg_no": "sandbox-1"}
		pennylane.start(self.doc)
		self.assertEqual(self.doc.custom_pennylane_test, 1)
		self.assertFalse(pennylane.is_locked(self.doc))

		self.client.account, self.client.invoices = dict(ACCOUNT), {}
		pennylane.start(self.doc)
		self.assertEqual(self.client.calls, ["import", "import"])
		self.assertEqual((self.doc.custom_pennylane_test, self.doc.custom_pennylane_company), (0, "7"))

		# But not the other way round
		self.client.account = {"id": 1, "name": "Test", "reg_no": "sandbox-1"}
		with self.assertRaises(pennylane.PennylaneError):
			pennylane.start(self.doc)

	def test_account_of_another_company_is_refused(self):
		for number in ("987654321", "", None):
			self.client.account["reg_no"] = number
			with self.assertRaises(pennylane.PennylaneError):
				pennylane.start(self.doc)
		self.assertEqual(self.client.calls, [])


class TestCancel(unittest.TestCase):
	def is_blocked(self, **values):
		doc = frappe._dict({f"custom_pennylane_{key}": value for key, value in values.items()})
		with patch.object(pennylane.frappe, "throw", side_effect=RuntimeError):
			try:
				pennylane.block_cancel(doc)
			except RuntimeError:
				return True
		return False

	def test_only_a_really_sent_invoice_is_blocked(self):
		self.assertFalse(self.is_blocked())
		self.assertFalse(self.is_blocked(status=ERROR))
		self.assertFalse(self.is_blocked(id="42", status=INVALID))
		self.assertFalse(self.is_blocked(id="42", status="Rejetée"))
		self.assertFalse(self.is_blocked(id="42", status=SENDING, test=1))
		self.assertTrue(self.is_blocked(id="42", status=SENDING))
		self.assertTrue(self.is_blocked(id="42", status="Encaissée"))
		self.assertTrue(self.is_blocked(status=IMPORTING))


class TestApi(unittest.TestCase):
	def call(self, status_code=200, body=None, error=None):
		response = MagicMock(status_code=status_code)
		response.json.return_value = body
		with patch.object(pennylane.requests, "request", return_value=response, side_effect=error) as request:
			try:
				return pennylane.Pennylane("secret").import_invoice("F-1.pdf", b"pdf"), request
			except pennylane.PennylaneError as raised:
				return raised, request

	def test_import_never_asks_to_send(self):
		result, request = self.call(201, {"id": 42, "url": "", "warnings": []})
		self.assertEqual(result, 42)
		self.assertEqual(
			request.call_args[0],
			("POST", "https://app.pennylane.com/api/external/v2/customer_invoices/e_invoices/imports"),
		)
		self.assertEqual(request.call_args[1]["data"], {"send_to_pa": "false"})

	def test_errors(self):
		error, _ = self.call(422, {"error": "Montant faux", "status": 422})
		self.assertIn("Montant faux", str(error))
		self.assertNotIsInstance(error, pennylane.PennylaneUnavailable)
		for status_code in (302, 500, 503):
			self.assertIsInstance(self.call(status_code)[0], pennylane.PennylaneUnavailable)

	def test_token_is_not_in_a_network_error(self):
		error, _ = self.call(error=pennylane.requests.ConnectionError("Bearer secret"))
		self.assertIsInstance(error, pennylane.PennylaneUnavailable)
		self.assertNotIn("secret", str(error))
		self.assertTrue(error.__suppress_context__)


class TestProblems(unittest.TestCase):
	def problems(self, customer_type="Company", country="FR", buyer_siren="987654321", **values):
		doc = frappe._dict({"docstatus": 1, "currency": "EUR", "customer": "C", **values})
		buyer = frappe._dict(siren=buyer_siren, address=frappe._dict(country=country))
		with (
			patch.object(pennylane.frappe, "db") as db,
			patch.object(pennylane.utils, "get_seller", return_value=frappe._dict(siren="123456789")),
			patch.object(pennylane.utils, "get_buyer", return_value=buyer),
		):
			db.get_value.return_value = customer_type
			return pennylane.get_problems(doc)

	def test_problems(self):
		self.assertEqual(self.problems(), [])
		for values in (
			{"docstatus": 0},
			{"currency": "USD"},
			{"is_down_payment_invoice": 1},
			{"customer_type": "Individual"},
			{"country": "BE"},
			{"buyer_siren": ""},
		):
			self.assertEqual(len(self.problems(**values)), 1, values)
