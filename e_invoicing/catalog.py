"""Catalog data for the company website. The website has its own design: this only gives data.

	GET /api/method/e_invoicing.catalog.get_catalog?offer=rental
	Authorization: token <api_key>:<api_secret>

	{"message": {"currency": "EUR", "prices_include_vat": false, "items": [{
		"id": "a1b2c3", "name": "CL5", "brand": "Yamaha", "offer": "rental", "category": "Consoles",
		"type": {"fr": "Console numérique", "en": "Digital mixing console"},
		"description": {"fr": "..."}, "price": 150.0, "photo": "/files/cl5.png"
	}]}}

`name`, `brand` and `type` have the format of the website's equipment list. `price` is without VAT, for one
day if the offer is "rental", and null when it must be "on request". `items` is in display order.

The key belongs to a user whose only role is ROLE, and stays on the website's server. That role has no
access to the Catalog Item table itself: only what `get_catalog` returns can leave the ERP, so a hidden
price must never be part of it.
"""

import re

import frappe
from frappe.utils import flt, getdate, strip_html

from e_invoicing.renting_price import PRICE_LIST as RENTING_PRICE_LIST

ROLE = "Catalogue Site Web"
RENTAL = "Location"
OFFERS = {RENTAL: "rental", "Vente": "sale"}


@frappe.whitelist(methods=["GET"])
def get_catalog(offer=None):
	"""Return the published entries, all of them or only "rental" or "sale"."""
	frappe.only_for((ROLE, "System Manager"))

	rows = frappe.get_all(
		"Catalog Item",
		filters={"published": 1},
		fields=[
			*("name", "title", "brand", "type_fr", "type_en", "category", "offer", "item", "price"),
			*("hide_price", "photo", "description_fr", "description_en"),
		],
		order_by="position asc, title asc",
	)
	items = [get_entry(row) for row in rows if not offer or OFFERS[row.offer] == offer]
	return {"currency": "EUR", "prices_include_vat": False, "items": items}


def get_entry(row):
	return {
		"id": row.name,
		"name": row.title,
		"brand": row.brand or "",
		"type": localized(row.type_fr, row.type_en),
		"category": row.category or "",
		"description": localized(to_text(row.description_fr), to_text(row.description_en)),
		"offer": OFFERS[row.offer],
		"price": get_price(row),
		"photo": get_public_photo(row.photo),
	}


def localized(french, english):
	texts = {"fr": (french or "").strip(), "en": (english or "").strip()}
	return {language: text for language, text in texts.items() if text}


def to_text(html):
	lines = strip_html(re.sub(r"<br\s*/?>|</(?:p|div|li|h\d)>", "\n", html or "")).splitlines()
	return "\n".join(line.strip() for line in lines if line.strip())


def get_public_photo(url):
	url = url or ""
	return url if url.startswith(("/files/", "https://")) else None


def get_price(row):
	"""Return the price without VAT, or None for "price on request"."""
	if row.hide_price:
		return None
	return flt(row.price) or get_item_price(row.item, row.offer) or None


def get_item_price(item, offer):
	if not item:
		return 0
	price_list = (
		RENTING_PRICE_LIST
		if offer == RENTAL
		else frappe.db.get_single_value("Selling Settings", "selling_price_list") or "Standard Selling"
	)
	today = getdate()
	prices = frappe.get_all(
		"Item Price",
		filters={"item_code": item, "price_list": price_list, "selling": 1, "currency": "EUR"},
		fields=["price_list_rate", "customer", "valid_from", "valid_upto"],
		order_by="valid_from desc, modified desc",
	)
	for price in prices:
		# A price negotiated with one customer is not public
		if price.customer:
			continue
		if price.valid_from and getdate(price.valid_from) > today:
			continue
		if price.valid_upto and getdate(price.valid_upto) < today:
			continue
		return flt(price.price_list_rate)
	return 0
