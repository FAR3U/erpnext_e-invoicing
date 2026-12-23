import copy
import unittest

from e_invoicing import fec

SALES, VAT, CUSTOMER, BANK = "7083 - Loc", "445720 - TVA", "4111 - Clients", "5121 - Banque"


def account(name, number, report_type="Balance Sheet", **kwargs):
	return {
		"name": name,
		"account_number": number,
		"account_name": name.split(" - ")[1],
		"account_currency": "EUR",
		"report_type": report_type,
		"is_group": 0,
		**kwargs,
	}


def entry(number, account, debit=0, credit=0, day="2026-03-10", **kwargs):
	values = {
		"name": f"{number}-{account}",
		"creation": f"{day} 10:00:00",
		"posting_date": day,
		"account": account,
		"account_currency": "EUR",
		"transaction_currency": "EUR",
		"party_type": None,
		"party": None,
		"voucher_type": "Sales Invoice",
		"voucher_no": f"DOC-{number}",
		"against_voucher_type": None,
		"against_voucher": None,
		"debit": debit,
		"credit": credit,
		"is_cancelled": 0,
		"remarks": "No Remarks",
		"accounting_entry_number": f"AEN-{number}",
		"accounting_journal": "VE",
	}
	values.update(kwargs)
	return values


def invoice(number, day="2026-03-10", **kwargs):
	party = {"party_type": "Customer", "party": "C1"}
	against = {"against_voucher_type": "Sales Invoice", "against_voucher": f"DOC-{number}"}
	return [
		entry(number, CUSTOMER, debit=120, day=day, **{**party, **against, **kwargs}),
		entry(number, SALES, credit=100, day=day, **kwargs),
		entry(number, VAT, credit=20, day=day, **kwargs),
	]


def payment(number, amount, day="2026-04-10"):
	common = {"day": day, "voucher_type": "Payment Entry", "accounting_journal": "BQ"}
	return [
		entry(number, BANK, debit=amount, **common),
		entry(
			number,
			CUSTOMER,
			credit=amount,
			party_type="Customer",
			party="C1",
			against_voucher_type="Sales Invoice",
			against_voucher="DOC-1",
			**common,
		),
	]


def ledger(amount, day):
	return {
		"creation": f"{day} 10:00:00",
		"posting_date": day,
		"account": CUSTOMER,
		"party": "C1",
		"against_voucher_type": "Sales Invoice",
		"against_voucher_no": "DOC-1",
		"amount_in_account_currency": amount,
		"delinked": 0,
	}


def make_data(entries, **kwargs):
	data = {
		"company": {"siret": "123 456 789 000 12", "default_currency": "EUR", "account_code_length": 6},
		"year_start": "2025-11-01",
		"year_end": "2026-10-31",
		"gl_entries": entries,
		"payment_ledger": [],
		"accounts": [
			account(CUSTOMER, "4111"),
			account(VAT, "445720"),
			account(BANK, "5121"),
			account("120 - Bénéfice", "120"),
			account("129 - Perte", "129"),
			account(SALES, "7083", "Profit and Loss"),
			account("6011 - Achats", "6011", "Profit and Loss"),
		],
		"journals": {"VE": "Ventes", "BQ": "Banque"},
		"parties": {("Customer", "C1"): "Client Un"},
		"bill_dates": {},
	}
	data.update(kwargs)
	return data


def read_rows(result):
	header, *lines = result["content"].split("\r\n")[:-1]
	return [dict(zip(header.split("\t"), line.split("\t"))) for line in lines]


class TestFec(unittest.TestCase):
	def build(self, entries, **kwargs):
		result = fec.build_fec(make_data(entries, **kwargs))
		return result, read_rows(result)

	def assert_refused(self, text, entries, **kwargs):
		with self.assertRaises(fec.FecError) as context:
			fec.build_fec(make_data(entries, **kwargs))
		self.assertIn(text, str(context.exception))

	def test_format(self):
		result, rows = self.build(invoice(1, remarks="Location\tson\nmars"))
		self.assertEqual(result["filename"], "123456789FEC20261031.txt")
		header = result["content"].split("\r\n")[0]
		self.assertEqual(
			header.split("\t"),
			"JournalCode JournalLib EcritureNum EcritureDate CompteNum CompteLib CompAuxNum CompAuxLib "
			"PieceRef PieceDate EcritureLib Debit Credit EcritureLet DateLet ValidDate Montantdevise "
			"Idevise".split(),
		)
		self.assertTrue(all(line.count("\t") == 17 for line in result["content"].split("\r\n")[:-1]))
		customer = next(row for row in rows if row["CompAuxNum"])
		self.assertEqual(customer["CompteNum"], "411100")
		self.assertEqual(customer["CompteLib"], "Clients")
		self.assertEqual(customer["CompAuxLib"], "Client Un")
		self.assertEqual((customer["Debit"], customer["Credit"]), ("120,00", "0,00"))
		self.assertEqual(customer["EcritureLib"], "Location son mars")
		self.assertEqual((customer["EcritureDate"], customer["Idevise"]), ("20260310", ""))
		self.assertEqual((result["debit"], result["credit"]), ("120,00", "120,00"))

	def test_dates_of_a_purchase(self):
		entries = [
			entry(
				1, "6011 - Achats", debit=50, voucher_type="Purchase Invoice", creation="2026-03-15 09:00:00"
			),
			entry(1, BANK, credit=50, voucher_type="Purchase Invoice", creation="2026-03-15 09:00:00"),
		]
		rows = self.build(entries, bill_dates={"DOC-1": "2026-03-02"})[1]
		self.assertEqual(rows[0]["PieceDate"], "20260302")
		self.assertEqual(rows[0]["EcritureDate"], "20260310")
		self.assertEqual(rows[0]["ValidDate"], "20260315")
		self.assertEqual(rows[0]["EcritureLib"], "Facture d'achat DOC-1")

	def test_partly_paid_invoice_is_not_settled(self):
		lines = [ledger(120, "2026-03-10"), ledger(-70, "2026-04-10")]
		rows = self.build(invoice(1) + payment(2, 70), payment_ledger=lines)[1]
		self.assertEqual({row["EcritureLet"] for row in rows}, {""})

	def test_paid_invoice_is_settled(self):
		lines = [ledger(120, "2026-03-10"), ledger(-120, "2026-04-10")]
		rows = self.build(invoice(1) + payment(2, 120), payment_ledger=lines)[1]
		settled = [row for row in rows if row["EcritureLet"]]
		self.assertEqual({row["CompteNum"] for row in settled}, {"411100"})
		self.assertEqual([row["DateLet"] for row in settled], ["20260410", "20260410"])

	def test_payment_after_year_end_does_not_settle(self):
		lines = [ledger(120, "2026-03-10"), ledger(-120, "2026-11-10")]
		rows = self.build(invoice(1), payment_ledger=lines)[1]
		self.assertEqual({row["EcritureLet"] for row in rows}, {""})

	def test_cancelled_entry_and_its_reversal_stay(self):
		original = invoice(1, is_cancelled=1)
		reversal = copy.deepcopy(original)
		for line in reversal:
			line.update(name=line["name"] + "-R", debit=line["credit"], credit=line["debit"])
		result, rows = self.build(original + reversal)
		self.assertEqual(len(rows), 6)
		self.assertEqual(result["debit"], "240,00")

	def test_opening_balances_with_unclosed_profit(self):
		result, rows = self.build(invoice(1, day="2025-06-01") + invoice(2))
		opening = [row for row in rows if row["JournalCode"] == "AN"]
		self.assertEqual(rows[: len(opening)], opening)
		self.assertEqual(
			[(row["CompteNum"], row["CompAuxNum"], row["Debit"], row["Credit"]) for row in opening],
			[
				("120000", "", "0,00", "100,00"),
				("411100", "C1", "120,00", "0,00"),
				("445720", "", "0,00", "20,00"),
			],
		)
		self.assertTrue(any("not closed" in warning for warning in result["warnings"]))

	def test_unclosed_loss_goes_to_129(self):
		entries = [
			entry(1, "6011 - Achats", debit=30, day="2025-06-01"),
			entry(1, BANK, credit=30, day="2025-06-01"),
		]
		rows = self.build(entries)[1]
		self.assertEqual(
			[(r["CompteNum"], r["Debit"]) for r in rows], [("129000", "30,00"), ("512100", "0,00")]
		)

	def test_closing_entries(self):
		def closing(day):
			common = {"day": day, "voucher_type": "Period Closing Voucher", "accounting_entry_number": None}
			return [
				entry(9, SALES, debit=100, **common),
				entry(9, "120 - Bénéfice", credit=100, **common),
			]

		# This year's closing is left out; last year's is used by the opening balances
		rows = self.build(invoice(1) + closing("2026-10-31"))[1]
		self.assertEqual(len(rows), 3)
		result, rows = self.build(invoice(1, day="2025-06-01") + closing("2025-10-31"))
		self.assertEqual(len(rows), 3)
		self.assertEqual(result["warnings"], [])

	def test_foreign_currency(self):
		entries = [
			entry(1, BANK, debit=90, transaction_currency="USD", debit_in_transaction_currency=100),
			entry(1, SALES, credit=90, transaction_currency="USD", credit_in_transaction_currency=100),
		]
		rows = self.build(entries)[1]
		self.assertEqual(
			{(r["Montantdevise"], r["Idevise"]) for r in rows}, {("100,00", "USD"), ("-100,00", "USD")}
		)

	def test_sorted_by_validation(self):
		late = invoice(1, day="2026-03-01", creation="2026-05-01 08:00:00")
		result, rows = self.build(late + invoice(2))
		self.assertEqual(rows[0]["EcritureNum"], "AEN-2")
		self.assertTrue(any("order of validation" in warning for warning in result["warnings"]))

	def test_missing_number_is_reported(self):
		result = self.build(invoice(1) + invoice(3))[0]
		self.assertTrue(any("AEN-2" in warning for warning in result["warnings"]))

	def test_refusals(self):
		self.assert_refused("do not balance", invoice(1)[:2])
		self.assert_refused("without accounting entry number", invoice(1, accounting_entry_number=None))
		self.assert_refused("known accounting journal", invoice(1, accounting_journal=None))
		self.assert_refused("valid SIRET", invoice(1), company={"siret": "123", "default_currency": "EUR"})
		accounts = [x for x in make_data([])["accounts"] if x["account_number"] != "120"]
		self.assert_refused("Account 120", invoice(1, day="2025-06-01"), accounts=accounts)
		accounts = [{**x, "account_number": None} for x in make_data([])["accounts"]]
		self.assert_refused("without number", invoice(1), accounts=accounts)
