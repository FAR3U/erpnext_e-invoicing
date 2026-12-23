# e_invoicing

French e-invoicing for [ERPNext](https://github.com/frappe/erpnext) v15, on top of
[erpnext_france](https://github.com/scopen-coop/erpnext_france).

> **Status: in development.** Every change is tested on a new ERPNext v15 site. Try it on a test site first.

## What it does

- **Factur-X**: when a Sales Invoice is submitted, a PDF with the EN 16931 XML inside is attached to it. If
  the invoice cannot be described correctly, a warning gives the reason and the submission continues.
- **Approved platform** (plateforme agréée): a page to note the one you use, with a
  [guide in French](docs/plateforme-agreee.md). A button on the invoice opens its website, where you upload the
  Factur-X. The app does not send anything itself, so it works with any platform.
- **FEC**: legal accounting export, from a button on Fiscal Year.
- **Due dates**: the due dates of a draft follow its payment terms and its date.
- **Fixes for erpnext_france**: replaced in memory, so that app stays unmodified. The list is `FIXES` in
  `e_invoicing/erpnext_france_fixes.py`. They need the version of December 2026 or later: after an update,
  `bench migrate` warns about each fix that no longer finds its target.

## Installation

```bash
bench get-app https://github.com/scopen-coop/erpnext_france --branch version-15
bench get-app https://github.com/FAR3U/erpnext_e-invoicing --branch develop
bench --site <site> install-app erpnext_france e_invoicing
```

## Setup

The app adds a single field to ERPNext, on Customer. No company data is stored in the code. Fill in these
records in ERPNext:

| Record | Fields |
| --- | --- |
| Company | Tax ID (VAT number), SIRET, and an address chosen on the invoices |
| Bank Account | IBAN and Company Account (5121), with "Is Default" and "Is Company Account" ticked |
| Customer | SIRET or SIREN, Tax ID, and the electronic address if it is not the SIREN |
| Factur-X Settings | print format, goods or services, VAT on debits, payment notes, default credit days |
| Approved Platform | name, website and account of your platform: see the [guide](docs/plateforme-agreee.md) |

The settings apply to all the companies of the site. The printed invoice must show the same bank details and
legal mentions as the XML: check your print format.

## Known limits

- Sending to the platform and following the status are done on its website, not in ERPNext.
- Lines without VAT are only supported for reverse charge in the EU. Companies exempt from VAT (article
  293 B of the CGI) and exports outside the EU get a warning instead of a Factur-X.
- The same goes for invoices with ecotax or freight rows.
- The PDF has the Factur-X metadata, but is not converted to PDF/A-3.

## Development

Code style is checked with [pre-commit](https://pre-commit.com/#installation): run `pre-commit install` in the
app folder. Tests: `bench --site <test-site> run-tests --app e_invoicing`.
GitHub runs them on a new site with a French company at each push.

## License

GNU General Public License v3, see `LICENSE`.
