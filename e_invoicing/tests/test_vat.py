import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from e_invoicing import vat


class Fake(SimpleNamespace):
	def get(self, key, default=None):
		return getattr(self, key, default)


class FakeDoc(Fake):
	def set(self, key, value):
		setattr(self, key, value)

	def append(self, key, value):
		getattr(self, key).append(Fake(**value) if isinstance(value, dict) else value)


def on_net_total(account, rate=20.0):
	return Fake(charge_type="On Net Total", account_head=account, rate=rate, description=account)


def fixed_vat(account="COLLECTED"):
	return Fake(charge_type="Actual", account_head=account, tax_amount=200.0, dont_recompute_tax=1, ecotax=0)


MASTERS = {
	("Sales Taxes and Charges Template", "Sales 20%"): Fake(taxes=[on_net_total("COLLECTED")]),
	("Sales Taxes and Charges Template", "Wrong account"): Fake(taxes=[on_net_total("DEDUCTIBLE")]),
	("Item Tax Template", "20%"): Fake(taxes=[Fake(tax_type="COLLECTED", tax_rate=20.0)]),
	("Item", "RENTAL"): Fake(eco_part=[], is_down_payment_item=0),
	("Item", "ECOTAX"): Fake(eco_part=[Fake(amount=5)], is_down_payment_item=0),
	("Item", "DEPOSIT"): Fake(eco_part=[], is_down_payment_item=1),
}


def make_doc(taxes, item="RENTAL", item_tax_template="20%", **kwargs):
	values = {"doctype": "Sales Invoice", "taxes_and_charges": "Sales 20%", "taxes": taxes}
	values["items"] = [Fake(item_code=item, item_tax_template=item_tax_template)]
	values.update(kwargs)
	return FakeDoc(**values)


class TestVat(unittest.TestCase):
	def setUp(self):
		frappe = patch.object(vat, "frappe").start()
		frappe.get_cached_doc.side_effect = lambda doctype, name: MASTERS[doctype, name]
		self.addCleanup(patch.stopall)

	def save(self, doc):
		"""Return True if erpnext_france rebuilt the tax rows."""
		original = MagicMock(__name__="before_save")
		vat.restore_vat_rows(doc)
		vat.keep_erpnext_vat(original)(doc, "before_save")
		return original.called

	def test_fixed_vat_becomes_a_percentage(self):
		doc = make_doc([fixed_vat()])
		self.assertFalse(self.save(doc))
		self.assertEqual(
			[(tax.charge_type, tax.account_head, tax.rate) for tax in doc.taxes],
			[("On Net Total", "COLLECTED", 20.0)],
		)

	def test_missing_vat_row_is_added(self):
		doc = make_doc([])
		self.assertFalse(self.save(doc))
		self.assertEqual(len(doc.taxes), 1)

	def test_freight_and_hand_corrected_vat_are_kept(self):
		freight = Fake(charge_type="Actual", account_head="FREIGHT", tax_amount=50.0, idx=2)
		corrected = Fake(charge_type="Actual", account_head="COLLECTED", tax_amount=199.99, idx=1)
		doc = make_doc([corrected, freight])
		self.assertFalse(self.save(doc))
		self.assertEqual(doc.taxes, [corrected, freight])

	def test_line_without_item_code(self):
		self.assertFalse(self.save(make_doc([fixed_vat()], item=None, item_tax_template=None)))

	def test_other_cases_stay_with_erpnext_france(self):
		cases = {
			"template with another account": make_doc([fixed_vat()], taxes_and_charges="Wrong account"),
			"no template": make_doc([fixed_vat()], taxes_and_charges=None),
			"ecotax": make_doc([fixed_vat()], item="ECOTAX"),
			"down payment item": make_doc([fixed_vat()], item="DEPOSIT"),
			"down payment invoice": make_doc([fixed_vat()], is_down_payment_invoice=1),
			"purchase": make_doc([fixed_vat()], doctype="Purchase Invoice"),
		}
		for name, doc in cases.items():
			with self.subTest(name):
				self.assertTrue(self.save(doc))
				self.assertEqual(doc.taxes, [fixed_vat()])

	def test_invoice_merged_from_point_of_sale_is_not_changed(self):
		doc = make_doc([fixed_vat()], is_consolidated=1)
		self.assertFalse(self.save(doc))
		self.assertEqual(doc.taxes, [fixed_vat()])
