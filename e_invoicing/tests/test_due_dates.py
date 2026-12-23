import unittest
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from e_invoicing import due_dates

TODAY = date(2026, 12, 23)
AFTER_INVOICE = "Day(s) after invoice date"
TEMPLATES = {"30 days": [(100, 30)], "Two parts": [(40, 0), (60, 45)], "Empty": []}


class Fake(SimpleNamespace):
	def get(self, key, default=None):
		return getattr(self, key, default)

	def set(self, key, value):
		setattr(self, key, value)

	def append(self, key, value):
		getattr(self, key).append(value)


class FakeInvoice(Fake):
	def is_new(self):
		return self.previous is None

	def get_doc_before_save(self):
		return self.previous


def to_date(value=None):
	return date.fromisoformat(value) if isinstance(value, str) else value or TODAY


def day(month, day_of_month, year=2026):
	return date(year, month, day_of_month)


def term_row(portion, days, start, posting_date=None):
	return Fake(
		payment_term=f"{days} days",
		invoice_portion=portion,
		due_date_based_on=AFTER_INVOICE,
		credit_days=days,
		due_date=max(start + timedelta(days=days), posting_date or start),
	)


def term_rows(template, start, posting_date=None):
	return [term_row(portion, days, start, posting_date) for portion, days in TEMPLATES[template]]


def plain_row(due_date):
	return Fake(invoice_portion=100, due_date=due_date)


def invoice(previous=None, doctype="Sales Invoice", **kwargs):
	values = {
		"doctype": doctype,
		"docstatus": 0,
		"customer": "CUSTOMER",
		"company": "COMPANY",
		"set_posting_time": 1,
		"posting_date": TODAY,
		"due_date": None,
		"payment_terms_template": None,
		"payment_schedule": [],
	}
	values.update(kwargs)
	return FakeInvoice(previous=previous, **values)


class DueDateTestCase(unittest.TestCase):
	def setUp(self):
		self.frappe = patch.object(due_dates, "frappe").start()
		self.frappe.flags.in_import = False
		self.credit_days = 15
		self.fetch_payment_terms = 0
		self.frappe.db.get_single_value.side_effect = lambda doctype, field: (
			self.credit_days if field == "default_credit_days" else self.fetch_payment_terms
		)
		self.party_terms = patch.object(due_dates, "get_payment_terms_template", return_value=None).start()
		fakes = {
			"getdate": to_date,
			"add_days": lambda start, days: start + timedelta(days=days),
			"cint": lambda value: int(value or 0),
			"flt": lambda value, precision=None: round(float(value or 0), precision),
			"get_due_date": lambda row, start: start + timedelta(days=row.credit_days),
			"get_payment_terms": lambda template, posting_date, total, base_total, bill_date: term_rows(
				template, bill_date or posting_date, posting_date
			),
		}
		for name, fake in fakes.items():
			patch.object(due_dates, name, fake).start()
		self.addCleanup(patch.stopall)

	def save(self, doc):
		"""Return the due date of the invoice, then those of its payment schedule."""
		due_dates.before_validate(doc)
		return [to_date(doc.due_date) if doc.due_date else None] + [
			to_date(row.due_date) for row in doc.payment_schedule
		]


class TestDefaultDueDate(DueDateTestCase):
	def test_new_invoice_is_due_after_15_days(self):
		self.assertEqual(self.save(invoice()), [day(1, 7, 2027)])
		self.assertEqual(self.save(invoice(due_date="2026-12-23")), [day(1, 7, 2027)])

	def test_row_created_by_the_browser_gets_the_same_date(self):
		doc = invoice(due_date="2026-12-23", payment_schedule=[plain_row("2026-12-23")])
		self.assertEqual(self.save(doc), [day(1, 7, 2027)] * 2)

	def test_form_opened_the_day_before(self):
		doc = invoice(set_posting_time=0, posting_date="2026-12-22", due_date="2026-12-22")
		self.assertEqual(self.save(doc), [day(1, 7, 2027)])

	def test_chosen_dates_are_kept(self):
		self.assertEqual(self.save(invoice(due_date=day(12, 31))), [day(12, 31)])
		doc = invoice(payment_schedule=[plain_row(day(12, 28))])
		self.assertEqual(self.save(doc), [None, day(12, 28)])

	def test_payment_terms_are_kept(self):
		self.assertEqual(self.save(invoice(due_date=TODAY, payment_terms_template="30 days")), [TODAY])
		row = term_row(100, 0, TODAY)
		self.assertEqual(self.save(invoice(due_date=TODAY, payment_schedule=[row])), [TODAY] * 2)
		self.party_terms.return_value = "30 days"
		self.assertEqual(self.save(invoice(due_date=TODAY)), [TODAY])

	def test_without_default_days_the_due_date_is_left_to_erpnext(self):
		self.credit_days = 0
		self.assertEqual(self.save(invoice()), [None])
		self.assertEqual(self.save(invoice(due_date="2026-12-23")), [TODAY])

	def test_terms_fetched_from_the_order_are_kept(self):
		self.fetch_payment_terms = 1
		self.assertEqual(self.save(invoice(due_date=TODAY, items=[Fake(sales_order="SO-1")])), [TODAY])

	def test_other_invoices_are_not_changed(self):
		for values in (
			{"is_return": 1},
			{"is_pos": 1},
			{"is_opening": "Yes"},
			{"is_down_payment_invoice": 1},
			{"amended_from": "INV-1"},
			{"doctype": "Purchase Invoice"},
		):
			with self.subTest(values):
				self.assertEqual(self.save(invoice(due_date=TODAY, **values)), [TODAY])

	def test_imported_due_date_is_kept(self):
		self.frappe.flags.in_import = True
		self.assertEqual(self.save(invoice(due_date=TODAY)), [TODAY])

	def test_immediate_due_date_chosen_on_the_draft_is_kept(self):
		saved = invoice(due_date=day(1, 7, 2027), payment_schedule=[plain_row(day(1, 7, 2027))])
		doc = invoice(saved, due_date=TODAY, payment_schedule=[plain_row(TODAY)])
		self.assertEqual(self.save(doc), [TODAY] * 2)


class TestUpdateDueDates(DueDateTestCase):
	def draft(self, template, start=TODAY, **kwargs):
		rows = term_rows(template, start) if template else [plain_row(start)]
		values = {"payment_terms_template": template, "payment_schedule": rows, "posting_date": start}
		values["due_date"] = max(row.due_date for row in rows)
		values.update(kwargs)
		return invoice(**values)

	def edit(self, saved, **kwargs):
		values = {key: value for key, value in vars(saved).items() if key != "previous"}
		values["payment_schedule"] = [Fake(**vars(row)) for row in saved.payment_schedule]
		values.update(kwargs)
		return invoice(saved, **values)

	def test_nothing_changed(self):
		saved = self.draft("30 days", payment_schedule=[plain_row(day(12, 25))], due_date=day(12, 25))
		self.assertEqual(self.save(self.edit(saved)), [day(12, 25)] * 2)

	def test_template_changed(self):
		for doctype in ("Sales Invoice", "Purchase Invoice"):
			with self.subTest(doctype):
				doc = self.edit(self.draft("30 days", doctype=doctype), payment_terms_template="Two parts")
				self.assertEqual(self.save(doc), [day(2, 6, 2027), TODAY, day(2, 6, 2027)])
				self.assertEqual([row.invoice_portion for row in doc.payment_schedule], [40, 60])

	def test_template_added_removed_or_empty(self):
		doc = self.edit(self.draft(None), payment_terms_template="30 days")
		self.assertEqual(self.save(doc), [day(1, 22, 2027)] * 2)
		doc = self.edit(self.draft("30 days"), payment_terms_template=None, posting_date=day(12, 24))
		self.assertEqual(self.save(doc), [day(1, 22, 2027)] * 2)
		doc = self.edit(self.draft("30 days"), payment_terms_template="Empty")
		self.assertEqual(self.save(doc), [day(1, 22, 2027)] * 2)

	def test_template_changed_with_dates_edited_by_hand(self):
		row = term_row(100, 30, TODAY)
		row.due_date = day(12, 30)
		doc = self.edit(self.draft("30 days"), payment_terms_template="Two parts", payment_schedule=[row])
		self.assertEqual(self.save(doc)[1:], [day(12, 30)])

	def test_date_changed(self):
		for doctype in ("Sales Invoice", "Purchase Invoice"):
			with self.subTest(doctype):
				doc = self.edit(self.draft("Two parts", doctype=doctype), posting_date="2026-12-01")
				self.assertEqual(self.save(doc), [day(1, 15, 2027), day(12, 1), day(1, 15, 2027)])

	def test_date_changed_with_dates_edited_by_hand(self):
		for based_on in (AFTER_INVOICE, ""):
			row = term_row(100, 30, TODAY)
			row.due_date, row.due_date_based_on = day(12, 30), based_on
			doc = self.edit(self.draft("30 days"), posting_date=day(12, 1), payment_schedule=[row])
			self.assertEqual(self.save(doc)[1:], [day(12, 30)])

	def test_draft_saved_or_submitted_on_a_later_day(self):
		for docstatus in (0, 1):
			saved = self.draft("30 days", start=day(12, 20), set_posting_time=0)
			self.assertEqual(self.save(self.edit(saved, docstatus=docstatus)), [day(1, 22, 2027)] * 2)

	def test_supplier_bill_date(self):
		saved = self.draft("30 days", doctype="Purchase Invoice")
		self.assertEqual(self.save(self.edit(saved, bill_date=day(12, 10))), [day(1, 9, 2027)] * 2)
		# Terms start from the bill date, so the posting date does not matter
		saved = self.draft("30 days", start=day(12, 10), bill_date=day(12, 10), doctype="Purchase Invoice")
		self.assertEqual(self.save(self.edit(saved, posting_date=TODAY)), [day(1, 9, 2027)] * 2)

	def test_late_bill_never_creates_two_rows_with_the_same_date(self):
		saved = self.draft("Two parts", doctype="Purchase Invoice")
		doc = self.edit(saved, bill_date=day(10, 1))
		self.assertEqual(self.save(doc), [day(2, 6, 2027), TODAY, day(2, 6, 2027)])

	def test_date_changed_without_terms(self):
		for days in (0, 15):
			due_date = day(12, 10) + timedelta(days=days)
			expected = [day(12, 15) + timedelta(days=days)] * 2
			saved = self.draft(None, day(12, 10), due_date=due_date, payment_schedule=[plain_row(due_date)])
			with self.subTest(days=days, changed_by="API"):
				self.assertEqual(self.save(self.edit(saved, posting_date=day(12, 15))), expected)
			with self.subTest(days=days, changed_by="browser"):
				in_form = {"due_date": day(12, 15), "payment_schedule": [plain_row(day(12, 15))]}
				self.assertEqual(self.save(self.edit(saved, posting_date=day(12, 15), **in_form)), expected)

	def test_chosen_date_without_terms_does_not_move(self):
		saved = self.draft(None, due_date=day(12, 30), payment_schedule=[plain_row(day(12, 30))])
		self.assertEqual(self.save(self.edit(saved, posting_date=day(12, 1))), [day(12, 30)] * 2)

	def test_other_documents_are_not_changed(self):
		for values in (
			{"is_return": 1},
			{"is_pos": 1},
			{"is_paid": 1},
			{"is_opening": "Yes"},
			{"ignore_default_payment_terms_template": 1},
		):
			with self.subTest(values):
				doc = self.edit(self.draft("30 days"), posting_date=day(12, 1), **values)
				self.assertEqual(self.save(doc), [day(1, 22, 2027)] * 2)
		submitted = self.draft("30 days", docstatus=1)
		self.assertEqual(self.save(self.edit(submitted, posting_date=day(12, 1))), [day(1, 22, 2027)] * 2)


class TestFrenchTerms(DueDateTestCase):
	def test_end_of_month_follows_the_date_of_the_invoice(self):
		def row(due_date):
			return Fake(
				payment_term="30 days, end of month",
				invoice_portion=100,
				custom_due_date_based_on_france="Day(s) after invoice date, end of month",
				credit_days=30,
				due_date=due_date,
			)

		def end_of_month(based_on, start, days, end_of_month_day):
			return {day(1, 10, 2027): day(2, 28, 2027), day(2, 10, 2027): day(3, 31, 2027)}[start]

		previous = invoice(posting_date=day(1, 10, 2027), payment_schedule=[row(day(2, 28, 2027))])
		doc = invoice(previous, posting_date=day(2, 10, 2027), payment_schedule=[row(day(2, 28, 2027))])
		with patch.object(due_dates, "compute_france_due_date", side_effect=end_of_month):
			due_dates.before_validate(doc)
		self.assertEqual(doc.due_date, day(3, 31, 2027))
