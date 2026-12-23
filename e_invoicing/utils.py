"""Factur-X (EN 16931) invoices: builds the XML, embeds it in the printed PDF and attaches the result."""

import io
import json
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from xml.sax.saxutils import escape

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DecodedStreamObject, NameObject, NumberObject, TextStringObject

SETTINGS = "Factur-X Settings"

XML_FILE_NAME = "factur-x.xml"

# Type of operation in the settings: letter of the transaction type (BT-23), then the printed mention.
# The letter is followed by 1, or by 2 for an invoice that is already paid.
SERVICES = "Prestation de services"
OPERATION_TYPES = {
	SERVICES: ("S", "Services"),
	"Livraison de biens": ("B", "Livraison de biens"),
	"Mixte": ("M", "Livraison de biens et prestation de services"),
}

# Mentions that the French rules ask for (BR-FR-05). The settings can replace the first and the last.
LATE_PAYMENT = "En cas de retard de paiement, pénalités de retard de 3 fois le taux d'intérêt légal."
RECOVERY_COSTS = "En cas de retard de paiement, indemnité forfaitaire pour frais de recouvrement de 40 €."
EARLY_PAYMENT = "Pas d'escompte pour paiement anticipé."

EU_COUNTRY_CODES = frozenset(
	"AT BE BG CY CZ DE DK EE ES FI FR GR HR HU IE IT LT LU LV MT NL PL PT RO SE SI SK".split()
)

STANDARD = "S"
REVERSE_CHARGE = "AE"


class FacturXError(Exception):
	"""The invoice cannot be described correctly in Factur-X. The message is shown to the user."""


# --- Formatting ---


def to_decimal(value):
	return Decimal(str(value or 0))


def money(value):
	return to_decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def number(value, max_decimals=6):
	"""At least 2 decimals, and more only when needed."""
	value = to_decimal(value).quantize(Decimal(1).scaleb(-max_decimals), rounding=ROUND_HALF_UP)
	integer, decimals = f"{value:f}".split(".")
	return f"{integer}.{decimals.rstrip('0').ljust(2, '0')}"


def clean(value):
	if value is None:
		return ""
	return escape(str(value).strip(), {'"': "&quot;", "'": "&apos;"})


def compact(value):
	return "".join(str(value or "").split())


def tag(name, value, attributes=""):
	"""An XML element, or nothing if the value is empty: empty elements break the EN 16931 rules."""
	value = clean(value)
	if not value:
		return ""
	return f"<ram:{name}{' ' + attributes if attributes else ''}>{value}</ram:{name}>"


def date_tag(name, date, type_prefix="udt"):
	return (
		f'<ram:{name}><{type_prefix}:DateTimeString format="102">'
		f"{getdate(date).strftime('%Y%m%d')}</{type_prefix}:DateTimeString></ram:{name}>"
	)


# --- Parties ---


def get_iso_country(country_name):
	code = frappe.db.get_value("Country", country_name, "code") if country_name else None
	return (code or "FR").upper()


def get_address(name):
	address = frappe.get_doc("Address", name) if name else frappe._dict()
	return frappe._dict(
		zip=address.get("pincode"),
		city=address.get("city"),
		line1=address.get("address_line1"),
		line2=address.get("address_line2"),
		country=get_iso_country(address.get("country")),
	)


def get_iban(doc):
	"""Return the IBAN of the company's default Bank Account. The print formats read the same one."""
	filters = {"company": doc.company, "is_default": 1, "is_company_account": 1, "disabled": 0}
	iban = compact(frappe.db.get_value("Bank Account", filters, "iban"))
	if not iban:
		raise FacturXError(_("The default Bank Account of company {0} has no IBAN.").format(doc.company))
	return iban


def get_siren(*numbers):
	"""Return the first 9 digits of the first valid SIRET or SIREN."""
	for value in numbers:
		value = compact(value)
		if value.isascii() and value.isdigit() and len(value) in (9, 14):
			return value[:9]
	return ""


def get_siret(value):
	value = compact(value)
	return value if get_siren(value) and len(value) == 14 else ""


def get_seller(doc):
	company = frappe.get_cached_doc("Company", doc.company)
	vat_number = compact(company.get("tax_id"))
	if not vat_number:
		raise FacturXError(_("The VAT number (Tax ID) of company {0} is missing.").format(doc.company))

	return frappe._dict(
		name=doc.company,
		siret=get_siret(company.get("siret")),
		siren=get_siren(company.get("siret")),
		electronic_address=get_siren(company.get("siret")),
		vat_number=vat_number,
		address=get_address(doc.get("company_address")),
	)


def get_buyer(doc):
	customer = (
		frappe.db.get_value(
			"Customer", doc.customer, ["siret", "siren", "custom_adresse_electronique"], as_dict=True
		)
		or frappe._dict()
	)
	siret = doc.get("siret") or doc.get("custom_siret") or customer.siret
	siren = get_siren(siret, customer.siren)

	return frappe._dict(
		name=doc.get("customer_name") or doc.customer,
		siret=get_siret(siret),
		siren=siren,
		# In the French directory, the address of a company is its SIREN unless it chose another one
		electronic_address=compact(customer.custom_adresse_electronique) or siren,
		vat_number=compact(doc.get("tax_id")),
		address=get_address(doc.get("customer_address")),
	)


def get_party_xml(element, party):
	siret = tag("GlobalID", party.siret, 'schemeID="0009"')
	siren = tag("ID", party.siren, 'schemeID="0002"')
	electronic_address = tag("URIID", party.electronic_address, 'schemeID="0225"')
	vat_number = tag("ID", party.vat_number, 'schemeID="VA"')
	address = party.address
	return f"""
			<ram:{element}>
				{siret}
				{tag("Name", party.name)}
				{f"<ram:SpecifiedLegalOrganization>{siren}</ram:SpecifiedLegalOrganization>" if siren else ""}
				<ram:PostalTradeAddress>
					{tag("PostcodeCode", address.zip)}
					{tag("LineOne", address.line1)}
					{tag("LineTwo", address.line2)}
					{tag("CityName", address.city)}
					{tag("CountryID", address.country)}
				</ram:PostalTradeAddress>
				{f"<ram:URIUniversalCommunication>{electronic_address}</ram:URIUniversalCommunication>" if electronic_address else ""}
				{f"<ram:SpecifiedTaxRegistration>{vat_number}</ram:SpecifiedTaxRegistration>" if vat_number else ""}
			</ram:{element}>"""


# --- VAT ---


def parse_json(value):
	if isinstance(value, str):
		return json.loads(value) if value.strip() else {}
	return value or {}


def check_tax_rows(doc):
	"""Refuse charges that would be missing from the XML, or counted as VAT."""
	for tax in doc.get("taxes") or []:
		if tax.get("ecotax") or tax.charge_type not in ("Actual", "On Net Total"):
			raise FacturXError(
				_("The tax row {0} ({1}) is not supported: only VAT on the net amount is.").format(
					tax.idx, tax.get("description") or tax.account_head
				)
			)


def get_item_vat_rate(doc, item):
	"""VAT rate of a line.

	erpnext_france stores VAT as a fixed amount and leaves the rate of the tax row empty, so the rate
	comes from the item's own tax template or from the detail per item, before the tax row.
	"""
	item_tax_rate = parse_json(item.get("item_tax_rate"))
	key = item.get("item_code") or item.get("item_name")
	rates = []

	for tax in doc.get("taxes") or []:
		detail = parse_json(tax.get("item_wise_tax_detail")).get(key)
		if isinstance(item_tax_rate, dict) and tax.account_head in item_tax_rate:
			rate = item_tax_rate[tax.account_head]
		elif isinstance(detail, list):
			rate = detail[0]
		elif tax.charge_type == "On Net Total":
			rate = tax.rate
		else:
			rate = 0
		if flt(rate):
			rates.append(to_decimal(rate))

	if len(rates) > 1:
		raise FacturXError(_("Line {0} has several VAT rates.").format(item.idx))
	return rates[0] if rates else Decimal(0)


def get_vat_category(rate, buyer, line_idx):
	if rate:
		return STANDARD

	country = buyer.address.country
	if country != "FR" and country in EU_COUNTRY_CODES and buyer.vat_number:
		return REVERSE_CHARGE

	raise FacturXError(
		_(
			"Line {0} has no VAT. This is only supported for a customer in another EU country, with a VAT number."
		).format(line_idx)
	)


def get_trade_tax_xml(vat, element="ApplicableTradeTax", amounts=False):
	"""Without amounts for a line or an allowance, with them for the breakdown of the invoice."""
	calculated = f"<ram:CalculatedAmount>{vat.tax}</ram:CalculatedAmount>" if amounts else ""
	basis = f"<ram:BasisAmount>{vat.basis}</ram:BasisAmount>" if amounts else ""
	reason = code = ""
	if amounts and vat.category == REVERSE_CHARGE:
		reason = tag("ExemptionReason", "Autoliquidation")
		code = tag("ExemptionReasonCode", "VATEX-EU-AE")
	return (
		f"<ram:{element}>{calculated}<ram:TypeCode>VAT</ram:TypeCode>{reason}{basis}"
		f"<ram:CategoryCode>{vat.category}</ram:CategoryCode>{code}"
		f"<ram:RateApplicablePercent>{number(vat.rate)}</ram:RateApplicablePercent></ram:{element}>"
	)


# --- Lines and totals ---


def get_lines(doc, buyer, sign):
	"""Lines without VAT, after the line discount and before the discount on the whole invoice."""
	prices_include_vat = any(cint(tax.get("included_in_print_rate")) for tax in doc.get("taxes") or [])
	rates = [get_item_vat_rate(doc, item) for item in doc.get("items")]

	lines = []
	for item, rate in zip(doc.get("items"), rates):  # noqa: B905
		# When prices include VAT, only net_amount is without VAT. It is also after every discount.
		net_amount = sign * money(item.net_amount)
		amount = net_amount if prices_include_vat else sign * money(item.amount)

		if not amount and not rate:
			# a free line has no VAT of its own: it follows the rest of the invoice
			rate = max(rates)

		qty = sign * to_decimal(item.qty) or Decimal(1)
		price = amount / qty
		if price < 0:
			# EN 16931 forbids negative prices: the quantity carries the sign
			price, qty = -price, -qty

		list_price = to_decimal(item.get("price_list_rate"))
		has_discount = not prices_include_vat and list_price - price >= Decimal("0.005")

		lines.append(
			frappe._dict(
				name=item.get("item_name") or item.get("item_code") or item.get("description"),
				qty=qty,
				price=price,
				list_price=list_price if has_discount else None,
				amount=amount,
				net_amount=net_amount,
				rate=rate,
				category=get_vat_category(rate, buyer, item.idx),
			)
		)
	return lines


def get_vat_breakdown(doc, lines, sign):
	"""One entry per VAT category and rate, with its share of the discount on the whole invoice."""
	groups = {}
	for line in lines:
		vat = groups.setdefault(
			(line.category, line.rate),
			frappe._dict(category=line.category, rate=line.rate, basis=Decimal(0), allowance=Decimal(0)),
		)
		vat.basis += line.net_amount
		vat.allowance += line.amount - line.net_amount

	breakdown = list(groups.values())
	for vat in breakdown:
		vat.tax = money(vat.basis * vat.rate / 100)

	# ERPNext may round to one more or one less cent than the sum per rate
	expected = sign * money(doc.total_taxes_and_charges)
	difference = expected - sum(vat.tax for vat in breakdown)
	if abs(difference) > Decimal("0.01") * len(breakdown):
		raise FacturXError(
			_("The taxes of the invoice ({0}) do not match its VAT rates ({1}).").format(
				expected, expected - difference
			)
		)
	max(breakdown, key=lambda vat: vat.tax).tax += difference
	return breakdown


def get_totals(doc, lines, breakdown, sign):
	totals = frappe._dict(
		lines=sum(line.amount for line in lines),
		allowance=sum(vat.allowance for vat in breakdown),
		basis=sum(vat.basis for vat in breakdown),
		tax=sum(vat.tax for vat in breakdown),
	)
	totals.grand_total = totals.basis + totals.tax

	# With prices including VAT, ERPNext keeps up to 5 cents of rounding outside net and tax amounts
	prices_include_vat = any(cint(tax.get("included_in_print_rate")) for tax in doc.get("taxes") or [])
	tolerance = Decimal("0.05") if prices_include_vat else Decimal(0)
	expected = sign * money(doc.grand_total)
	if abs(totals.grand_total - expected) > tolerance:
		raise FacturXError(
			_("The total of the invoice ({0}) does not match its lines and VAT ({1}).").format(
				expected, totals.grand_total
			)
		)

	payable = sign * money(doc.get("rounded_total") or doc.grand_total)
	paid = money(doc.get("total_advance"))
	if cint(doc.get("is_pos")):
		paid += sign * money(doc.get("paid_amount"))

	totals.rounding = payable - totals.grand_total
	totals.prepaid = min(paid, payable)
	totals.due = payable - totals.prepaid
	return totals


# --- XML ---


def get_line_xml(index, line):
	gross_price = ""
	if line.list_price:
		gross_price = f"""
					<ram:GrossPriceProductTradePrice>
						<ram:ChargeAmount>{number(line.list_price)}</ram:ChargeAmount>
						<ram:AppliedTradeAllowanceCharge>
							<ram:ChargeIndicator><udt:Indicator>false</udt:Indicator></ram:ChargeIndicator>
							<ram:ActualAmount>{number(line.list_price - line.price)}</ram:ActualAmount>
						</ram:AppliedTradeAllowanceCharge>
					</ram:GrossPriceProductTradePrice>"""

	return f"""
		<ram:IncludedSupplyChainTradeLineItem>
			<ram:AssociatedDocumentLineDocument>
				<ram:LineID>{index}</ram:LineID>
			</ram:AssociatedDocumentLineDocument>
			<ram:SpecifiedTradeProduct>
				{tag("Name", line.name)}
			</ram:SpecifiedTradeProduct>
			<ram:SpecifiedLineTradeAgreement>{gross_price}
				<ram:NetPriceProductTradePrice>
					<ram:ChargeAmount>{number(line.price)}</ram:ChargeAmount>
					<ram:BasisQuantity unitCode="C62">1.00</ram:BasisQuantity>
				</ram:NetPriceProductTradePrice>
			</ram:SpecifiedLineTradeAgreement>
			<ram:SpecifiedLineTradeDelivery>
				<ram:BilledQuantity unitCode="C62">{number(line.qty)}</ram:BilledQuantity>
			</ram:SpecifiedLineTradeDelivery>
			<ram:SpecifiedLineTradeSettlement>
				{get_trade_tax_xml(line)}
				<ram:SpecifiedTradeSettlementLineMonetarySummation>
					<ram:LineTotalAmount>{line.amount}</ram:LineTotalAmount>
				</ram:SpecifiedTradeSettlementLineMonetarySummation>
			</ram:SpecifiedLineTradeSettlement>
		</ram:IncludedSupplyChainTradeLineItem>"""


def get_allowance_xml(vat):
	if not vat.allowance:
		return ""
	return f"""
			<ram:SpecifiedTradeAllowanceCharge>
				<ram:ChargeIndicator><udt:Indicator>{"false" if vat.allowance > 0 else "true"}</udt:Indicator></ram:ChargeIndicator>
				<ram:ActualAmount>{abs(vat.allowance)}</ram:ActualAmount>
				<ram:Reason>{"Remise globale" if vat.allowance > 0 else "Majoration"}</ram:Reason>
				{get_trade_tax_xml(vat, "CategoryTradeTax")}
			</ram:SpecifiedTradeAllowanceCharge>"""


def get_payment_means_xml(doc, is_credit_note):
	# On a credit note, the IBAN would ask the customer to pay
	if is_credit_note:
		return ""
	return f"""
			<ram:SpecifiedTradeSettlementPaymentMeans>
				<ram:TypeCode>30</ram:TypeCode>
				<ram:PayeePartyCreditorFinancialAccount>
					{tag("IBANID", get_iban(doc))}
				</ram:PayeePartyCreditorFinancialAccount>
			</ram:SpecifiedTradeSettlementPaymentMeans>"""


def get_original_invoice_xml(doc, is_credit_note):
	original = doc.get("return_against")
	if not is_credit_note or not original:
		return ""
	posting_date = frappe.db.get_value("Sales Invoice", original, "posting_date")
	date = date_tag("FormattedIssueDateTime", posting_date, "qdt") if posting_date else ""
	return f"""
			<ram:InvoiceReferencedDocument>
				{tag("IssuerAssignedID", original)}{date}
			</ram:InvoiceReferencedDocument>"""


def get_operation_type(settings):
	return OPERATION_TYPES[settings.get("operation_type") or SERVICES]


def get_notes_xml(settings):
	mention = f"Type de transaction : {get_operation_type(settings)[1]}."
	if cint(settings.get("vat_on_debits")):
		mention += " Option pour le paiement de la taxe d'après les débits."
	elif settings.get("operation_type") in (None, "", SERVICES):
		mention += " Conditions de paiement de la TVA : Sur les encaissements."

	notes = [f"<ram:IncludedNote>{tag('Content', mention)}</ram:IncludedNote>"]
	for code, text in (
		("PMD", settings.get("late_payment_note") or LATE_PAYMENT),
		("PMT", RECOVERY_COSTS),
		("AAB", settings.get("early_payment_note") or EARLY_PAYMENT),
	):
		notes.append(f"<ram:IncludedNote>{tag('Content', text)}{tag('SubjectCode', code)}</ram:IncludedNote>")
	return "\n\t\t".join(notes)


def get_transaction_type(doc, totals, settings):
	# The French rules only accept "already paid" with a due date and nothing left to pay
	is_paid = totals.prepaid == totals.grand_total and not totals.due and doc.get("due_date")
	return f"{get_operation_type(settings)[0]}{2 if is_paid else 1}"


def get_invoice_xml_content(doc):
	"""Return the EN 16931 XML of a Sales Invoice, or raise FacturXError if it would be wrong."""
	is_credit_note = bool(cint(doc.get("is_return")))
	# ERPNext stores credit notes as negative amounts, EN 16931 expects positive ones
	sign = -1 if is_credit_note else 1

	settings = frappe.get_cached_doc(SETTINGS)
	check_tax_rows(doc)
	seller = get_seller(doc)
	buyer = get_buyer(doc)
	lines = get_lines(doc, buyer, sign)
	breakdown = get_vat_breakdown(doc, lines, sign)
	totals = get_totals(doc, lines, breakdown, sign)

	allowance_total = sum(vat.allowance for vat in breakdown if vat.allowance > 0)
	charge_total = -sum(vat.allowance for vat in breakdown if vat.allowance < 0)
	currency = clean(doc.currency)

	payment_terms = ""
	if doc.get("due_date"):
		payment_terms = (
			f"<ram:SpecifiedTradePaymentTerms>{date_tag('DueDateDateTime', doc.due_date)}"
			"</ram:SpecifiedTradePaymentTerms>"
		)
	rounding = f"<ram:RoundingAmount>{totals.rounding}</ram:RoundingAmount>" if totals.rounding else ""
	prepaid = f"<ram:TotalPrepaidAmount>{totals.prepaid}</ram:TotalPrepaidAmount>" if totals.prepaid else ""

	xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<rsm:CrossIndustryInvoice xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"
	xmlns:ram="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"
	xmlns:udt="urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100"
	xmlns:qdt="urn:un:unece:uncefact:data:standard:QualifiedDataType:100"
	xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
	<rsm:ExchangedDocumentContext>
		<ram:BusinessProcessSpecifiedDocumentContextParameter>
			<ram:ID>{get_transaction_type(doc, totals, settings)}</ram:ID>
		</ram:BusinessProcessSpecifiedDocumentContextParameter>
		<ram:GuidelineSpecifiedDocumentContextParameter>
			<ram:ID>urn:cen.eu:en16931:2017</ram:ID>
		</ram:GuidelineSpecifiedDocumentContextParameter>
	</rsm:ExchangedDocumentContext>
	<rsm:ExchangedDocument>
		{tag("ID", doc.name)}
		<ram:TypeCode>{381 if is_credit_note else 380}</ram:TypeCode>
		{date_tag("IssueDateTime", doc.posting_date)}
		{get_notes_xml(settings)}
	</rsm:ExchangedDocument>
	<rsm:SupplyChainTradeTransaction>
		{"".join(get_line_xml(index, line) for index, line in enumerate(lines, start=1))}
		<ram:ApplicableHeaderTradeAgreement>
			{get_party_xml("SellerTradeParty", seller)}
			{get_party_xml("BuyerTradeParty", buyer)}
		</ram:ApplicableHeaderTradeAgreement>
		<ram:ApplicableHeaderTradeDelivery/>
		<ram:ApplicableHeaderTradeSettlement>
			{tag("PaymentReference", doc.name)}
			<ram:InvoiceCurrencyCode>{currency}</ram:InvoiceCurrencyCode>
			{get_payment_means_xml(doc, is_credit_note)}
			{"".join(get_trade_tax_xml(vat, amounts=True) for vat in breakdown)}
			{"".join(get_allowance_xml(vat) for vat in breakdown)}
			{payment_terms}
			<ram:SpecifiedTradeSettlementHeaderMonetarySummation>
				<ram:LineTotalAmount>{totals.lines}</ram:LineTotalAmount>
				<ram:ChargeTotalAmount>{money(charge_total)}</ram:ChargeTotalAmount>
				<ram:AllowanceTotalAmount>{money(allowance_total)}</ram:AllowanceTotalAmount>
				<ram:TaxBasisTotalAmount>{totals.basis}</ram:TaxBasisTotalAmount>
				<ram:TaxTotalAmount currencyID="{currency}">{totals.tax}</ram:TaxTotalAmount>
				{rounding}
				<ram:GrandTotalAmount>{totals.grand_total}</ram:GrandTotalAmount>
				{prepaid}
				<ram:DuePayableAmount>{totals.due}</ram:DuePayableAmount>
			</ram:SpecifiedTradeSettlementHeaderMonetarySummation>
			{get_original_invoice_xml(doc, is_credit_note)}
		</ram:ApplicableHeaderTradeSettlement>
	</rsm:SupplyChainTradeTransaction>
</rsm:CrossIndustryInvoice>"""
	return xml.encode("utf-8")


# --- PDF ---


# Factur-X metadata, with the description of its fields that PDF/A asks for (specification, 6.3).
# There is no pdfaid block on purpose: the PDF is not converted to PDF/A-3, so it must not claim to be.
XMP = """<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description rdf:about="" xmlns:fx="urn:factur-x:pdfa:CrossIndustryDocument:invoice:1p0#">
<fx:DocumentType>INVOICE</fx:DocumentType>
<fx:DocumentFileName>{file_name}</fx:DocumentFileName>
<fx:Version>1.0</fx:Version>
<fx:ConformanceLevel>EN 16931</fx:ConformanceLevel>
</rdf:Description>
<rdf:Description rdf:about=""
	xmlns:pdfaExtension="http://www.aiim.org/pdfa/ns/extension/"
	xmlns:pdfaSchema="http://www.aiim.org/pdfa/ns/schema#"
	xmlns:pdfaProperty="http://www.aiim.org/pdfa/ns/property#">
<pdfaExtension:schemas><rdf:Bag><rdf:li rdf:parseType="Resource">
<pdfaSchema:schema>Factur-X PDFA Extension Schema</pdfaSchema:schema>
<pdfaSchema:namespaceURI>urn:factur-x:pdfa:CrossIndustryDocument:invoice:1p0#</pdfaSchema:namespaceURI>
<pdfaSchema:prefix>fx</pdfaSchema:prefix>
<pdfaSchema:property><rdf:Seq>
{properties}
</rdf:Seq></pdfaSchema:property>
</rdf:li></rdf:Bag></pdfaExtension:schemas>
</rdf:Description>
</rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>"""

XMP_PROPERTY = """<rdf:li rdf:parseType="Resource">
<pdfaProperty:name>{name}</pdfaProperty:name>
<pdfaProperty:valueType>Text</pdfaProperty:valueType>
<pdfaProperty:category>external</pdfaProperty:category>
<pdfaProperty:description>{description}</pdfaProperty:description>
</rdf:li>"""

XMP_PROPERTIES = {
	"DocumentFileName": "The name of the embedded XML document",
	"DocumentType": "The type of the hybrid document in capital letters, e.g. INVOICE or ORDER",
	"Version": "The actual version of the standard applying to the embedded XML document",
	"ConformanceLevel": "The conformance level of the embedded XML document",
}


def get_xmp():
	properties = "\n".join(
		XMP_PROPERTY.format(name=name, description=description)
		for name, description in XMP_PROPERTIES.items()
	)
	return XMP.format(file_name=XML_FILE_NAME, properties=properties).encode("utf-8")


def add_factur_x_xml(writer, xml_bytes):
	"""Embed the XML with the details that Factur-X readers look for (specification, 6.2)."""
	embedded = writer.add_attachment(XML_FILE_NAME, xml_bytes)
	embedded.alternative_name = TextStringObject(XML_FILE_NAME)
	embedded.description = TextStringObject("Factur-X XML invoice")
	embedded.subtype = NameObject("/text/xml")
	embedded.size = NumberObject(len(xml_bytes))
	embedded.modification_date = datetime.now(timezone.utc)
	# "Data" and not "Alternative" or "Source": the page is not made from the XML and can show more than it.
	# France accepts the three values for EN 16931, Germany only "Alternative" (specification, 6.2.2).
	embedded.associated_file_relationship = NameObject("/Data")
	writer.root_object[NameObject("/AF")] = ArrayObject([embedded.pdf_object.indirect_reference])


def add_xmp(writer):
	stream = DecodedStreamObject()
	stream.set_data(get_xmp())
	stream[NameObject("/Type")] = NameObject("/Metadata")
	stream[NameObject("/Subtype")] = NameObject("/XML")
	writer.root_object[NameObject("/Metadata")] = writer._add_object(stream)


def generate_facturx_internal(pdf_bytes, xml_bytes):
	writer = PdfWriter()
	writer.pdf_header = "%PDF-1.7"
	for page in PdfReader(io.BytesIO(pdf_bytes)).pages:
		writer.add_page(page)
	add_factur_x_xml(writer, xml_bytes)
	add_xmp(writer)

	output = io.BytesIO()
	writer.write(output)
	return output.getvalue()


def build_factur_x_pdf(doc):
	from frappe.utils.pdf import get_pdf

	# The XML first: it is quick, and it refuses the invoices that cannot be described
	xml = get_invoice_xml_content(doc)
	print_format = frappe.get_cached_doc(SETTINGS).get("print_format") or None
	pdf = get_pdf(frappe.get_print(doc.doctype, doc.name, print_format=print_format))
	return generate_facturx_internal(pdf, xml)


def save_factur_x_pdf(doc, content):
	"""Attach the PDF as a private file, in place of the previous one.

	Frappe removes a deleted file from the disk at once, and a rollback does not bring it back. So the
	previous file is only deleted once the new one is committed. As both exist for a moment, Frappe may
	add 6 characters to the new name.
	"""
	previous = frappe.get_all(
		"File",
		filters={
			"attached_to_doctype": doc.doctype,
			"attached_to_name": doc.name,
			"file_name": ["like", f"{doc.name}_Factur-X%.pdf"],
		},
		pluck="name",
	)
	file = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": f"{doc.name}_Factur-X.pdf",
			"attached_to_doctype": doc.doctype,
			"attached_to_name": doc.name,
			"is_private": 1,
			"content": content,
		}
	).insert(ignore_permissions=True)
	if previous:
		frappe.db.after_commit.add(lambda: delete_files(previous))
	return file


def delete_files(names):
	"""Runs after a commit, so it needs its own. The new file is safe: a failure here is only logged."""
	try:
		for name in names:
			frappe.delete_doc("File", name, ignore_permissions=True)
	except Exception:
		frappe.db.rollback()
		frappe.log_error(title="Factur-X: previous file not deleted", message=frappe.get_traceback())
	frappe.db.commit()


def attach_factur_x_pdf(doc, method=None):
	"""Runs when a Sales Invoice is submitted. A failure warns the user but never blocks the invoice."""
	try:
		file = save_factur_x_pdf(doc, build_factur_x_pdf(doc))
	except Exception as error:
		frappe.log_error(
			title=f"Factur-X: {doc.name}"[:140],
			message=frappe.get_traceback(),
			reference_doctype=doc.doctype,
			reference_name=doc.name,
		)
		reason = clean(error) if isinstance(error, FacturXError) else _("See the Error Log for details.")
		frappe.msgprint(
			_("The Factur-X file of {0} was not created.").format(clean(doc.name)) + "<br>" + reason,
			title=_("Factur-X"),
			indicator="orange",
		)
		return None

	frappe.msgprint(_("Factur-X created: {0}").format(clean(file.file_name)), alert=True, indicator="green")
	return file.file_url


@frappe.whitelist(methods=["POST"])
def regenerate_factur_x(name):
	"""Create the Factur-X file again, from the button on a submitted Sales Invoice."""
	from e_invoicing import platforms

	doc = frappe.get_doc("Sales Invoice", name)
	doc.check_permission("write")
	if doc.docstatus != 1:
		frappe.throw(_("The invoice must be submitted."))
	if platforms.is_locked(doc):
		frappe.throw(_("This invoice was sent to the platform: its Factur-X file can no longer change."))
	return attach_factur_x_pdf(doc)
