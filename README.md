# e_invoicing

French e-invoicing for [ERPNext](https://github.com/frappe/erpnext) v15, on top of
[erpnext_france](https://github.com/scopen-coop/erpnext_france).

> **Status: in development.** The code is tested with a simulated Frappe only. Try it on a test site first.

## What it does

- **Factur-X**: when a Sales Invoice is submitted, a PDF with the EN 16931 XML inside is attached to it. If
  the invoice cannot be described correctly, a warning gives the reason and the submission continues.
- **Approved platform** (plateforme agréée): choose the one that sends your invoices and follow their status.
  Pennylane is included and other apps can add theirs. Without one, download the Factur-X from the invoice and
  upload it to any platform yourself.
- **FEC**: legal accounting export, from a button on Fiscal Year.
- **Due dates**: the due dates of a draft follow its payment terms and its date.
- **Fixes for erpnext_france**: replaced in memory, so that app stays unmodified. The list is `FIXES` in
  `e_invoicing/erpnext_france_fixes.py`.

## Installation

```bash
bench get-app https://github.com/scopen-coop/erpnext_france --branch version-15
bench get-app https://github.com/FAR3U/erpnext_e-invoicing --branch develop
bench --site <site> install-app erpnext_france e_invoicing
```

## Setup

No company data is stored in the code. Fill in these records in ERPNext:

| Record | Fields |
| --- | --- |
| Company | Tax ID (VAT number), SIRET, and an address chosen on the invoices |
| Bank Account | IBAN, with "Is Default" and "Is Company Account" ticked |
| Customer | SIRET or SIREN, Tax ID, and the electronic address if it is not the SIREN |
| Factur-X Settings | approved platform, print format, goods or services, VAT on debits, payment notes, default credit days |
| Pennylane Settings | only if you choose Pennylane: API token. Start with the token of a test account |

The settings apply to all the companies of the site. The printed invoice must show the same bank details and
legal mentions as the XML: check your print format.

## Add a platform

Write a module with the five functions described in `e_invoicing/platforms.py`, and register it in the hooks of
your app. It then appears in Factur-X Settings:

```python
e_invoicing_platforms = {"My Platform": "my_app.my_platform"}
```

`e_invoicing/pennylane.py` is a complete example.

## Known limits

- Lines without VAT are only supported for reverse charge in the EU. Companies exempt from VAT (article
  293 B of the CGI) and exports outside the EU get a warning instead of a Factur-X.
- The same goes for invoices with ecotax or freight rows.
- The PDF has the Factur-X metadata, but is not converted to PDF/A-3.

## Development

Code style is checked with [pre-commit](https://pre-commit.com/#installation): run `pre-commit install` in the
app folder. Tests: `bench --site <test-site> run-tests --app e_invoicing`.

## License

GNU General Public License v3, see `LICENSE`.
