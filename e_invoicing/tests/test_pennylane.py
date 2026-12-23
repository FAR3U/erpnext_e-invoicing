"""Tests of the sending to Pennylane, with a simulated Pennylane. They need no database and no network."""

import unittest
from contextlib import nullcontext
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import frappe

from e_invoicing import pennylane, platforms
from e_invoicing.platforms import CHECKING, ERROR, IMPORTING, INVALID, SENDING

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
		self.assertEqual((self.doc.custom_platform_id, self.doc.custom_platform_status), ("42", CHECKING))

		self.assertFalse(pennylane.advance(self.doc, self.client))
		self.assertEqual(self.client.calls, ["import"])

		self.client.invoices["42"]["schematron_validation_status"] = "valid"
		self.assertTrue(pennylane.advance(self.doc, self.client))
		self.assertEqual(self.client.calls, ["import", "send"])
		self.assertEqual(self.doc.custom_platform_status, SENDING)

		# The platform may take a while to answer: never send twice
		self.assertTrue(pennylane.advance(self.doc, self.client))
		self.assertEqual(self.client.calls, ["import", "send"])
		with self.assertRaises(pennylane.PennylaneError):
			pennylane.start(self.doc)

		self.client.invoices["42"]["e_invoicing"] = {"status": "refused", "reason": "Doublon"}
		pennylane.advance(self.doc, self.client)
		self.assertEqual(self.doc.custom_platform_status, "Refusée par le client")
		self.assertEqual(self.doc.custom_platform_message, "Doublon")

	def test_invalid_file_is_not_sent(self):
		pennylane.start(self.doc)
		self.client.invoices["42"]["schematron_validation_status"] = "invalid"
		self.assertTrue(pennylane.advance(self.doc, self.client))
		self.assertEqual(self.client.calls, ["import"])
		self.assertEqual(self.doc.custom_platform_status, INVALID)

		# It must be deleted in Pennylane before a new import
		with self.assertRaises(pennylane.PennylaneError):
			pennylane.start(self.doc)
		self.client.invoices.clear()
		pennylane.start(self.doc)
		self.assertEqual(self.client.calls, ["import", "import"])

	def test_other_total_or_number_is_not_sent(self):
		for values in ({"currency_amount": "1000.0"}, {"invoice_number": "F-2"}, {"currency_amount": None}):
			self.client.add("42", schematron_validation_status="valid", **values)
			self.doc.update(custom_platform_id="42", custom_platform_status=CHECKING)
			self.assertTrue(pennylane.advance(self.doc, self.client))
			self.assertEqual(self.doc.custom_platform_status, ERROR)
		self.assertEqual(self.client.calls, [])

	def test_credit_note_amount_may_have_either_sign(self):
		self.doc.grand_total = -1200.0
		for amount in ("1200.00", "-1200.00"):
			self.assertTrue(pennylane.matches(self.doc, {"invoice_number": "F-1", "currency_amount": amount}))

	def test_not_ready_is_tried_again_and_a_refusal_is_kept(self):
		self.client.add("42", schematron_validation_status="valid")
		self.doc.update(custom_platform_id="42", custom_platform_status=CHECKING)
		self.client.send_error = pennylane.PennylaneError("not ready", 409)
		self.assertFalse(pennylane.advance(self.doc, self.client))
		self.assertEqual(self.doc.custom_platform_status, CHECKING)

		self.client.send_error = pennylane.PennylaneError("BR-FR-12", 422)
		self.assertTrue(pennylane.advance(self.doc, self.client))
		self.assertEqual(self.doc.custom_platform_status, ERROR)
		self.assertEqual(self.doc.custom_platform_message, "BR-FR-12")


class TestImport(PennylaneTestCase):
	def test_lost_answer_does_not_import_twice(self):
		self.client.import_error = pennylane.PennylaneUnavailable("timeout")
		with self.assertRaises(pennylane.PennylaneUnavailable):
			pennylane.start(self.doc)
		self.assertEqual(self.doc.custom_platform_status, IMPORTING)

		# Pennylane may still be reading the file
		with self.assertRaises(pennylane.PennylaneError):
			pennylane.start(self.doc)
		self.assertEqual(self.client.calls, ["import"])

		# It had worked: the invoice is found
		self.client.add("42")
		pennylane.start(self.doc)
		self.assertEqual(self.client.calls, ["import"])
		self.assertEqual((self.doc.custom_platform_id, self.doc.custom_platform_status), ("42", CHECKING))

	def test_lost_answer_can_be_tried_again_later(self):
		self.doc.update(
			custom_platform_status=IMPORTING,
			custom_platform_company="7",
			custom_platform_sent_on=NOW - timedelta(minutes=6),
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
		self.assertEqual(self.doc.custom_platform_test, 1)
		self.assertFalse(platforms.is_locked(self.doc))

		self.client.account, self.client.invoices = dict(ACCOUNT), {}
		pennylane.start(self.doc)
		self.assertEqual(self.client.calls, ["import", "import"])
		self.assertEqual((self.doc.custom_platform_test, self.doc.custom_platform_company), (0, "7"))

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
		doc = frappe._dict({f"custom_platform_{key}": value for key, value in values.items()})
		with patch.object(pennylane.frappe, "throw", side_effect=RuntimeError):
			try:
				platforms.block_cancel(doc)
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
			patch.object(platforms.frappe, "db") as db,
			patch.object(platforms.utils, "get_seller", return_value=frappe._dict(siren="123456789")),
			patch.object(platforms.utils, "get_buyer", return_value=buyer),
		):
			db.get_value.return_value = customer_type
			return platforms.get_problems(doc)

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


class TestChoice(unittest.TestCase):
	"""The common part, with a platform added by another app."""

	def setUp(self):
		self.module = MagicMock()
		self.module.start.side_effect = lambda doc: platforms.set_state(doc, SENDING, name="Other", id="1")
		self.chosen = "Other"
		self.doc = Doc(name="F-1", company="C", docstatus=1, comments=[], check_permission=lambda kind: None)
		hooks = {"Pennylane": ["e_invoicing.pennylane"], "Other": ["other_app.platform"]}
		self.enqueue = MagicMock()
		for target, name, value in (
			(platforms.frappe, "db", MagicMock()),
			(platforms.frappe, "get_hooks", lambda hook: hooks),
			(platforms.frappe, "get_module", lambda path: {"other_app.platform": self.module}[path]),
			(platforms.frappe, "get_doc", lambda *args: self.doc),
			(platforms.frappe, "get_cached_doc", lambda *args: {"platform": self.chosen}),
			(platforms.frappe, "enqueue", self.enqueue),
			(platforms.frappe, "throw", MagicMock(side_effect=RuntimeError)),
			(platforms, "get_problems", lambda doc: []),
			(platforms, "lock", lambda name: nullcontext()),
			(platforms.utils, "get_invoice_xml_content", lambda doc: b""),
		):
			patcher = patch.object(target, name, value)
			patcher.start()
			self.addCleanup(patcher.stop)

	def test_the_chosen_platform_is_used(self):
		self.module.get_connection.return_value = {"account": "A", "is_test": False}
		self.assertEqual(platforms.prepare("F-1"), {"platform": "Other", "account": "A", "is_test": False})
		platforms.send("F-1", "Other")
		self.module.start.assert_called_once_with(self.doc)
		self.assertEqual(self.enqueue.call_args[0], ("other_app.platform.finish",))
		self.assertEqual(self.doc.comments, ["Other : Envoi demandé."])

	def test_nothing_is_sent_without_the_confirmed_platform(self):
		for chosen, confirmed in (("", ""), ("Other", "Pennylane"), ("Removed", "Removed")):
			self.chosen = chosen
			with self.assertRaises(RuntimeError):
				platforms.send("F-1", confirmed)
		self.module.start.assert_not_called()
		self.enqueue.assert_not_called()

	def test_an_invoice_sent_by_another_platform_is_not_sent_again(self):
		self.doc.update(
			custom_platform_name="Pennylane", custom_platform_id="42", custom_platform_status=SENDING
		)
		with self.assertRaises(RuntimeError):
			platforms.send("F-1", "Other")
		self.module.start.assert_not_called()

		# A test does not count
		self.doc.update(custom_platform_test=1)
		platforms.send("F-1", "Other")
		self.assertEqual((self.doc.custom_platform_name, self.doc.custom_platform_test), ("Other", 0))

	def test_the_status_comes_from_the_platform_that_has_the_invoice(self):
		self.chosen = "Pennylane"
		self.doc.update(custom_platform_name="Other", custom_platform_id="1", custom_platform_status=SENDING)
		platforms.refresh_status("F-1")
		self.module.refresh.assert_called_once_with(self.doc)
