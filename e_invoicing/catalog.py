"""Public web catalog (/catalogue), from the published Catalog Items.

Visitors have no access to the Catalog Item table: only what `get_entries` returns reaches the page. A
hidden price must never be part of it.
"""

import frappe
from frappe.utils import flt, fmt_money, getdate, strip_html

from e_invoicing.renting_price import PRICE_LIST as RENTING_PRICE_LIST

RENTAL = "Location"


def get_entries():
	rows = frappe.get_all(
		"Catalog Item",
		filters={"published": 1},
		fields=["title", "category", "image", "description", "offer", "item", "price", "hide_price"],
		order_by="position asc, title asc",
	)
	return [
		frappe._dict(
			title=row.title,
			category=row.category or "Autres",
			image=get_public_image(row.image),
			description=strip_html(row.description or "").strip(),
			offer=row.offer,
			price=get_price_label(row),
		)
		for row in rows
	]


def get_public_image(url):
	url = url or ""
	return url if url.startswith(("/files/", "/assets/", "https://")) else None


def get_price_label(row):
	"""Return the price to show, or None for "price on request"."""
	if row.hide_price:
		return None
	price = flt(row.price) or get_item_price(row.item, row.offer)
	if not price:
		return None
	return f"{fmt_money(price, currency='EUR')} HT" + (" / jour" if row.offer == RENTAL else "")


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
