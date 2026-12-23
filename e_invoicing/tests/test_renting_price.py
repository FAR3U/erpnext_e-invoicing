import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from jinja2.sandbox import SandboxedEnvironment

from e_invoicing import renting_price

FIXTURES = Path(__file__).parent.parent / "fixtures"


class Row(SimpleNamespace):
	def get(self, key, default=None):
		return getattr(self, key, default)

	def get_formatted(self, key):
		value = self.get(key)
		return f"{value:.2f} €" if isinstance(value, (int, float)) else (value or "")


def make_item(rate, previous_rate=None, **kwargs):
	previous = None if previous_rate is None else Row(custom_standard_renting_rate=previous_rate)
	values = {"name": "Regie Son", "stock_uom": "Unit", "custom_standard_renting_rate": rate}
	return Row(**{**values, **kwargs}, get_doc_before_save=lambda: previous)


def make_price(**kwargs):
	values = {"name": "PRICE-1", "uom": "Unit", "customer": None, "batch_no": None, "packing_unit": 0}
	return SimpleNamespace(**{**values, "valid_from": "2026-07-01", "valid_upto": None, **kwargs})


class TestRentingPrice(unittest.TestCase):
	def save(self, item, prices=(), current_rate=450.0):
		"""Run the hook. Return the frappe mock and the document it loaded or created."""
		price = MagicMock(price_list_rate=current_rate)
		with (
			patch.object(renting_price, "frappe") as frappe,
			patch.object(renting_price, "today", return_value="2026-12-23"),
		):
			frappe.get_all.return_value = list(prices)
			frappe.get_doc.return_value = price
			renting_price.update_renting_price(item)
		return frappe, price

	def test_unrelated_save_keeps_a_different_price(self):
		# item at 400, price list at 450
		frappe, _price = self.save(make_item(400.0, previous_rate=400.0), [make_price()])
		frappe.get_doc.assert_not_called()

	def test_changed_rate_updates_the_price(self):
		frappe, price = self.save(make_item(500.0, previous_rate=400.0), [make_price()])
		frappe.get_doc.assert_called_once_with("Item Price", "PRICE-1")
		self.assertEqual(price.price_list_rate, 500.0)
		price.save.assert_called_once()

	def test_new_item_creates_the_price(self):
		frappe, price = self.save(make_item(80.0))
		values = frappe.get_doc.call_args.args[0]
		self.assertEqual(
			(values["item_code"], values["price_list"], values["uom"], values["price_list_rate"]),
			("Regie Son", "Standard Renting", "Unit", 80.0),
		)
		price.insert.assert_called_once()

	def test_special_prices_are_not_changed(self):
		special = [
			make_price(customer="Client"),
			make_price(uom="Jour"),
			make_price(packing_unit=10),
			make_price(valid_from="2027-01-01"),
			make_price(valid_upto="2026-01-31"),
		]
		_frappe, price = self.save(make_item(500.0, previous_rate=400.0), special)
		price.save.assert_not_called()
		price.insert.assert_called_once()

	def test_no_rate_or_template_item_does_nothing(self):
		for item in (
			make_item(0.0, previous_rate=400.0),
			make_item(0.0),
			make_item(80.0, has_variants=1),
		):
			frappe, _price = self.save(item)
			frappe.get_doc.assert_not_called()


class TestPrintFormats(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		docs = json.loads((FIXTURES / "print_format.json").read_text(encoding="utf-8"))
		cls.formats = {doc["name"]: doc["html"] for doc in docs}

	def render(self, html, bank=None, company=None, **kwargs):
		values = {
			"item_code": "X",
			"item_name": "X",
			"item_group": "Services",
			"custom_affectation": None,
			"description": None,
			"qty": 1.0,
			"custom_nombre_de_jours": 1.0,
			"custom_tarif_base_location": 0.0,
			"price_list_rate": 0.0,
			"discount_percentage": 0.0,
			"rate": 0.0,
			"amount": 0.0,
		}
		item = Row(**{**values, **kwargs.pop("item")})
		doc = Row(
			**{
				"doctype": "Sales Invoice",
				"name": "F-TEST",
				"company": "Test",
				"company_address": None,
				"items": [item],
				"taxes": [],
				"discount_amount": 0.0,
				"grand_total": 1.0,
				**kwargs,
			}
		)
		values = {"Bank Account": bank, "Legal Form": "SAS, société par actions simplifiée"}
		frappe = SimpleNamespace(
			get_doc=lambda *args: Row(**{"legal_form": None, "capital": None, **(company or {})}),
			db=SimpleNamespace(get_value=lambda doctype, *args, **kwargs: values[doctype]),
		)
		return SandboxedEnvironment().from_string(html).render(doc=doc, frappe=frappe, letter_head="")

	def test_unit_price_falls_back_on_the_first_non_zero_amount(self):
		cases = (
			({"custom_tarif_base_location": 490.0, "price_list_rate": 980.0, "rate": 735.0}, "490.00 €"),
			({"price_list_rate": 65.0, "rate": 60.0}, "65.00 €"),
			({"rate": 350.0}, "350.00 €"),
		)
		for name, html in self.formats.items():
			for group in ("Services", "Backline"):
				for item, expected in cases:
					with self.subTest(format=name, group=group, item=item):
						page = self.render(html, item={"item_group": group, **item})
						self.assertIn(f'text-right">{expected}</td>', "".join(page.split("\n")).replace("  ", ""))

	def test_consumable_price_falls_back_on_the_rate(self):
		for name, html in self.formats.items():
			with self.subTest(format=name):
				self.assertIn("12.00 €", self.render(html, item={"item_group": "Consommable", "rate": 12.0}))

	def test_discount_is_printed_exactly(self):
		for name, html in self.formats.items():
			for group in ("Services", "Backline", "Consommable"):
				for value, expected in ((27.5, ">27.5%<"), (20.0, ">20%<"), (100.0, ">100%<")):
					with self.subTest(format=name, group=group, value=value):
						item = {"item_group": group, "discount_percentage": value, "rate": 1.0}
						self.assertIn(expected, self.render(html, item=item))

	def test_invoice_discount_is_shown_without_line_discount(self):
		for name, html in self.formats.items():
			with self.subTest(format=name):
				item = {"price_list_rate": 100.0, "rate": 100.0, "amount": 100.0}
				self.assertIn("Remise supplémentaire", self.render(html, item=item, discount_amount=10.0))
				self.assertNotIn("Remise supplémentaire", self.render(html, item=item))

	def test_bank_details_come_from_the_bank_account(self):
		bank = Row(bank="Test Bank", iban="FR7630006000011234567890189", swift_number="TESTFRPP")
		for name, html in self.formats.items():
			with self.subTest(format=name):
				page = self.render(html, item={}, bank=bank)
				for expected in ("Test Bank", "FR76 3000 6000 0112 3456 7890 189", "TESTFRPP"):
					self.assertIn(expected, page)
				page = self.render(html, item={}, bank=Row(bank="Test Bank", iban=None, swift_number=None))
				self.assertNotIn("Coordonnées Bancaires", page)
				self.assertEqual(page.count("<div"), page.count("</div>"))

	def test_legal_form_and_capital_come_from_the_company(self):
		for name, html in self.formats.items():
			with self.subTest(format=name):
				page = self.render(html, item={}, company={"legal_form": "5710", "capital": 1000.0})
				self.assertIn("SAS au capital de 1000.00 €", page)
				self.assertNotIn("au capital de", self.render(html, item={}))

	def test_legal_reference(self):
		for html in self.formats.values():
			self.assertIn("Art. L441-10 du code de commerce", html)
			self.assertNotIn("L441-6", html)
