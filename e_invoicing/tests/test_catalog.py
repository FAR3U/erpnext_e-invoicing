"""Tests of the web catalog. They need no database."""

import unittest
from datetime import date
from unittest.mock import patch

import frappe

from e_invoicing import catalog


class TestCatalog(unittest.TestCase):
	def entries(self, prices=(), **values):
		row = frappe._dict(
			{
				"title": "Enceinte",
				"category": "Son",
				"image": "/files/enceinte.jpg",
				"description": "<p>Bois</p>",
				"offer": "Vente",
				"item": "ITEM-1",
				"price": 0,
				"hide_price": 0,
				**values,
			}
		)

		def get_all(doctype, **kwargs):
			if doctype == "Catalog Item":
				self.assertEqual(kwargs["filters"], {"published": 1})
				return [row]
			self.price_list = kwargs["filters"]["price_list"]
			return [frappe._dict(price) for price in prices]

		with (
			patch.object(catalog.frappe, "get_all", get_all),
			patch.object(catalog.frappe, "db") as db,
			patch.object(catalog, "fmt_money", lambda value, currency: f"{value:.2f} €"),
			patch.object(catalog, "strip_html", lambda value: value.replace("<p>", "").replace("</p>", "")),
			patch.object(
				catalog,
				"getdate",
				lambda value=None: date.fromisoformat(value) if value else date(2026, 12, 23),
			),
		):
			db.get_single_value.return_value = "Standard Selling"
			return catalog.get_entries()

	def test_price_of_the_entry_comes_first(self):
		entry = self.entries([{"price_list_rate": 80.0}], price=100.0)[0]
		self.assertEqual(entry.price, "100.00 € HT")
		self.assertEqual(entry.description, "Bois")

	def test_price_of_the_item(self):
		self.assertEqual(self.entries([{"price_list_rate": 80.0}])[0].price, "80.00 € HT")
		self.assertEqual(self.price_list, "Standard Selling")

	def test_rental_price_is_per_day(self):
		entry = self.entries([{"price_list_rate": 30.0}], offer="Location")[0]
		self.assertEqual(entry.price, "30.00 € HT / jour")
		self.assertEqual(self.price_list, "Standard Renting")

	def test_hidden_price_never_reaches_the_page(self):
		entry = self.entries([{"price_list_rate": 80.0}], price=100.0, hide_price=1)[0]
		self.assertIsNone(entry.price)
		self.assertNotIn("100", str(entry))
		self.assertNotIn("80", str(entry))

	def test_customer_expired_and_future_prices_are_not_shown(self):
		prices = [
			{"price_list_rate": 1.0, "customer": "C"},
			{"price_list_rate": 2.0, "valid_upto": "2026-12-22"},
			{"price_list_rate": 3.0, "valid_from": "2026-12-24"},
		]
		self.assertIsNone(self.entries(prices)[0].price)
		self.assertEqual(self.entries([*prices, {"price_list_rate": 4.0}])[0].price, "4.00 € HT")

	def test_private_photo_is_left_out(self):
		self.assertIsNone(self.entries(image="/private/files/a.jpg")[0].image)
		self.assertIsNone(self.entries(image=None)[0].image)
