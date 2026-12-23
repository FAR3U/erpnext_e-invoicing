"""Tests on a real ERPNext with a French company. They are skipped with a simulated Frappe."""

import io
import unittest

import frappe
from frappe.utils import add_days, flt, getdate, nowdate

ON_SITE = isinstance(getattr(frappe, "__version__", None), str)
ITEM = "Test Service"
ASSET_ITEM = "Test Console (immobilisation)"


def insert(doctype, **values):
	return frappe.get_doc({"doctype": doctype, **values}).insert(ignore_permissions=True)


def account(number):
	return frappe.db.get_value("Account", {"account_number": number, "company": get_company()}, "name")


def get_company():
	return frappe.db.get_value("Company", {"country": "France"}, "name")


@unittest.skipUnless(ON_SITE, "needs a real site")
class TestOnSite(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.company = get_company()
		self.addCleanup(frappe.db.rollback)
		frappe.db.set_value("Company", self.company, {"siret": "12345678900012", "tax_id": "FR32123456789"})
		bank = insert("Bank", bank_name="Test Bank")
		insert(
			"Bank Account",
			account_name="Test",
			bank=bank.name,
			company=self.company,
			account=account("5121"),
			is_company_account=1,
			is_default=1,
			iban="FR7630006000011234567890189",
		)
		self.company_address = self.add_address("Company", self.company)
		insert("Item", item_code=ITEM, item_group="Services", stock_uom="Unit", is_stock_item=0)
		self.customer = insert(
			"Customer",
			customer_name="Test Client",
			customer_type="Company",
			customer_group="Commercial",
			territory="All Territories",
			siret="98765432100017",
			tax_id="FR05987654321",
		).name
		self.customer_address = self.add_address("Customer", self.customer)

	def add_address(self, doctype, name):
		return insert(
			"Address",
			address_title=name,
			address_type="Billing",
			address_line1="1 rue de la Paix",
			city="Paris",
			pincode="75002",
			country="France",
			links=[{"link_doctype": doctype, "link_name": name}],
		).name

	def make_invoice(self, **item):
		invoice = frappe.get_doc(
			{
				"doctype": "Sales Invoice",
				"company": self.company,
				"customer": self.customer,
				"customer_address": self.customer_address,
				"company_address": self.company_address,
				"due_date": add_days(nowdate(), 15),
				"items": [
					{"item_code": ITEM, "qty": 2, "rate": 100, "income_account": account("706"), **item}
				],
				"taxes": [
					{
						"charge_type": "On Net Total",
						"account_head": account("445720"),
						"description": "TVA 20 %",
						"rate": 20,
					}
				],
			}
		)
		invoice.insert()
		invoice.submit()
		return invoice.reload() or invoice

	def get_balances(self, doc):
		"""Return the balance of each account number, and check that the entries are balanced."""
		balances = {}
		for row in frappe.get_all(
			"GL Entry",
			filters={"voucher_no": doc.name, "is_cancelled": 0},
			fields=["account", "debit", "credit", "posting_date", "accounting_journal"],
		):
			number = frappe.db.get_value("Account", row.account, "account_number")
			balances[number] = flt(balances.get(number, 0) + row.debit - row.credit, 2)
			self.assertEqual(getdate(row.posting_date), getdate(doc.posting_date))
			self.assertTrue(row.accounting_journal)
		self.assertAlmostEqual(sum(balances.values()), 0, 2)
		return balances

	def test_every_fix_finds_its_target(self):
		from e_invoicing.erpnext_france_fixes import apply_fixes

		self.assertEqual(apply_fixes(), [])

	def test_invoice_gets_a_factur_x(self):
		from pypdf import PdfReader

		invoice = self.make_invoice()
		self.assertEqual(self.get_balances(invoice), {"4111": 240, "706": -200, "445720": -40})

		messages = [str(message) for message in frappe.get_message_log()]
		file = frappe.db.get_value(
			"File",
			{"attached_to_name": invoice.name, "file_name": ["like", "%Factur-X%"]},
			["name", "is_private"],
			as_dict=True,
		)
		self.assertTrue(file, messages)
		self.assertTrue(file.is_private)
		content = frappe.get_doc("File", file.name).get_content()
		xml = PdfReader(io.BytesIO(content)).attachments["factur-x.xml"][0].decode()
		for expected in ("FR32123456789", "FR05987654321", "FR7630006000011234567890189", ">240.00<"):
			self.assertIn(expected, xml)

	def test_sell_a_depreciated_asset(self):
		asset = self.make_asset()
		invoice = self.make_invoice(
			item_code=ASSET_ITEM, qty=1, rate=5000, is_fixed_asset=1, asset=asset.name, income_account=None
		)
		asset.reload()
		self.assertEqual(asset.status, "Sold")
		self.assertEqual(getdate(asset.disposal_date), getdate(invoice.posting_date))

		balances = self.get_balances(invoice)
		self.assertEqual((balances["4111"], balances["445720"], balances["2154"]), (6000, -1000, -12000))
		depreciated = balances["2815"]
		self.assertGreater(depreciated, 6000)
		self.assertEqual(balances["757"], flt(12000 - depreciated - 5000, 2))

		invoice.cancel()
		asset.reload()
		self.assertNotEqual(asset.status, "Sold")
		self.assertFalse(asset.disposal_date)

	def make_asset(self):
		"""Bought two years ago for 12,000, depreciated over three years, half of it already booked."""
		frappe.db.set_value(
			"Company",
			self.company,
			{
				"disposal_account": account("757"),
				"depreciation_cost_center": frappe.db.get_value("Company", self.company, "cost_center"),
			},
		)
		frappe.clear_document_cache("Company", self.company)
		insert(
			"Asset Category",
			asset_category_name="Test Matériel",
			accounts=[
				{
					"company_name": self.company,
					"fixed_asset_account": account("2154"),
					"accumulated_depreciation_account": account("2815"),
					"depreciation_expense_account": account("68112"),
				}
			],
		)
		insert("Location", location_name="Test Dépôt")
		insert(
			"Item",
			item_code=ASSET_ITEM,
			item_group="Services",
			stock_uom="Unit",
			is_stock_item=0,
			is_fixed_asset=1,
			asset_category="Test Matériel",
		)
		asset = insert(
			"Asset",
			asset_name=ASSET_ITEM,
			item_code=ASSET_ITEM,
			company=self.company,
			location="Test Dépôt",
			is_existing_asset=1,
			purchase_date=add_days(nowdate(), -600),
			available_for_use_date=add_days(nowdate(), -600),
			gross_purchase_amount=12000,
			asset_quantity=1,
			calculate_depreciation=1,
			opening_accumulated_depreciation=6000,
			opening_number_of_booked_depreciations=18,
			finance_books=[
				{
					"depreciation_method": "Straight Line",
					"total_number_of_depreciations": 36,
					"frequency_of_depreciation": 1,
					"depreciation_start_date": frappe.utils.get_last_day(add_days(nowdate(), -45)),
				}
			],
		)
		asset.submit()
		return asset
