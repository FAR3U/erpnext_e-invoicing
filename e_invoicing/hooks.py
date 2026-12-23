app_name = "e_invoicing"
app_title = "Factur-X"
app_publisher = "e_invoicing contributors"
app_description = "French e-invoicing for ERPNext: Factur-X and FEC"
app_email = ""
app_license = "GNU General Public License (v3)"

required_apps = ["frappe/erpnext", "scopen-coop/erpnext_france"]

doctype_js = {
	"Fiscal Year": "public/js/fiscal_year.js",
	"Sales Invoice": "public/js/sales_invoice.js",
}

doc_events = {
	"Sales Invoice": {
		"before_validate": [
			"e_invoicing.erpnext_france_fixes.before_validate",
			"e_invoicing.due_dates.before_validate",
		],
		"on_submit": "e_invoicing.utils.attach_factur_x_pdf",
		"on_cancel": "e_invoicing.transaction_log.log_cancellation",
	},
	"Purchase Invoice": {
		"before_validate": "e_invoicing.due_dates.before_validate",
	},
	"Quotation": {
		"before_validate": "e_invoicing.erpnext_france_fixes.before_validate",
	},
	"Sales Order": {
		"before_validate": "e_invoicing.erpnext_france_fixes.before_validate",
	},
	"Payment Entry": {
		"before_validate": "e_invoicing.erpnext_france_fixes.before_validate",
		"on_cancel": "e_invoicing.transaction_log.log_cancellation",
	},
}

# Every migrate resets these records to the version in the fixtures folder. After changing one on a
# site, save it in the app with: bench --site <site> export-fixtures --app e_invoicing
fixtures = [{"dt": "Custom Field", "filters": [["name", "in", ("Customer-electronic_address",)]]}]

before_migrate = ["e_invoicing.erpnext_france_fixes.apply_fixes"]
after_migrate = ["e_invoicing.erpnext_france_fixes.after_migrate"]

before_request = ["e_invoicing.erpnext_france_fixes.apply_fixes"]
before_job = ["e_invoicing.erpnext_france_fixes.apply_fixes"]
