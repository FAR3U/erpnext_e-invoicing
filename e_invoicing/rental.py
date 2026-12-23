"""Rental prices: base price of one day x a coefficient that depends on the number of days.

The form does the calculation (public/js/rental.js). This module checks the result when a draft is
saved, because a quick save, an import or a slow connection can store the price of one day, or the
price for the previous number of days.
"""

import math
from html import escape

import frappe
from frappe import _
from frappe.utils import flt, fmt_money

# Coefficient for 1, 2, 3... days. Keep identical to public/js/rental.js: test_rental.py compares them.
COEFFICIENTS = (
	*(1, 1.5, 2, 2.5, 3, 3.25, 3.5, 3.75, 4, 4.25),  # 1 to 10 days
	*(4.5, 4.75, 5, 5.25, 5.5, 5.75, 5.95, 6.15, 6.35, 6.5),  # 11 to 20
	*(6.65, 6.8, 6.95, 7.1, 7.25, 7.4, 7.55, 7.7, 7.85, 8),  # 21 to 30
	*(8.5, 9, 9.5, 10, 10.5, 11, 11.5, 12, 12.5, 13),  # 31 to 40
	*(13.5, 14, 14.5, 15, 15.5, 16, 16.5, 17, 17.5, 18),  # 41 to 50
	*(18.5, 19, 19.5, 20, 20.5, 21, 21.5, 22, 22.5, 23),  # 51 to 60
	*(23.5, 24, 24.5, 25, 25.5, 26, 26.5, 27, 27.5, 28),  # 61 to 70
)
LAST_DAY = len(COEFFICIENTS)
EXTRA_DAY = 0.4

SERVICE_GROUPS = ("Service", "Services")

# Set by ERPNext when a row is created from a row of another document
SOURCE_ROW_FIELDS = ("quotation_item", "so_detail", "dn_detail", "sales_invoice_item", "pos_invoice_item")


def get_coefficient(days):
	"""Return the coefficient. Part of a day is priced between the two neighbouring whole days."""
	days = flt(days)
	if days < 1:
		return days
	if days >= LAST_DAY:
		return round(COEFFICIENTS[-1] + (days - LAST_DAY) * EXTRA_DAY, 4)

	whole = math.floor(days)
	lower, upper = COEFFICIENTS[whole - 1], COEFFICIENTS[whole]
	return round(lower + (upper - lower) * (days - whole), 4)


def get_factor(row):
	"""Return what the base price is multiplied by. Services are charged for every day."""
	days = flt(row.get("custom_nombre_de_jours"))
	return days if row.get("item_group") in SERVICE_GROUPS else get_coefficient(days)


def get_expected_price(row):
	return flt(row.get("custom_tarif_base_location")) * get_factor(row)


def is_price_for(row, price):
	"""True if `price` is the calculated price, apart from rounding.

	The base price is stored rounded to the cent, and the factor multiplies that rounding.
	"""
	return abs(get_expected_price(row) - flt(price)) <= 0.01 + 0.005 * get_factor(row) + 1e-6


def check_rental_prices(doc, method=None):
	"""before_validate of Quotation, Sales Order and Sales Invoice.

	Replace a price that is evidently outdated. Any other difference is taken as the user's own
	price: it is kept, and shown in a message.
	"""
	if doc.docstatus != 0 or doc.get("is_return") or doc.get("is_consolidated"):
		return

	previous_doc = doc.get_doc_before_save()
	previous_rows = {row.name: row for row in previous_doc.get("items") or []} if previous_doc else {}

	corrected, different = [], []
	for row in doc.get("items") or []:
		if not is_rental_row(row) or is_price_for(row, row.price_list_rate):
			continue

		expected = flt(get_expected_price(row), row.precision("price_list_rate"))
		if is_outdated(doc, row, previous_rows.get(row.name)) and follows_price_list_rate(row):
			corrected.append(describe(doc, row, expected))
			row.price_list_rate = expected
			row.rate = flt(expected * (1 - flt(row.discount_percentage) / 100), row.precision("rate"))
		else:
			different.append(describe(doc, row, expected))

	if corrected:
		show(
			_("Prix de location recalculés selon le nombre de jours :"),
			corrected,
			alert=True,
			indicator="blue",
		)
	if different:
		show(
			_("Ces prix diffèrent du calcul de location. Ils ont été conservés :"),
			different,
			title=_("Prix de location à vérifier"),
			indicator="orange",
		)


def is_rental_row(row):
	return (
		flt(row.get("custom_tarif_base_location")) > 0
		and flt(row.get("custom_nombre_de_jours")) > 0
		# ERPNext fills an empty price later
		and row.get("price_list_rate") is not None
		and not row.get("pricing_rules")
		and not row.get("is_free_item")
		and not row.get("pos_invoice")
	)


def is_outdated(doc, row, previous):
	"""True if the price is certainly left over from before the last change of days or base price."""
	price = row.price_list_rate
	is_base_price = abs(flt(price) - flt(row.custom_tarif_base_location)) <= 0.01

	if not previous:
		# The price of a copied row was accepted in the source document
		is_copied = doc.get("amended_from") or any(row.get(field) for field in SOURCE_ROW_FIELDS)
		return is_base_price and not is_copied

	changed = any(
		flt(row.get(field)) != flt(previous.get(field))
		for field in ("custom_nombre_de_jours", "custom_tarif_base_location")
	)
	if not changed:
		return False

	if abs(flt(price) - flt(previous.get("price_list_rate"))) <= 0.01:
		# The price did not follow the change. It did not follow the calculation before either if manual.
		return is_price_for(previous, price)
	return is_base_price


def follows_price_list_rate(row):
	"""False if the user typed the final rate, or added a margin or a discount amount."""
	if flt(row.get("margin_rate_or_amount")):
		return False
	if not flt(row.get("rate")):
		return not flt(row.get("discount_amount")) or flt(row.discount_percentage) == 100
	rate = flt(row.price_list_rate) * (1 - flt(row.discount_percentage) / 100)
	return abs(flt(row.rate) - rate) <= 0.011


def describe(doc, row, expected):
	return _("Ligne {0}, {1} : {2} pour {3} jour(s), prix calculé {4}").format(
		row.idx,
		escape(str(row.get("item_name") or row.get("item_code") or "")),
		fmt_money(flt(row.price_list_rate), currency=doc.get("currency")),
		f"{flt(row.custom_nombre_de_jours):g}".replace(".", ","),
		fmt_money(expected, currency=doc.get("currency")),
	)


def show(heading, lines, **kwargs):
	frappe.msgprint("<br>".join([heading, *lines]), **kwargs)
