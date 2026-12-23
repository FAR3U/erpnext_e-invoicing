"""Keep the "Standard Renting" price of an item in line with its Standard Renting Rate."""

import frappe
from frappe import _
from frappe.utils import flt, today

PRICE_LIST = "Standard Renting"
RATE_FIELD = "custom_standard_renting_rate"


def update_renting_price(doc, method=None):
	"""Item on_update: create or update the renting price, only when the rate itself has changed.

	Some prices differ from the item's rate on purpose or by history. An unrelated change to the item
	must not overwrite them.
	"""
	rate = flt(doc.get(RATE_FIELD))
	previous = doc.get_doc_before_save()
	if rate <= 0 or (previous and flt(previous.get(RATE_FIELD)) == rate):
		return

	# ERPNext refuses prices on template items
	if doc.get("has_variants") or not frappe.db.exists("Price List", {"name": PRICE_LIST, "enabled": 1}):
		return

	name = find_current_price(doc)
	if name:
		price = frappe.get_doc("Item Price", name)
		if flt(price.price_list_rate) == rate:
			return
		price.price_list_rate = rate
		price.save()
	else:
		frappe.get_doc(
			{
				"doctype": "Item Price",
				"item_code": doc.name,
				"price_list": PRICE_LIST,
				"uom": doc.stock_uom,
				"price_list_rate": rate,
			}
		).insert()

	frappe.msgprint(_("Prix de location mis à jour : {0}").format(rate), alert=True, indicator="green")


def find_current_price(doc):
	"""Return the general price in force today: no customer, batch or minimum quantity."""
	prices = frappe.get_all(
		"Item Price",
		filters={"item_code": doc.name, "price_list": PRICE_LIST},
		fields=["name", "uom", "customer", "batch_no", "packing_unit", "valid_from", "valid_upto"],
		order_by="valid_from desc, creation desc",
	)
	for price in prices:
		if price.customer or price.batch_no or price.packing_unit:
			continue
		if price.uom and price.uom != doc.stock_uom:
			continue
		if price.valid_from and str(price.valid_from) > today():
			continue
		if price.valid_upto and str(price.valid_upto) < today():
			continue
		return price.name
