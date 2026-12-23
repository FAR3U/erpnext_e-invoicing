"""Tests of the catalog data for the website. They need no database."""

import json
import re
import unittest
from datetime import date
from unittest.mock import patch

import frappe

from e_invoicing import catalog


class TestCatalog(unittest.TestCase):
	def get_items(self, prices=(), offer=None, **values):
		row = frappe._dict(
			{
				"name": "a1",
				"title": "CL5",
				"brand": "Yamaha",
				"type_fr": "Console numérique",
				"type_en": "Digital mixing console",
				"category": "Consoles",
				"photo": "/files/cl5.png",
				"description_fr": "<div><p>72 voies</p><p>Flight-case<br>compris</p></div>",
				"description_en": None,
				"offer": "Location",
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
			patch.object(catalog.frappe, "only_for") as self.only_for,
			patch.object(catalog.frappe, "db") as db,
			patch.object(catalog, "strip_html", lambda value: re.sub("<[^>]+>", "", value)),
			patch.object(
				catalog,
				"getdate",
				lambda value=None: date.fromisoformat(value) if value else date(2026, 12, 23),
			),
		):
			db.get_single_value.return_value = "Standard Selling"
			return catalog.get_catalog(offer)["items"]

	def test_entry(self):
		self.assertEqual(
			self.get_items(price=150.0),
			[
				{
					"id": "a1",
					"name": "CL5",
					"brand": "Yamaha",
					"type": {"fr": "Console numérique", "en": "Digital mixing console"},
					"category": "Consoles",
					"description": {"fr": "72 voies\nFlight-case\ncompris"},
					"offer": "rental",
					"price": 150.0,
					"photo": "/files/cl5.png",
				}
			],
		)

	def test_only_the_website_role_can_read(self):
		self.get_items()
		self.only_for.assert_called_once_with(("Catalogue Site Web", "System Manager"))

	def test_offer_filter(self):
		self.assertEqual(len(self.get_items(offer="rental")), 1)
		self.assertEqual(self.get_items(offer="sale"), [])

	def test_price_of_the_item_when_the_entry_has_none(self):
		self.assertEqual(self.get_items([{"price_list_rate": 30.0}])[0]["price"], 30.0)
		self.assertEqual(self.price_list, "Standard Renting")

	def test_sale_uses_the_selling_price(self):
		row = frappe._dict(item="ITEM-1", offer="Vente", price=0, hide_price=0)
		with (
			patch.object(catalog.frappe, "db") as db,
			patch.object(catalog.frappe, "get_all", return_value=[]) as get_all,
			patch.object(catalog, "getdate", return_value=date(2026, 12, 23)),
		):
			db.get_single_value.return_value = "Standard Selling"
			self.assertIsNone(catalog.get_price(row))
		self.assertEqual(get_all.call_args[1]["filters"]["price_list"], "Standard Selling")

	def test_hidden_price_never_leaves_the_erp(self):
		items = self.get_items([{"price_list_rate": 987.0}], price=654.0, hide_price=1)
		self.assertIsNone(items[0]["price"])
		self.assertNotIn("987", json.dumps(items))
		self.assertNotIn("654", json.dumps(items))

	def test_customer_expired_and_future_prices_are_not_given(self):
		prices = [
			{"price_list_rate": 1.0, "customer": "C"},
			{"price_list_rate": 2.0, "valid_upto": "2026-12-22"},
			{"price_list_rate": 3.0, "valid_from": "2026-12-24"},
		]
		self.assertIsNone(self.get_items(prices)[0]["price"])
		self.assertEqual(self.get_items([*prices, {"price_list_rate": 4.0}])[0]["price"], 4.0)

	def test_private_photo_is_left_out(self):
		self.assertIsNone(self.get_items(photo="/private/files/a.jpg")[0]["photo"])
		self.assertIsNone(self.get_items(photo=None)[0]["photo"])
