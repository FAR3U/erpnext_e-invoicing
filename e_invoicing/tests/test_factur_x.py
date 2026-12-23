"""Tests of the Factur-X XML. They need no database.

Set FACTURX_SCHEMA_DIR to a folder holding the EN 16931 files of the `factur-x` Python package
(Factur-X_EN16931.xsd, FACTUR-X_EN16931.xslt and the files they load) to also check every XML
against the official schema (needs lxml) and rules (needs saxonche).
"""

import io
import json
import os
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import MagicMock, patch

import frappe

from e_invoicing import utils

NS = {
	"rsm": "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100",
	"ram": "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100",
	"udt": "urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100",
	"qdt": "urn:un:unece:uncefact:data:standard:QualifiedDataType:100",
}
VAT_20 = "445720 - TVA 20%"
VAT_10 = "445710 - TVA 10%"


def make_item(idx, amount, qty=1, rate_20=True, price_list_rate=0, net_amount=None, **kwargs):
	account, rate = (VAT_20, 20.0) if rate_20 else (VAT_10, 10.0)
	values = {
		"idx": idx,
		"item_code": f"ITEM-{idx}",
		"item_name": f"Son & lumière <{idx}>",
		"qty": qty,
		"rate": amount / qty if qty else amount,
		"amount": amount,
		"net_amount": amount if net_amount is None else net_amount,
		"price_list_rate": price_list_rate,
		"item_tax_rate": json.dumps({account: rate}),
	}
	values.update(kwargs)
	return frappe._dict(values)


def make_tax(idx, account, item_rate, items, **kwargs):
	"""A VAT row as erpnext_france stores it: a fixed amount, without a rate."""
	values = {
		"idx": idx,
		"charge_type": "Actual",
		"account_head": account,
		"description": account,
		"rate": 0,
		"ecotax": 0,
		"included_in_print_rate": 0,
		"item_wise_tax_detail": json.dumps(
			{item.item_code: [item_rate, item.net_amount * item_rate / 100] for item in items}
		),
	}
	values.update(kwargs)
	return frappe._dict(values)


def make_invoice(items, taxes, tax_total, **kwargs):
	net_total = sum(item.net_amount for item in items)
	values = {
		"doctype": "Sales Invoice",
		"name": "F-TEST-0001",
		"company": "Test & Fils",
		"customer": "CUST-1",
		"customer_name": "Client d'essai",
		"company_address": "Seller Address",
		"customer_address": "Buyer Address",
		"tax_id": "FR05987654321",
		"siret": "98765432100017",
		"currency": "EUR",
		"posting_date": "2026-12-23",
		"due_date": "2027-01-22",
		"is_return": 0,
		"items": items,
		"taxes": taxes,
		"total": sum(item.amount for item in items),
		"net_total": net_total,
		"total_taxes_and_charges": tax_total,
		"grand_total": round(net_total + tax_total, 2),
		"rounded_total": 0,
		"total_advance": 0,
	}
	values.update(kwargs)
	return frappe._dict(values)


def simple_invoice(**kwargs):
	items = [make_item(1, 1000.0)]
	return make_invoice(items, [make_tax(1, VAT_20, 20.0, items)], 200.0, **kwargs)


class FacturXTestCase(unittest.TestCase):
	def setUp(self):
		self.buyer_country = "France"
		self.customer = None
		self.settings = frappe._dict()
		self.iban = "FR76 3000 6000 0112 3456 7890 189"
		self.company = frappe._dict(tax_id="FR 32 123 456 789", siret="123 456 789 00012")

		def get_doc(doctype, name):
			return frappe._dict(
				address_line1="1 rue de l'Essai",
				address_line2="",
				pincode="75001",
				city="Paris",
				country="France" if name == "Seller Address" else self.buyer_country,
			)

		def get_value(doctype, name, fieldname, **kwargs):
			if doctype == "Country":
				return {"France": "fr", "Belgium": "be", "Switzerland": "ch"}[name]
			if doctype == "Sales Invoice":
				return "2026-12-01"
			if doctype == "Customer":
				return self.customer
			if doctype == "Bank Account":
				return self.iban
			return None

		db = MagicMock()
		db.get_value.side_effect = get_value
		for name, value in {
			"db": db,
			"get_doc": get_doc,
			"get_cached_doc": lambda doctype, name=None: (
				self.settings if doctype == utils.SETTINGS else self.company
			),
		}.items():
			patcher = patch.object(utils.frappe, name, value)
			patcher.start()
			self.addCleanup(patcher.stop)

	def build(self, doc):
		xml = utils.get_invoice_xml_content(doc)
		for element in ET.fromstring(xml).iter():
			if not element.tag.endswith("ApplicableHeaderTradeDelivery"):
				self.assertTrue(len(element) or (element.text or "").strip(), f"empty tag: {element.tag}")
		root = ET.fromstring(xml)
		is_french = root.find(".//ram:BuyerTradeParty/ram:URIUniversalCommunication", NS) is not None
		validate(xml, is_french)
		return root

	def texts(self, root, path):
		return [element.text for element in root.findall(f".//{path}", NS)]

	def text(self, root, path):
		values = self.texts(root, path)
		self.assertEqual(len(values), 1, f"{path}: {values}")
		return values[0]

	def breakdown(self, root):
		return [
			tuple(
				vat.findtext(f"ram:{name}", namespaces=NS)
				for name in ("CategoryCode", "RateApplicablePercent", "BasisAmount", "CalculatedAmount")
			)
			for vat in root.findall(".//ram:ApplicableHeaderTradeSettlement/ram:ApplicableTradeTax", NS)
		]


class TestXml(FacturXTestCase):
	def test_standard_invoice(self):
		root = self.build(simple_invoice())
		self.assertEqual(self.text(root, "rsm:ExchangedDocument/ram:TypeCode"), "380")
		self.assertEqual(self.breakdown(root), [("S", "20.00", "1000.00", "200.00")])
		self.assertEqual(self.text(root, "ram:GrandTotalAmount"), "1200.00")
		self.assertEqual(self.text(root, "ram:DuePayableAmount"), "1200.00")

	def test_seller_vat_number_is_the_company_one(self):
		root = self.build(simple_invoice())
		path = "ram:{}/ram:SpecifiedTaxRegistration/ram:ID"
		self.assertEqual(self.text(root, path.format("SellerTradeParty")), "FR32123456789")
		self.assertEqual(self.text(root, path.format("BuyerTradeParty")), "FR05987654321")

	def test_company_without_vat_number_is_refused(self):
		self.company.tax_id = None
		with self.assertRaises(utils.FacturXError):
			utils.get_invoice_xml_content(simple_invoice())

	def test_iban_is_the_one_of_the_bank_account(self):
		self.assertEqual(self.text(self.build(simple_invoice()), "ram:IBANID"), "FR7630006000011234567890189")

	def test_company_without_iban_is_refused(self):
		self.iban = None
		with self.assertRaises(utils.FacturXError):
			utils.get_invoice_xml_content(simple_invoice())

	def test_missing_customer_details_leave_no_empty_tag(self):
		root = self.build(simple_invoice(tax_id=None, siret=None, customer_address=None))
		self.assertEqual(self.texts(root, "ram:BuyerTradeParty/ram:SpecifiedTaxRegistration/ram:ID"), [])
		self.assertEqual(self.texts(root, "ram:BuyerTradeParty/ram:SpecifiedLegalOrganization/ram:ID"), [])

	def test_french_identifiers(self):
		root = self.build(simple_invoice())
		for party, siret in (("Seller", "12345678900012"), ("Buyer", "98765432100017")):
			path = f"ram:{party}TradeParty"
			self.assertEqual(self.text(root, f"{path}/ram:GlobalID"), siret)
			self.assertEqual(self.text(root, f"{path}/ram:SpecifiedLegalOrganization/ram:ID"), siret[:9])
			self.assertEqual(self.text(root, f"{path}/ram:URIUniversalCommunication/ram:URIID"), siret[:9])

	def test_siren_and_electronic_address_of_the_customer(self):
		self.customer = frappe._dict(siren="987 654 321", custom_adresse_electronique="987654321_COMPTA")
		root = self.build(simple_invoice(siret=None))
		path = "ram:BuyerTradeParty"
		self.assertEqual(self.texts(root, f"{path}/ram:GlobalID"), [])
		self.assertEqual(self.text(root, f"{path}/ram:SpecifiedLegalOrganization/ram:ID"), "987654321")
		self.assertEqual(
			self.text(root, f"{path}/ram:URIUniversalCommunication/ram:URIID"), "987654321_COMPTA"
		)

	def test_wrong_siret_is_left_out(self):
		self.assertEqual(utils.get_siren("1234", None, "12345678A00012"), "")

	def test_legal_notes(self):
		root = self.build(simple_invoice())
		self.assertEqual(self.texts(root, "ram:IncludedNote/ram:SubjectCode"), ["PMD", "PMT", "AAB"])

	def test_transaction_type(self):
		path = "ram:BusinessProcessSpecifiedDocumentContextParameter/ram:ID"
		self.assertEqual(self.text(self.build(simple_invoice()), path), "S1")
		self.assertEqual(self.text(self.build(simple_invoice(total_advance=300.0)), path), "S1")
		self.assertEqual(self.text(self.build(simple_invoice(total_advance=1200.0)), path), "S2")

	def test_settings_change_the_type_and_the_notes(self):
		path = "ram:BusinessProcessSpecifiedDocumentContextParameter/ram:ID"
		notes = "ram:IncludedNote/ram:Content"
		self.assertIn("Sur les encaissements", self.texts(self.build(simple_invoice()), notes)[0])

		self.settings.update(operation_type="Livraison de biens", early_payment_note="Escompte de 1 %.")
		root = self.build(simple_invoice())
		self.assertEqual(self.text(root, path), "B1")
		self.assertEqual(self.texts(root, notes)[0], "Type de transaction : Livraison de biens.")
		self.assertEqual(self.texts(root, notes)[-1], "Escompte de 1 %.")

		self.settings.update(operation_type="Mixte", vat_on_debits=1)
		root = self.build(simple_invoice(total_advance=1200.0))
		self.assertEqual(self.text(root, path), "M2")
		self.assertIn("d'après les débits", self.texts(root, notes)[0])

	def test_two_vat_rates(self):
		items = [make_item(1, 1000.0), make_item(2, 200.0, qty=4, rate_20=False)]
		taxes = [make_tax(1, VAT_20, 20.0, items[:1]), make_tax(2, VAT_10, 10.0, items[1:])]
		root = self.build(make_invoice(items, taxes, 220.0))
		self.assertEqual(
			self.breakdown(root), [("S", "20.00", "1000.00", "200.00"), ("S", "10.00", "200.00", "20.00")]
		)

	def test_rate_from_a_percentage_row(self):
		items = [make_item(1, 1000.0, item_tax_rate="{}")]
		taxes = [make_tax(1, VAT_20, 20.0, [], charge_type="On Net Total", rate=20.0)]
		root = self.build(make_invoice(items, taxes, 200.0))
		self.assertEqual(self.breakdown(root), [("S", "20.00", "1000.00", "200.00")])

	def test_line_discount(self):
		items = [make_item(1, 784.0, qty=2, price_list_rate=490.0)]
		root = self.build(make_invoice(items, [make_tax(1, VAT_20, 20.0, items)], 156.8))
		self.assertEqual(self.text(root, "ram:NetPriceProductTradePrice/ram:ChargeAmount"), "392.00")
		self.assertEqual(self.text(root, "ram:GrossPriceProductTradePrice/ram:ChargeAmount"), "490.00")
		self.assertEqual(self.text(root, "ram:AppliedTradeAllowanceCharge/ram:ActualAmount"), "98.00")
		self.assertEqual(self.text(root, "ram:AllowanceTotalAmount"), "0.00")

	def test_rate_above_the_list_price(self):
		items = [make_item(1, 500.0, price_list_rate=400.0), make_item(2, 80.0, price_list_rate=100.0)]
		root = self.build(make_invoice(items, [make_tax(1, VAT_20, 20.0, items)], 116.0))
		self.assertEqual(self.text(root, "ram:TaxBasisTotalAmount"), "580.00")
		self.assertEqual(self.texts(root, "ram:GrossPriceProductTradePrice/ram:ChargeAmount"), ["100.00"])

	def test_invoice_discount_is_split_per_rate(self):
		items = [make_item(1, 1000.0, net_amount=900.0), make_item(2, 200.0, rate_20=False, net_amount=180.0)]
		taxes = [make_tax(1, VAT_20, 20.0, items[:1]), make_tax(2, VAT_10, 10.0, items[1:])]
		root = self.build(make_invoice(items, taxes, 198.0))
		self.assertEqual(
			self.texts(root, "ram:SpecifiedTradeAllowanceCharge/ram:ActualAmount"), ["100.00", "20.00"]
		)
		self.assertEqual(self.text(root, "ram:LineTotalAmount[1]/../ram:TaxBasisTotalAmount"), "1080.00")
		self.assertEqual(self.text(root, "ram:AllowanceTotalAmount"), "120.00")

	def test_prices_including_vat(self):
		items = [make_item(1, 120.0, net_amount=100.0)]
		taxes = [
			make_tax(1, VAT_20, 20.0, items, charge_type="On Net Total", rate=20.0, included_in_print_rate=1)
		]
		root = self.build(make_invoice(items, taxes, 20.0))
		self.assertEqual(self.text(root, "ram:NetPriceProductTradePrice/ram:ChargeAmount"), "100.00")
		self.assertEqual(self.text(root, "ram:GrandTotalAmount"), "120.00")

	def test_credit_note(self):
		items = [make_item(1, -1000.0, qty=-2)]
		doc = make_invoice(
			items, [make_tax(1, VAT_20, 20.0, items)], -200.0, is_return=1, return_against="F-TEST-0000"
		)
		root = self.build(doc)
		self.assertEqual(self.text(root, "rsm:ExchangedDocument/ram:TypeCode"), "381")
		self.assertEqual(self.text(root, "ram:BilledQuantity"), "2.00")
		self.assertEqual(self.text(root, "ram:NetPriceProductTradePrice/ram:ChargeAmount"), "500.00")
		self.assertEqual(self.text(root, "ram:GrandTotalAmount"), "1200.00")
		self.assertEqual(self.text(root, "ram:InvoiceReferencedDocument/ram:IssuerAssignedID"), "F-TEST-0000")
		self.assertEqual(self.texts(root, "ram:IBANID"), [])

	def test_negative_line_has_a_positive_price(self):
		items = [make_item(1, 1000.0), make_item(2, -100.0)]
		root = self.build(make_invoice(items, [make_tax(1, VAT_20, 20.0, items)], 180.0))
		self.assertEqual(self.texts(root, "ram:BilledQuantity"), ["1.00", "-1.00"])
		self.assertEqual(
			self.texts(root, "ram:NetPriceProductTradePrice/ram:ChargeAmount"), ["1000.00", "100.00"]
		)

	def test_advance_is_deducted_from_the_amount_due(self):
		root = self.build(simple_invoice(total_advance=300.0))
		self.assertEqual(self.text(root, "ram:TotalPrepaidAmount"), "300.00")
		self.assertEqual(self.text(root, "ram:DuePayableAmount"), "900.00")

	def test_rounded_total(self):
		items = [make_item(1, 100.33)]
		doc = make_invoice(items, [make_tax(1, VAT_20, 20.0, items)], 20.07, rounded_total=120.0)
		root = self.build(doc)
		self.assertEqual(self.text(root, "ram:RoundingAmount"), "-0.40")
		self.assertEqual(self.text(root, "ram:DuePayableAmount"), "120.00")

	def test_free_line_follows_the_rate_of_the_invoice(self):
		items = [make_item(1, 1000.0), make_item(2, 0.0, item_tax_rate="{}")]
		root = self.build(make_invoice(items, [make_tax(1, VAT_20, 20.0, items[:1])], 200.0))
		self.assertEqual(self.breakdown(root), [("S", "20.00", "1000.00", "200.00")])

	def test_reverse_charge_for_an_eu_customer(self):
		self.buyer_country = "Belgium"
		items = [make_item(1, 1000.0, item_tax_rate="{}")]
		root = self.build(make_invoice(items, [], 0.0, tax_id="BE0403170701", siret=None))
		self.assertEqual(self.breakdown(root), [("AE", "0.00", "1000.00", "0.00")])

	def test_other_sales_without_vat_are_refused(self):
		items = [make_item(1, 1000.0, item_tax_rate="{}")]
		for country in ("France", "Switzerland"):
			self.buyer_country = country
			with self.assertRaises(utils.FacturXError):
				utils.get_invoice_xml_content(make_invoice(items, [], 0.0))

	def test_ecotax_is_refused(self):
		items = [make_item(1, 1000.0)]
		taxes = [make_tax(1, VAT_20, 20.0, items), make_tax(2, "Eco", 0, [], ecotax=1)]
		with self.assertRaises(utils.FacturXError):
			utils.get_invoice_xml_content(make_invoice(items, taxes, 205.0))

	def test_freight_is_refused(self):
		items = [make_item(1, 1000.0)]
		taxes = [make_tax(1, VAT_20, 20.0, items), make_tax(2, "Port", 0, [])]
		with self.assertRaises(utils.FacturXError):
			utils.get_invoice_xml_content(make_invoice(items, taxes, 215.0))

	def test_wrong_vat_amount_is_refused(self):
		# erpnext_france computes VAT before the invoice discount (F1): 200 instead of 180
		items = [make_item(1, 1000.0, net_amount=900.0)]
		with self.assertRaises(utils.FacturXError):
			utils.get_invoice_xml_content(make_invoice(items, [make_tax(1, VAT_20, 20.0, items)], 200.0))


class TestAttachment(unittest.TestCase):
	def setUp(self):
		self.doc = frappe._dict(doctype="Sales Invoice", name="F-TEST-0001")

	def test_failure_warns_and_keeps_the_previous_file(self):
		with (
			patch.object(utils, "build_factur_x_pdf", side_effect=utils.FacturXError("<why>")),
			patch.object(utils, "save_factur_x_pdf") as save,
			patch.object(utils.frappe, "log_error") as log_error,
			patch.object(utils.frappe, "get_traceback", return_value="traceback"),
			patch.object(utils.frappe, "msgprint") as msgprint,
		):
			self.assertIsNone(utils.attach_factur_x_pdf(self.doc))
		save.assert_not_called()
		self.assertEqual(log_error.call_args[1]["message"], "traceback")
		self.assertEqual(msgprint.call_args[1]["indicator"], "orange")
		self.assertIn("&lt;why&gt;", msgprint.call_args[0][0])

	def test_file_is_private_and_replaces_the_previous_one(self):
		with (
			patch.object(utils.frappe, "db") as db,
			patch.object(utils.frappe, "get_all", return_value=["old"]),
			patch.object(utils.frappe, "delete_doc") as delete_doc,
			patch.object(utils.frappe, "get_doc") as get_doc,
		):
			utils.save_factur_x_pdf(self.doc, b"pdf")
			delete_doc.assert_not_called()

			after_commit = db.after_commit.add.call_args[0][0]
			after_commit()
			delete_doc.assert_called_once_with("File", "old", ignore_permissions=True)
			db.commit.assert_called_once_with()
		values = get_doc.call_args[0][0]
		self.assertEqual((values["is_private"], values["content"]), (1, b"pdf"))
		get_doc.return_value.insert.assert_called_once_with(ignore_permissions=True)

	def test_previous_file_is_kept_when_the_new_one_is_not_saved(self):
		with (
			patch.object(utils.frappe, "db") as db,
			patch.object(utils.frappe, "get_all", return_value=["old"]),
			patch.object(utils.frappe, "delete_doc") as delete_doc,
			patch.object(utils.frappe, "get_doc") as get_doc,
		):
			get_doc.return_value.insert.side_effect = OSError("disk full")
			with self.assertRaises(OSError):
				utils.save_factur_x_pdf(self.doc, b"pdf")
		delete_doc.assert_not_called()
		db.after_commit.add.assert_not_called()

	def test_failed_deletion_is_logged(self):
		with (
			patch.object(utils.frappe, "db") as db,
			patch.object(utils.frappe, "delete_doc", side_effect=ValueError),
			patch.object(utils.frappe, "log_error") as log_error,
		):
			utils.delete_files(["old"])
		db.rollback.assert_called_once_with()
		log_error.assert_called_once()
		db.commit.assert_called_once_with()

	def test_regenerate_checks_permission_then_status(self):
		doc = MagicMock(docstatus=0)
		with (
			patch.object(utils.frappe, "get_doc", return_value=doc),
			patch.object(utils.frappe, "throw", side_effect=ValueError),
			patch.object(utils, "attach_factur_x_pdf") as attach,
		):
			with self.assertRaises(ValueError):
				utils.regenerate_factur_x("F-TEST-0001")
			doc.check_permission.assert_called_once_with("write")
			attach.assert_not_called()

			doc.docstatus = 1
			utils.regenerate_factur_x("F-TEST-0001")
			attach.assert_called_once_with(doc)


def make_pdf():
	"""Two pages with visible content."""
	writer = utils.PdfWriter()
	for text in (b"0 0 50 50 re f", b"10 10 20 20 re f"):
		content = utils.DecodedStreamObject()
		content.set_data(text)
		page = writer.add_blank_page(width=100, height=100)
		page[utils.NameObject("/Contents")] = writer._add_object(content)
	pdf = io.BytesIO()
	writer.write(pdf)
	return pdf.getvalue()


class TestPdf(FacturXTestCase):
	def setUp(self):
		super().setUp()
		self.source = make_pdf()
		self.xml = utils.get_invoice_xml_content(simple_invoice())
		self.result = utils.generate_facturx_internal(self.source, self.xml)
		self.reader = utils.PdfReader(io.BytesIO(self.result))
		self.catalog = self.reader.trailer["/Root"]

	def test_xml_is_embedded_in_the_pdf(self):
		self.assertEqual(self.reader.attachments, {"factur-x.xml": [self.xml]})

	def test_embedded_file_details(self):
		names = self.catalog["/Names"]["/EmbeddedFiles"]["/Names"]
		self.assertEqual((len(names), names[0]), (2, "factur-x.xml"))
		self.assertEqual(list(self.catalog["/AF"]), [names[1]])

		file = names[1].get_object()
		self.assertEqual((file["/F"], file["/UF"]), ("factur-x.xml", "factur-x.xml"))
		self.assertEqual(file["/AFRelationship"], "/Data")
		stream = file["/EF"]["/F"]
		self.assertEqual((stream["/Type"], stream["/Subtype"]), ("/EmbeddedFile", "/text/xml"))
		self.assertEqual(stream["/Params"]["/Size"], len(self.xml))
		self.assertRegex(stream["/Params"]["/ModDate"], r"^D:\d{14}")

	def test_xmp(self):
		stream = self.catalog["/Metadata"]
		self.assertEqual((stream["/Type"], stream["/Subtype"]), ("/Metadata", "/XML"))
		root = ET.fromstring(stream.get_data())
		fx = "{urn:factur-x:pdfa:CrossIndustryDocument:invoice:1p0#}"
		values = {e.tag[len(fx) :]: e.text for e in root.iter() if e.tag.startswith(fx)}
		self.assertEqual(
			values,
			{
				"DocumentType": "INVOICE",
				"DocumentFileName": "factur-x.xml",
				"Version": "1.0",
				"ConformanceLevel": "EN 16931",
			},
		)
		described = {e.text for e in root.iter("{http://www.aiim.org/pdfa/ns/property#}name")}
		self.assertEqual(described, set(values))

	def test_pdf_does_not_claim_to_be_pdf_a(self):
		self.assertNotIn(b"pdfa/ns/id/", self.catalog["/Metadata"].get_data())

	def test_pages_are_unchanged(self):
		def pages(pdf):
			reader = utils.PdfReader(io.BytesIO(pdf))
			return [(page.get_contents().get_data(), page.mediabox) for page in reader.pages]

		self.assertEqual(len(pages(self.result)), 2)
		self.assertEqual(pages(self.result), pages(self.source))


_validators = {}


def validate(xml, is_french):
	folder = os.environ.get("FACTURX_SCHEMA_DIR")
	if not folder:
		return

	from lxml import etree
	from saxonche import PySaxonProcessor

	if not _validators:
		_validators["xsd"] = etree.XMLSchema(etree.parse(os.path.join(folder, "Factur-X_EN16931.xsd")))
		_validators["processor"] = PySaxonProcessor(license=False)
		_validators["rules"] = (
			_validators["processor"]
			.new_xslt30_processor()
			.compile_stylesheet(stylesheet_file=os.path.join(folder, "FACTUR-X_EN16931.xslt"))
		)

	_validators["xsd"].assertValid(etree.fromstring(xml))

	node = _validators["processor"].parse_xml(xml_text=xml.decode())
	report = etree.fromstring(_validators["rules"].transform_to_string(xdm_node=node).encode())
	svrl = "{http://purl.oclc.org/dsdl/svrl}"
	if not list(report.iter(f"{svrl}fired-rule")):
		raise AssertionError("the EN 16931 rules did not run")
	failures = [" ".join("".join(node.itertext()).split()) for node in report.iter(f"{svrl}failed-assert")]
	# Warning only: the schema requires ApplicableHeaderTradeDelivery, which we have nothing to put in.
	# `build` checks that no other tag is empty.
	failures = [failure for failure in failures if "PEPPOL-EN16931-R008" not in failure]
	if failures:
		raise AssertionError("EN 16931 rules: " + "; ".join(failures))
	if is_french:
		validate_french_rules(folder, node)


def validate_french_rules(folder, node):
	"""BR-FR-Flux2-Schematron-CII.xslt, from github.com/fnfempe/France_RFE (Factur-X/EN16931/2xslt)."""
	from lxml import etree

	path = os.path.join(folder, "BR-FR-Flux2-Schematron-CII.xslt")
	if not os.path.exists(path):
		return
	if "french" not in _validators:
		_validators["french"] = (
			_validators["processor"].new_xslt30_processor().compile_stylesheet(stylesheet_file=path)
		)
	report = etree.fromstring(_validators["french"].transform_to_string(xdm_node=node).encode())
	svrl = "{http://purl.oclc.org/dsdl/svrl}"
	if not list(report.iter(f"{svrl}fired-rule")):
		raise AssertionError("the French rules did not run")
	failures = [" ".join("".join(item.itertext()).split()) for item in report.iter(f"{svrl}failed-assert")]
	if failures:
		raise AssertionError("French rules: " + "; ".join(failures))
