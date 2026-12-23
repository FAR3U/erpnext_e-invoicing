"""Send submitted sales invoices to Pennylane, our approved e-invoicing platform (plateforme agréée).

1. The button imports the Factur-X into Pennylane, without sending it.
2. A background job waits until Pennylane has checked the file, compares the amounts, then asks
   Pennylane to send it to the customer's platform.
3. Every hour, the statuses are updated, and sendings that were interrupted continue.

A sent invoice cannot be taken back. So the Pennylane number is committed as soon as it is known, and an
import whose answer was lost is searched for in Pennylane before trying again.

API: https://pennylane.readme.io/reference/createcustomerinvoiceeinvoiceimport
"""

import json
import time
from decimal import Decimal, InvalidOperation

import frappe
import requests
from frappe.utils import add_days, add_to_date, get_datetime, now_datetime
from frappe.utils.file_lock import LockTimeoutError
from frappe.utils.password import get_decrypted_password
from frappe.utils.synchronization import filelock

from e_invoicing import utils

API_URL = "https://app.pennylane.com/api/external/v2"
SETTINGS = "Pennylane Settings"

# Our own statuses, until Pennylane gives one
IMPORTING = "Import en cours"
CHECKING = "En vérification"
INVALID = "Non conforme"
ERROR = "Erreur d'envoi"
SENDING = "Envoi demandé"

PLATFORM_STATUSES = {
	"submitted": "Déposée",
	"sent": "Transmise",
	"approved": "Reçue par la plateforme du client",
	"accepted": "Acceptée par le client",
	"rejected": "Rejetée",
	"refused": "Refusée par le client",
	"in_dispute": "En litige",
	"partially_collected": "Partiellement encaissée",
	"collected": "Encaissée",
}
NOT_DELIVERED = (PLATFORM_STATUSES["rejected"], PLATFORM_STATUSES["refused"])
FINAL_STATUSES = (INVALID, *NOT_DELIVERED, PLATFORM_STATUSES["collected"])

# After an import without an answer, leave Pennylane the time to read the file before trying again
RETRY_IMPORT_MINUTES = 5
CHECK_ATTEMPTS = 12
CHECK_SECONDS = 10
FOLLOW_UP_DAYS = 120


class PennylaneError(Exception):
	"""Pennylane refused the request. The message can be shown to the user."""

	def __init__(self, message, status_code=None):
		super().__init__(message)
		self.status_code = status_code


class PennylaneUnavailable(PennylaneError):
	"""No usable answer: we do not know whether Pennylane did what we asked."""


# --- API ---


class Pennylane:
	def __init__(self, token):
		self.token = token

	def request(self, method, path, **kwargs):
		try:
			response = requests.request(
				method,
				f"{API_URL}/{path}",
				headers={"Authorization": f"Bearer {self.token}", "Accept": "application/json"},
				timeout=(10, 60),
				allow_redirects=False,
				**kwargs,
			)
		except requests.RequestException:
			# "from None": the original error holds the request, with the token
			raise PennylaneUnavailable("Pennylane ne répond pas.") from None

		code = response.status_code
		if 200 <= code < 300:
			if code == 204:
				return {}
			try:
				return response.json()
			except ValueError:
				raise PennylaneUnavailable("Réponse de Pennylane illisible.", code) from None
		if code == 401:
			raise PennylaneError("Le jeton d'accès Pennylane est refusé ou a expiré.", code)
		if code == 403:
			raise PennylaneError(
				"Le jeton d'accès Pennylane n'a pas le droit d'écrire les factures clients.", code
			)
		if code == 429:
			raise PennylaneError("Trop de demandes à Pennylane. Réessayez dans une minute.", code)
		if code >= 500 or code < 400:
			raise PennylaneUnavailable(f"Pennylane est indisponible (erreur {code}).", code)
		raise PennylaneError(f"Pennylane a refusé la demande : {get_error(response)}", code)

	def get_account(self):
		return self.request("GET", "me").get("company") or {}

	def find_invoice(self, number):
		filters = [{"field": "invoice_number", "operator": "eq", "value": number}]
		answer = self.request("GET", "customer_invoices", params={"filter": json.dumps(filters)})
		return next((row for row in answer.get("items") or [] if row.get("invoice_number") == number), None)

	def get_invoice(self, pennylane_id):
		return self.request("GET", f"customer_invoices/{pennylane_id}")

	def import_invoice(self, file_name, content):
		"""Import without sending: `send_to_pa` would send the file before it is checked."""
		answer = self.request(
			"POST",
			"customer_invoices/e_invoices/imports",
			files={"file": (file_name, content, "application/pdf")},
			data={"send_to_pa": "false"},
		)
		if not answer.get("id"):
			raise PennylaneUnavailable("Pennylane n'a pas donné le numéro de la facture importée.")
		return answer["id"]

	def send_invoice(self, pennylane_id):
		self.request("POST", f"customer_invoices/{pennylane_id}/send_to_pa")


def get_error(response):
	try:
		body = response.json()
	except ValueError:
		body = None
	if isinstance(body, dict):
		text = " - ".join(str(body[key]) for key in ("error", "message") if body.get(key))
		if text:
			return text[:500]
	return f"erreur {response.status_code}"


# --- Settings and account ---


def get_client():
	token = get_decrypted_password(SETTINGS, SETTINGS, "token", raise_exception=False)
	if not token:
		raise PennylaneError("Le jeton d'accès manque dans les réglages « Pennylane Settings ».")
	# A test site restored from a backup of the real one must not send real invoices
	if frappe.db.get_single_value(SETTINGS, "site") != frappe.local.site:
		raise PennylaneError(
			"Le jeton d'accès Pennylane a été enregistré sur un autre site. Saisissez-le à nouveau dans « Pennylane Settings »."
		)
	return Pennylane(token)


def get_account(client, company):
	"""Return the Pennylane company of the token. Refuse the account of another company."""
	account = client.get_account()
	number = str(account.get("reg_no") or "")
	is_test = number.startswith("sandbox")
	siren = utils.get_siren(frappe.db.get_value("Company", company, "siret"))
	if not account.get("id") or not (is_test or (siren and utils.get_siren(number) == siren)):
		raise PennylaneError(
			f"Le compte Pennylane « {account.get('name') or '?'} » n'a pas le même SIREN que la société {company}."
		)
	return frappe._dict(id=str(account["id"]), name=account.get("name"), is_test=is_test)


# --- Rules ---


def get_problems(doc):
	"""Reasons why the invoice cannot go through French e-invoicing."""
	problems = []
	if doc.docstatus != 1:
		problems.append("La facture doit être validée.")
	if doc.get("is_opening") == "Yes":
		problems.append("C'est une facture d'ouverture.")
	if doc.get("is_down_payment_invoice"):
		problems.append("Les factures d'acompte ne sont pas prises en charge.")
	if doc.currency != "EUR":
		problems.append("Seules les factures en euros sont prises en charge.")

	seller, buyer = utils.get_seller(doc), utils.get_buyer(doc)
	if not seller.siren:
		problems.append("Le SIRET de la société manque ou n'a pas 14 chiffres.")
	if frappe.db.get_value("Customer", doc.customer, "customer_type") == "Individual":
		problems.append("Le client est un particulier : la facture électronique ne concerne que les entreprises.")
	elif buyer.address.country != "FR":
		problems.append("Le client n'est pas en France : la facture électronique ne le concerne pas.")
	elif not buyer.siren:
		problems.append("Le SIRET ou le SIREN du client manque ou n'a pas le bon nombre de chiffres.")
	return problems


def is_locked(doc):
	"""True once Pennylane has the invoice for real, or may have it: its file must not change any more."""
	status = doc.get("custom_pennylane_status")
	if doc.get("custom_pennylane_test") or status == INVALID:
		return False
	# Without a number, an import without an answer may still have worked
	return bool(doc.get("custom_pennylane_id")) or status == IMPORTING


def block_cancel(doc, method=None):
	"""before_cancel of Sales Invoice: the customer has the invoice, only a credit note can correct it."""
	status = doc.get("custom_pennylane_status")
	if is_locked(doc) and status not in NOT_DELIVERED:
		frappe.throw(
			f"Cette facture a été transmise à Pennylane (statut : {status}). Créez un avoir au lieu de l'annuler.",
			title="Pennylane",
		)


def matches(doc, invoice):
	"""True if Pennylane read the same number and total as ours. Credit notes may have either sign."""
	try:
		amount = abs(Decimal(str(invoice.get("currency_amount"))))
	except InvalidOperation:
		return False
	return (
		invoice.get("invoice_number") == doc.name
		and abs(amount - abs(utils.money(doc.grand_total))) <= Decimal("0.05")
	)


# --- State ---


def set_state(doc, status, message="", **values):
	"""Save the state at once: what Pennylane has done must survive an error of ours."""
	previous = doc.get("custom_pennylane_status")
	doc.db_set(
		{
			"custom_pennylane_status": status,
			"custom_pennylane_message": message,
			**{f"custom_pennylane_{key}": value for key, value in values.items()},
		},
		notify=True,
	)
	if status and status not in (previous, IMPORTING):
		test = " (compte de test)" if doc.get("custom_pennylane_test") else ""
		doc.add_comment("Info", utils.clean(f"Pennylane{test} : {status}. {message}".strip()))
	frappe.db.commit()


def lock(name):
	return filelock("pennylane_" + frappe.scrub(name).replace("/", "_"), timeout=30)


def reload_invoice(name):
	# A commit first: the current transaction may still see the data from before the lock
	frappe.db.commit()
	return frappe.get_doc("Sales Invoice", name)


# --- Steps ---


def import_invoice(doc, client, account):
	"""Give the invoice a Pennylane number, once."""
	existing = client.find_invoice(doc.name)
	if existing:
		if not existing.get("factur_x") or not matches(doc, existing):
			raise PennylaneError(
				f"Une autre facture {doc.name} existe déjà dans Pennylane, avec un montant ou un format différent."
			)
		set_state(
			doc,
			CHECKING,
			id=str(existing["id"]),
			company=account.id,
			test=int(account.is_test),
			sent_on=now_datetime(),
		)
		return

	started = doc.get("custom_pennylane_sent_on")
	if doc.get("custom_pennylane_status") == IMPORTING and started:
		if get_datetime(started) > add_to_date(now_datetime(), minutes=-RETRY_IMPORT_MINUTES):
			raise PennylaneError(
				f"Le dernier import n'a pas reçu de réponse. Attendez {RETRY_IMPORT_MINUTES} minutes avant de réessayer."
			)

	content = utils.build_factur_x_pdf(doc)
	file = utils.save_factur_x_pdf(doc, content)
	# Saves the file too: what we keep is exactly what Pennylane receives
	set_state(
		doc,
		IMPORTING,
		id=None,
		company=account.id,
		test=int(account.is_test),
		sent_on=now_datetime(),
	)
	try:
		pennylane_id = client.import_invoice(file.file_name, content)
	except PennylaneUnavailable as error:
		set_state(doc, IMPORTING, str(error))
		raise
	except PennylaneError as error:
		set_state(doc, ERROR, str(error))
		raise
	set_state(doc, CHECKING, id=str(pennylane_id))


def advance(doc, client):
	"""Read the invoice in Pennylane, and send it if it is ready. Return False to look again soon."""
	pennylane_id = doc.custom_pennylane_id
	try:
		invoice = client.get_invoice(pennylane_id)
	except PennylaneError as error:
		if error.status_code == 404 and doc.custom_pennylane_status in (CHECKING, ERROR):
			set_state(doc, ERROR, "La facture n'existe plus dans Pennylane.", id=None)
			return True
		raise

	platform = invoice.get("e_invoicing") or {}
	if platform.get("status"):
		status = PLATFORM_STATUSES.get(platform["status"], platform["status"])
		message = str(platform.get("reason") or "")[:500]
		if (status, message) != (doc.custom_pennylane_status, doc.get("custom_pennylane_message") or ""):
			set_state(doc, status, message)
		return True

	if doc.custom_pennylane_status != CHECKING:
		return True

	validation = invoice.get("schematron_validation_status")
	if validation == "invalid":
		set_state(
			doc,
			INVALID,
			"Pennylane a refusé le fichier. Rien n'a été envoyé au client. Le détail est dans Pennylane.",
		)
		return True
	if validation != "valid":
		return False
	if not matches(doc, invoice):
		set_state(doc, ERROR, "Pennylane a lu un autre numéro ou un autre total. Rien n'a été envoyé.")
		return True

	try:
		client.send_invoice(pennylane_id)
	except PennylaneUnavailable:
		return False
	except PennylaneError as error:
		# 409: not ready yet. 429: too many requests.
		if error.status_code in (409, 429):
			return False
		set_state(doc, ERROR, str(error))
		return True
	set_state(doc, SENDING, sent_on=now_datetime())
	return True


# --- Called by Frappe ---


@frappe.whitelist(methods=["POST"])
def prepare(name):
	"""Check everything that can be checked before the user confirms."""
	doc = frappe.get_doc("Sales Invoice", name)
	doc.check_permission("submit")
	problems = get_problems(doc)
	if problems:
		show_error("<br>".join(utils.clean(problem) for problem in problems))
	try:
		# The XML refuses the invoices it cannot describe
		utils.get_invoice_xml_content(doc)
		account = get_account(get_client(), doc.company)
	except (PennylaneError, utils.FacturXError) as error:
		show_error(utils.clean(error))
	return {"account": account.name, "is_test": account.is_test}


@frappe.whitelist(methods=["POST"])
def send(name):
	"""Import the invoice into Pennylane. The background job then sends it."""
	frappe.get_doc("Sales Invoice", name).check_permission("submit")
	try:
		with lock(name):
			start(reload_invoice(name))
	except (PennylaneError, utils.FacturXError) as error:
		show_error(utils.clean(error))
	except LockTimeoutError:
		show_error("Un envoi de cette facture est déjà en cours.")

	frappe.enqueue(
		"e_invoicing.pennylane.finish",
		queue="default",
		timeout=300,
		job_id=f"pennylane_{name}",
		deduplicate=True,
		name=name,
	)


def start(doc):
	problems = get_problems(doc)
	if problems:
		raise PennylaneError(" ".join(problems))

	client = get_client()
	account = get_account(client, doc.company)
	status, pennylane_id = doc.get("custom_pennylane_status"), doc.get("custom_pennylane_id")

	if doc.get("custom_pennylane_company") not in (None, "", account.id) and status:
		if not doc.get("custom_pennylane_test"):
			raise PennylaneError("Cette facture a déjà été transmise à un autre compte Pennylane.")
		# What was done in a test account does not count
		set_state(doc, "", id=None, company=None, test=0, sent_on=None)
		status = pennylane_id = None

	if pennylane_id and status == INVALID:
		try:
			client.get_invoice(pennylane_id)
		except PennylaneError as error:
			if error.status_code != 404:
				raise
			pennylane_id = None
		else:
			raise PennylaneError(
				"Supprimez d'abord la facture non conforme dans Pennylane, puis envoyez-la à nouveau."
			)
	elif pennylane_id and status == ERROR:
		set_state(doc, CHECKING)
	elif pennylane_id and status != CHECKING:
		raise PennylaneError(f"Cette facture a déjà été envoyée (statut : {status}).")

	if not pennylane_id:
		import_invoice(doc, client, account)


def finish(name):
	"""Background job: wait for the check of the file, then send. The hourly job takes over if it is long."""
	client = get_client()
	for attempt in range(CHECK_ATTEMPTS):
		if attempt:
			time.sleep(CHECK_SECONDS)
		if advance_safely(name, client):
			return


def advance_safely(name, client):
	try:
		with lock(name):
			doc = reload_invoice(name)
			return not doc.get("custom_pennylane_id") or advance(doc, client)
	except (PennylaneUnavailable, LockTimeoutError):
		return False
	except PennylaneError as error:
		if error.status_code == 429:
			return False
		frappe.log_error(title=f"Pennylane: {name}"[:140], message=str(error))
		frappe.db.commit()
		return True


@frappe.whitelist(methods=["POST"])
def refresh_status(name):
	doc = frappe.get_doc("Sales Invoice", name)
	doc.check_permission("submit")
	try:
		client = get_client()
		check_same_account(client, doc)
		with lock(name):
			doc = reload_invoice(name)
			if doc.get("custom_pennylane_id"):
				advance(doc, client)
	except PennylaneError as error:
		show_error(utils.clean(error))


def check_same_account(client, doc):
	if get_account(client, doc.company).id != doc.get("custom_pennylane_company"):
		raise PennylaneError("Cette facture est dans un autre compte Pennylane que celui des réglages.")


def refresh_all():
	"""Hourly job. The numbers of another account (test or real) would point to other invoices."""
	if not get_decrypted_password(SETTINGS, SETTINGS, "token", raise_exception=False):
		return
	try:
		client = get_client()
		account_id = str(client.get_account().get("id") or "")
	except PennylaneError as error:
		frappe.log_error(title="Pennylane", message=str(error))
		return

	names = frappe.get_all(
		"Sales Invoice",
		filters={
			"custom_pennylane_id": ["is", "set"],
			"custom_pennylane_company": account_id,
			"custom_pennylane_status": ["not in", FINAL_STATUSES],
			"custom_pennylane_sent_on": [">", add_days(now_datetime(), -FOLLOW_UP_DAYS)],
		},
		pluck="name",
	)
	for name in names:
		advance_safely(name, client)
		# Pennylane accepts 25 requests every 5 seconds
		time.sleep(0.5)


def show_error(message):
	frappe.throw(message, title="Pennylane")
