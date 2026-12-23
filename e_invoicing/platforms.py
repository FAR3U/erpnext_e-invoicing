"""Send invoices through the approved platform (plateforme agréée) chosen in Factur-X Settings.

This module holds what is the same for every platform: which invoices can be sent, their state, the lock
and the ban on cancelling. A platform is a Python module, registered in the hooks of any app:

	e_invoicing_platforms = {"My Platform": "my_app.my_platform"}

The module has these functions. They raise PlatformError with a message for the user:

	get_connection(company)  Check the access. Return a dict with `account` (its name) and `is_test`.
	start(doc)               Hand the invoice over, and save its state with `set_state` at each step.
	finish(name)             Background job after `start`: wait, check, send.
	refresh(doc)             Update the status of one invoice.
	refresh_all()            Hourly job: update the invoices in progress. Return at once if not set up.

`start` and `refresh` run while the invoice is locked. `finish` and `refresh_all` must use `lock` themselves.
See pennylane.py for an example. Without a platform, users download the Factur-X and send it themselves.
"""

import frappe
from frappe.utils.file_lock import LockTimeoutError
from frappe.utils.synchronization import filelock

from e_invoicing import utils

# Statuses until the platform gives one. sales_invoice.js uses the same texts.
IMPORTING = "Import en cours"
CHECKING = "En vérification"
INVALID = "Non conforme"
ERROR = "Erreur d'envoi"
SENDING = "Envoi demandé"

# Statuses after which the customer does not have the invoice
REJECTED = "Rejetée"
REFUSED = "Refusée par le client"
NOT_DELIVERED = (REJECTED, REFUSED)


class PlatformError(Exception):
	"""The platform refused the request, or cannot be used. The message can be shown to the user."""


# --- Choice of the platform ---


def get_platforms():
	"""Return {name: path of the module}. With the same name twice, the last installed app wins."""
	return {name: paths[-1] for name, paths in (frappe.get_hooks("e_invoicing_platforms") or {}).items()}


def get_module(platform):
	path = get_platforms().get(platform)
	if not path:
		raise PlatformError(f"La plateforme « {platform} » n'est pas installée sur ce site.")
	return frappe.get_module(path)


def get_chosen_platform():
	return frappe.get_cached_doc(utils.SETTINGS).get("platform") or ""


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
		problems.append(
			"Le client est un particulier : la facture électronique ne concerne que les entreprises."
		)
	elif buyer.address.country != "FR":
		problems.append("Le client n'est pas en France : la facture électronique ne le concerne pas.")
	elif not buyer.siren:
		problems.append("Le SIRET ou le SIREN du client manque ou n'a pas le bon nombre de chiffres.")
	return problems


def is_locked(doc):
	"""True once a platform has the invoice for real, or may have it: its file must not change any more."""
	status = doc.get("custom_platform_status")
	if doc.get("custom_platform_test") or status == INVALID:
		return False
	# Without a number, an import without an answer may still have worked
	return bool(doc.get("custom_platform_id")) or status == IMPORTING


def block_cancel(doc, method=None):
	"""before_cancel of Sales Invoice: the customer has the invoice, only a credit note can correct it."""
	status = doc.get("custom_platform_status")
	if is_locked(doc) and status not in NOT_DELIVERED:
		show_error(
			f"Cette facture a été transmise à {utils.clean(doc.get('custom_platform_name'))} "
			f"(statut : {utils.clean(status)}). Créez un avoir au lieu de l'annuler."
		)


# --- State ---


def set_state(doc, status, message="", **values):
	"""Save the state at once: what the platform has done must survive an error of ours."""
	previous = doc.get("custom_platform_status")
	doc.db_set(
		{
			"custom_platform_status": status,
			"custom_platform_message": message,
			**{f"custom_platform_{key}": value for key, value in values.items()},
		},
		notify=True,
	)
	if status and status not in (previous, IMPORTING):
		test = " (compte de test)" if doc.get("custom_platform_test") else ""
		text = f"{doc.get('custom_platform_name')}{test} : {status}. {message}"
		doc.add_comment("Info", utils.clean(text))
	frappe.db.commit()


def lock(name):
	return filelock("e_invoice_" + frappe.scrub(name).replace("/", "_"), timeout=30)


def reload_invoice(name):
	# A commit first: the current transaction may still see the data from before the lock
	frappe.db.commit()
	return frappe.get_doc("Sales Invoice", name)


def leave_other_platform(doc, platform):
	"""Forget what another platform did with the invoice, unless it was sent for real."""
	previous = doc.get("custom_platform_name")
	if not previous or previous == platform:
		return
	if is_locked(doc):
		raise PlatformError(f"Cette facture a déjà été transmise par {previous}.")
	set_state(doc, "", name=None, id=None, company=None, test=0, sent_on=None)


# --- Called by Frappe ---


@frappe.whitelist()
def get_choices():
	"""Return the chosen platform and those that can be chosen, for the forms."""
	return {"platform": get_chosen_platform(), "platforms": sorted(get_platforms())}


@frappe.whitelist(methods=["POST"])
def prepare(name):
	"""Check everything that can be checked before the user confirms."""
	doc = frappe.get_doc("Sales Invoice", name)
	doc.check_permission("submit")
	platform = get_chosen_platform()
	if not platform:
		show_error("Choisissez d'abord une plateforme agréée dans « Factur-X Settings ».")
	try:
		problems = get_problems(doc)
		if problems:
			raise PlatformError(" ".join(problems))
		# The XML refuses the invoices it cannot describe
		utils.get_invoice_xml_content(doc)
		connection = get_module(platform).get_connection(doc.company)
	except (PlatformError, utils.FacturXError) as error:
		show_error(utils.clean(error))
	return {"platform": platform, "account": connection["account"], "is_test": connection["is_test"]}


@frappe.whitelist(methods=["POST"])
def send(name, platform):
	"""Hand the invoice over to the platform that the user confirmed."""
	frappe.get_doc("Sales Invoice", name).check_permission("submit")
	if not platform or platform != get_chosen_platform():
		show_error("La plateforme a changé dans les réglages. Rechargez la facture et recommencez.")
	try:
		module = get_module(platform)
		with lock(name):
			doc = reload_invoice(name)
			problems = get_problems(doc)
			if problems:
				raise PlatformError(" ".join(problems))
			leave_other_platform(doc, platform)
			module.start(doc)
	except (PlatformError, utils.FacturXError) as error:
		show_error(utils.clean(error))
	except LockTimeoutError:
		show_error("Un envoi de cette facture est déjà en cours.")

	frappe.enqueue(
		f"{get_platforms()[platform]}.finish",
		queue="default",
		timeout=300,
		job_id=f"e_invoice_{name}",
		deduplicate=True,
		name=name,
	)


@frappe.whitelist(methods=["POST"])
def refresh_status(name):
	"""Ask the platform that has the invoice, even if another one is chosen now."""
	frappe.get_doc("Sales Invoice", name).check_permission("submit")
	try:
		with lock(name):
			doc = reload_invoice(name)
			if doc.get("custom_platform_id"):
				get_module(doc.custom_platform_name).refresh(doc)
	except PlatformError as error:
		show_error(utils.clean(error))
	except LockTimeoutError:
		show_error("Un envoi de cette facture est déjà en cours.")


def refresh_all():
	"""Hourly job. Every platform, because invoices may still be in progress on the previous one."""
	for platform in get_platforms():
		try:
			get_module(platform).refresh_all()
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title=f"{platform}: statuts"[:140], message=frappe.get_traceback())
			frappe.db.commit()


def show_error(message):
	frappe.throw(message, title="Facturation électronique")
