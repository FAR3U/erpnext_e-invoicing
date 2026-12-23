"""Export of the "fichier des écritures comptables" (FEC) of a full fiscal year.

Format: article A. 47 A-1 of the Livre des procédures fiscales, commented in BOI-CF-IOR-60-40-20
(https://bofip.impots.gouv.fr/bofip/9028-PGP.html/identifiant=BOI-CF-IOR-60-40-20-20170607).

- 18 columns, exact names, one header line, dates as YYYYMMDD, decimal comma.
- Entries sorted by date of validation, opening balances first.
- Entries that close the income and expense accounts (Period Closing Voucher) are left out.
- Entry numbers are never made up or changed: an entry without number or journal blocks the export.

`get_fec_data` reads the database and `build_fec` makes the file from that data only, so it can be
tested without a site. Nothing is written to the database.
"""

import frappe
from frappe import _

COLUMNS = (
	"JournalCode",
	"JournalLib",
	"EcritureNum",
	"EcritureDate",
	"CompteNum",
	"CompteLib",
	"CompAuxNum",
	"CompAuxLib",
	"PieceRef",
	"PieceDate",
	"EcritureLib",
	"Debit",
	"Credit",
	"EcritureLet",
	"DateLet",
	"ValidDate",
	"Montantdevise",
	"Idevise",
)
SEPARATOR = "\t"
LINE_END = "\r\n"

# Conventional values for the opening balances, to mention in the description given with the file
OPENING_JOURNAL = "AN"
OPENING_JOURNAL_NAME = "À nouveaux"
OPENING_LABEL = "Reprise des soldes de l'exercice antérieur"
PROFIT_ACCOUNT = "120"
LOSS_ACCOUNT = "129"

CLOSING_VOUCHER = "Period Closing Voucher"
VOUCHER_LABELS = {
	"Sales Invoice": "Facture de vente",
	"Purchase Invoice": "Facture d'achat",
	"Payment Entry": "Règlement",
	"Journal Entry": "Écriture de journal",
	"Purchase Receipt": "Réception",
	"Delivery Note": "Livraison",
	"Stock Entry": "Mouvement de stock",
}
PARTY_NAME_FIELDS = {"Customer": "customer_name", "Supplier": "supplier_name", "Employee": "employee_name"}
MAX_LISTED = 20


class FecError(Exception):
	"""The file cannot be produced. `errors` lists every reason found."""

	def __init__(self, errors):
		super().__init__("\n".join(errors))
		self.errors = errors


# --- Formatting ---


def to_cents(value):
	return round(float(value or 0) * 100)


def format_amount(cents):
	sign = "-" if cents < 0 else ""
	return f"{sign}{abs(cents) // 100},{abs(cents) % 100:02d}"


def format_day(value):
	"""Date, datetime or ISO string to YYYYMMDD."""
	return str(value)[:10].replace("-", "") if value else ""


def clean(value):
	"""Remove tabs, line breaks and repeated spaces, which would break the columns."""
	return " ".join(str(value or "").split())


def list_some(values):
	values = sorted({str(value) for value in values})
	more = f" (+{len(values) - MAX_LISTED})" if len(values) > MAX_LISTED else ""
	return ", ".join(values[:MAX_LISTED]) + more


# --- Building the file ---


def build_fec(data):
	"""Return {"filename", "content", "warnings", "lines", "debit", "credit"}, or raise FecError."""
	errors, warnings = [], list(data.get("warnings") or [])
	year_start, year_end = format_day(data["year_start"]), format_day(data["year_end"])

	siren = get_siren(data["company"].get("siret"))
	if not siren:
		errors.append("The company has no valid SIRET (14 digits) or SIREN (9 digits).")

	entries = []
	previous = []
	for entry in data["gl_entries"]:
		day = format_day(entry["posting_date"])
		if day < year_start:
			previous.append(entry)
		elif day <= year_end and entry["voucher_type"] != CLOSING_VOUCHER:
			if to_cents(entry["debit"]) or to_cents(entry["credit"]):
				entries.append(entry)

	accounts = {account["name"]: account for account in data["accounts"]}
	opening, opening_errors, opening_warnings = get_opening_balances(previous, accounts)
	errors += opening_errors
	warnings += opening_warnings

	errors += check_entries(entries, opening, accounts, data["journals"])
	warnings += check_sequence(entries)
	if errors:
		raise FecError(errors)

	rows = [make_opening_row(line, data, accounts, year_start) for line in opening]
	settled = get_settled_vouchers(data["payment_ledger"], year_end)
	rows += [make_entry_row(entry, data, accounts, settled) for entry in sort_entries(entries)]

	short = [
		row["CompteNum"] for row in rows if not row["CompteNum"][:3].isdigit() or len(row["CompteNum"]) < 3
	]
	if short:
		warnings.append(f"Account numbers that do not start with 3 digits: {list_some(short)}")

	lines = [SEPARATOR.join(COLUMNS)]
	lines += [SEPARATOR.join(clean(row[column]) for column in COLUMNS) for row in rows]
	debit = sum(to_cents(x["debit"]) for x in entries) + sum(max(x["balance"], 0) for x in opening)
	credit = sum(to_cents(x["credit"]) for x in entries) + sum(max(-x["balance"], 0) for x in opening)

	return {
		"filename": f"{siren}FEC{year_end}.txt",
		"content": LINE_END.join(lines) + LINE_END,
		"warnings": warnings,
		"lines": len(rows),
		"debit": format_amount(debit),
		"credit": format_amount(credit),
	}


def get_siren(siret):
	digits = "".join(character for character in str(siret or "") if character.isdigit())
	return digits[:9] if len(digits) in (9, 14) else None


def get_opening_balances(previous, accounts):
	"""One line per account, and per party for third-party accounts, from all earlier entries.

	Income and expense accounts start at zero. What earlier years have not closed yet goes to the
	profit (120) or loss (129) account.
	"""
	balances, currency_balances, unclosed = {}, {}, 0
	for entry in previous:
		amount = to_cents(entry["debit"]) - to_cents(entry["credit"])
		account = accounts.get(entry["account"]) or {}
		if account.get("report_type") == "Profit and Loss":
			unclosed += amount
			continue

		key = (entry["account"], entry.get("party_type") or "", entry.get("party") or "")
		balances[key] = balances.get(key, 0) + amount
		currency_balances[key] = (
			currency_balances.get(key, 0)
			+ to_cents(entry.get("debit_in_account_currency"))
			- to_cents(entry.get("credit_in_account_currency"))
		)

	errors, warnings = [], []
	if unclosed:
		prefix = LOSS_ACCOUNT if unclosed > 0 else PROFIT_ACCOUNT
		name = find_account(accounts, prefix)
		if name:
			key = (name, "", "")
			balances[key] = balances.get(key, 0) + unclosed
			currency_balances[key] = currency_balances.get(key, 0) + unclosed
			warnings.append(
				f"Earlier years are not closed: their result ({format_amount(-unclosed)}) is put on "
				f"account {prefix} in the opening balances."
			)
		else:
			errors.append(f"Account {prefix} does not exist: the result of earlier years cannot be reported.")

	opening = [
		{
			"account": key[0],
			"party_type": key[1],
			"party": key[2],
			"balance": balance,
			"currency_balance": currency_balances[key],
		}
		for key, balance in balances.items()
		if balance
	]
	opening.sort(
		key=lambda line: (
			str((accounts.get(line["account"]) or {}).get("account_number") or ""),
			line["account"],
			line["party"],
		)
	)
	difference = sum(line["balance"] for line in opening)
	if difference and not errors:
		errors.append(f"The opening balances do not balance (difference {format_amount(difference)}).")

	return opening, errors, warnings


def find_account(accounts, prefix):
	"""The account with this number, whatever its number of trailing zeros."""
	for account in accounts.values():
		number = str(account.get("account_number") or "")
		if not account.get("is_group") and number.startswith(prefix) and not number[len(prefix) :].strip("0"):
			return account["name"]


def check_entries(entries, opening, accounts, journals):
	errors = []

	used = {line["account"] for line in [*entries, *opening]}
	without_number = [name for name in used if not (accounts.get(name) or {}).get("account_number")]
	if without_number:
		errors.append(f"Accounts without number: {list_some(without_number)}")

	without_entry_number = [x["voucher_no"] for x in entries if not x.get("accounting_entry_number")]
	if without_entry_number:
		errors.append(f"Documents without accounting entry number: {list_some(without_entry_number)}")

	without_journal = [x["voucher_no"] for x in entries if x.get("accounting_journal") not in journals]
	if without_journal:
		errors.append(f"Documents without a known accounting journal: {list_some(without_journal)}")

	totals = {}
	for entry in entries:
		number = entry.get("accounting_entry_number") or entry["voucher_no"]
		totals[number] = totals.get(number, 0) + to_cents(entry["debit"]) - to_cents(entry["credit"])

	unbalanced = [f"{number} ({format_amount(total)})" for number, total in totals.items() if total]
	if unbalanced:
		errors.append(f"Entries that do not balance: {list_some(unbalanced)}")

	return errors


def split_number(entry_number):
	"""AEN-2025-2026-000000012 to ("AEN-2025-2026-", 12)."""
	text = str(entry_number or "")
	prefix = text.rstrip("0123456789")
	return prefix, int(text[len(prefix) :] or 0)


def check_sequence(entries):
	"""Gaps are accepted by the tax authority but have to be explained, so they are only reported."""
	warnings = []
	journals, vouchers, numbers = {}, {}, {}
	for entry in sort_entries(entries):
		number = entry.get("accounting_entry_number")
		if not number:
			continue
		journals.setdefault(number, set()).add(entry.get("accounting_journal"))
		vouchers.setdefault(number, set()).add(entry["voucher_no"])
		prefix, index = split_number(number)
		series = numbers.setdefault(prefix, [])
		if index not in series:
			series.append(index)

	several_journals = [number for number, codes in journals.items() if len(codes) > 1]
	if several_journals:
		warnings.append(f"Entries split over several journals: {list_some(several_journals)}")

	several_vouchers = [number for number, names in vouchers.items() if len(names) > 1]
	if several_vouchers:
		warnings.append(f"Entry numbers used by several documents: {list_some(several_vouchers)}")

	for prefix, series in numbers.items():
		used = set(series)
		missing = [f"{prefix}{i}" for i in range(1, max(series)) if i not in used]
		if missing:
			warnings.append(f"Missing entry numbers, to be explained: {list_some(missing)}")
		if series != sorted(series):
			warnings.append(f"Entry numbers {prefix}... do not follow the order of validation.")

	return warnings


def sort_entries(entries):
	"""By date of validation, keeping the lines of an entry together."""
	first_recorded = {}
	for entry in entries:
		number = entry.get("accounting_entry_number")
		day = format_day(entry["creation"])
		first_recorded[number] = min(day, first_recorded.get(number, day))

	def key(entry):
		number = entry.get("accounting_entry_number")
		return (first_recorded[number], *split_number(number), str(entry["creation"]), entry["name"])

	return sorted(entries, key=key)


def get_settled_vouchers(payment_ledger, year_end):
	"""Vouchers whose payment ledger is back to zero at year end, with the date it was recorded."""
	groups = {}
	for line in payment_ledger:
		if line.get("delinked") or format_day(line["posting_date"]) > year_end:
			continue
		key = (
			line["account"],
			line.get("party") or "",
			line["against_voucher_type"],
			line["against_voucher_no"],
		)
		groups.setdefault(key, []).append(line)

	return {
		key: max(format_day(line["creation"]) for line in lines)
		for key, lines in groups.items()
		if len(lines) > 1 and not sum(to_cents(line["amount_in_account_currency"]) for line in lines)
	}


def get_account_columns(name, data, accounts):
	account = accounts[name]
	number = str(account["account_number"]).strip()
	return {
		"CompteNum": number.ljust(int(data["company"].get("account_code_length") or 0), "0"),
		"CompteLib": account["account_name"],
	}


def get_party_columns(line, data):
	party = line.get("party")
	if not party:
		return {"CompAuxNum": "", "CompAuxLib": ""}
	return {"CompAuxNum": party, "CompAuxLib": data["parties"].get((line.get("party_type"), party)) or party}


def get_currency_columns(currency, cents, data):
	if not currency or currency == data["company"]["default_currency"]:
		return {"Montantdevise": "", "Idevise": ""}
	return {"Montantdevise": format_amount(cents), "Idevise": currency}


def make_opening_row(line, data, accounts, year_start):
	currency = accounts[line["account"]].get("account_currency")
	return {
		"JournalCode": OPENING_JOURNAL,
		"JournalLib": OPENING_JOURNAL_NAME,
		"EcritureNum": f"{OPENING_JOURNAL}{year_start}",
		"EcritureDate": year_start,
		**get_account_columns(line["account"], data, accounts),
		**get_party_columns(line, data),
		"PieceRef": f"{OPENING_JOURNAL}{year_start}",
		"PieceDate": year_start,
		"EcritureLib": OPENING_LABEL,
		"Debit": format_amount(max(line["balance"], 0)),
		"Credit": format_amount(max(-line["balance"], 0)),
		"EcritureLet": "",
		"DateLet": "",
		"ValidDate": year_start,
		**get_currency_columns(currency, line["currency_balance"], data),
	}


def make_entry_row(entry, data, accounts, settled):
	posting_date = format_day(entry["posting_date"])
	piece_date = posting_date
	if entry["voucher_type"] == "Purchase Invoice":
		piece_date = format_day(data["bill_dates"].get(entry["voucher_no"])) or posting_date

	label = clean(entry.get("remarks"))
	if not label or label.lower() in ("no remarks", "aucune remarque", "pas de remarques"):
		voucher_type = entry["voucher_type"]
		label = f"{VOUCHER_LABELS.get(voucher_type, voucher_type)} {entry['voucher_no']}"

	voucher = (entry.get("against_voucher_type"), entry.get("against_voucher"))
	if not voucher[1]:
		voucher = (entry["voucher_type"], entry["voucher_no"])
	settled_on = None
	if entry.get("party") and not entry.get("is_cancelled"):
		settled_on = settled.get((entry["account"], entry["party"], *voucher))

	company_currency = data["company"]["default_currency"]
	currency, side = entry.get("account_currency"), "account_currency"
	if currency in (None, "", company_currency):
		currency, side = entry.get("transaction_currency"), "transaction_currency"
	amount = to_cents(entry.get(f"debit_in_{side}")) - to_cents(entry.get(f"credit_in_{side}"))

	return {
		"JournalCode": entry["accounting_journal"],
		"JournalLib": data["journals"][entry["accounting_journal"]],
		"EcritureNum": entry["accounting_entry_number"],
		"EcritureDate": posting_date,
		**get_account_columns(entry["account"], data, accounts),
		**get_party_columns(entry, data),
		"PieceRef": entry["voucher_no"],
		"PieceDate": piece_date,
		"EcritureLib": label,
		"Debit": format_amount(to_cents(entry["debit"])),
		"Credit": format_amount(to_cents(entry["credit"])),
		"EcritureLet": voucher[1] if settled_on else "",
		"DateLet": settled_on or "",
		"ValidDate": format_day(entry["creation"]),
		**get_currency_columns(currency, amount, data),
	}


# --- Reading the database ---


def get_fec_data(company, fiscal_year):
	company_doc = frappe.get_doc("Company", company)
	year = frappe.get_doc("Fiscal Year", fiscal_year)
	if year.get("companies") and company not in [row.company for row in year.companies]:
		frappe.throw(_("Fiscal Year {0} is not used by {1}").format(fiscal_year, company))

	until_year_end = {"company": company, "posting_date": ["<=", year.year_end_date]}
	gl_entries = frappe.get_all(
		"GL Entry",
		filters=until_year_end,
		fields=[
			"name",
			"creation",
			"posting_date",
			"account",
			"account_currency",
			"transaction_currency",
			"party_type",
			"party",
			"voucher_type",
			"voucher_no",
			"against_voucher_type",
			"against_voucher",
			"debit",
			"credit",
			"debit_in_account_currency",
			"credit_in_account_currency",
			"debit_in_transaction_currency",
			"credit_in_transaction_currency",
			"finance_book",
			"is_cancelled",
			"remarks",
			"accounting_entry_number",
			"accounting_journal",
		],
		limit_page_length=0,
	)

	# Entries of another finance book (e.g. group reporting) are not part of the legal accounts
	books = (None, "", company_doc.get("default_finance_book"))
	legal_entries = [entry for entry in gl_entries if entry.finance_book in books]
	warnings = get_year_warnings(company, year)
	if len(legal_entries) < len(gl_entries):
		excluded = {entry.finance_book for entry in gl_entries if entry.finance_book not in books}
		warnings.append(f"Entries of these finance books are left out: {list_some(excluded)}")

	return {
		"company": {
			"siret": company_doc.get("siret"),
			"default_currency": company_doc.default_currency,
			"account_code_length": company_doc.get("account_code_length"),
		},
		"year_start": year.year_start_date,
		"year_end": year.year_end_date,
		"gl_entries": legal_entries,
		"payment_ledger": frappe.get_all(
			"Payment Ledger Entry",
			filters={**until_year_end, "delinked": 0, "docstatus": 1},
			fields=[
				"creation",
				"posting_date",
				"account",
				"party",
				"against_voucher_type",
				"against_voucher_no",
				"amount_in_account_currency",
				"delinked",
			],
			limit_page_length=0,
		),
		"accounts": frappe.get_all(
			"Account",
			filters={"company": company},
			fields=["name", "account_number", "account_name", "account_currency", "report_type", "is_group"],
			limit_page_length=0,
		),
		"journals": {
			journal.name: journal.journal_name
			for journal in frappe.get_all(
				"Accounting Journal", filters={"company": company}, fields=["name", "journal_name"]
			)
		},
		"parties": get_party_names(legal_entries),
		"bill_dates": dict(
			frappe.get_all(
				"Purchase Invoice",
				filters={"company": company, "docstatus": ["!=", 0]},
				fields=["name", "bill_date"],
				as_list=True,
				limit_page_length=0,
			)
		),
		"warnings": warnings,
	}


def get_party_names(entries):
	names = {}
	for party_type, field in PARTY_NAME_FIELDS.items():
		parties = {entry.party for entry in entries if entry.party_type == party_type and entry.party}
		if parties:
			for name, label in frappe.get_all(
				party_type,
				filters={"name": ["in", list(parties)]},
				fields=["name", field],
				as_list=True,
				limit_page_length=0,
			):
				names[(party_type, name)] = label
	return names


def get_year_warnings(company, year):
	warnings = []
	if format_day(year.year_end_date) >= format_day(frappe.utils.nowdate()):
		warnings.append("This fiscal year is not finished: the file is provisional.")

	for doctype in ("Sales Invoice", "Purchase Invoice", "Payment Entry", "Journal Entry"):
		drafts = frappe.db.count(
			doctype,
			{
				"company": company,
				"docstatus": 0,
				"posting_date": ["between", [year.year_start_date, year.year_end_date]],
			},
		)
		if drafts:
			warnings.append(f"{drafts} draft {doctype} in this year are not in the file.")

	return warnings


# --- Called from the Fiscal Year form ---


def make_fec(company, fiscal_year):
	frappe.only_for("Accounts Manager")
	frappe.has_permission("Company", "read", company, throw=True)
	try:
		return build_fec(get_fec_data(company, fiscal_year))
	except FecError as error:
		frappe.throw(
			"<br>".join(frappe.utils.escape_html(line) for line in error.errors),
			title=_("The FEC cannot be exported"),
		)


@frappe.whitelist()
def check_fec(company: str, fiscal_year: str):
	"""Totals and warnings, shown before the download."""
	result = make_fec(company, fiscal_year)
	return {key: result[key] for key in ("filename", "warnings", "lines", "debit", "credit")}


@frappe.whitelist()
def download_fec(company: str, fiscal_year: str):
	result = make_fec(company, fiscal_year)
	frappe.response["filename"] = result["filename"]
	frappe.response["filecontent"] = result["content"].encode("utf-8")
	frappe.response["type"] = "download"
