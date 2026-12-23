app_name = "e_invoicing"
app_title = "Factur-X"
app_publisher = "e_invoicing contributors"
app_description = "Factur-X"
app_email = ""
app_license = "unlicense"

# Apps
# ------------------

# required_apps = []

# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "e_invoicing",
# 		"logo": "/assets/e_invoicing/logo.png",
# 		"title": "Factur-X",
# 		"route": "/e_invoicing",
# 		"has_permission": "e_invoicing.api.permission.has_app_permission"
# 	}
# ]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/e_invoicing/css/e_invoicing.css"
# app_include_js = "/assets/e_invoicing/js/e_invoicing.js"

# include js, css files in header of web template
# web_include_css = "/assets/e_invoicing/css/e_invoicing.css"
# web_include_js = "/assets/e_invoicing/js/e_invoicing.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "e_invoicing/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
doctype_js = {
	"Fiscal Year": "public/js/fiscal_year.js",
	"Item": "public/js/item.js",
	"Quotation": "public/js/rental.js",
	"Sales Invoice": ["public/js/sales_invoice.js", "public/js/rental.js"],
	"Sales Order": "public/js/rental.js",
}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "e_invoicing/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "e_invoicing.utils.jinja_methods",
# 	"filters": "e_invoicing.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "e_invoicing.install.before_install"
# after_install = "e_invoicing.install.after_install"

# Uninstallation
# ------------

# before_uninstall = "e_invoicing.uninstall.before_uninstall"
# after_uninstall = "e_invoicing.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "e_invoicing.utils.before_app_install"
# after_app_install = "e_invoicing.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "e_invoicing.utils.before_app_uninstall"
# after_app_uninstall = "e_invoicing.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "e_invoicing.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events

doc_events = {
 	"Sales Invoice": {
        "before_validate": [
            "e_invoicing.rental.check_rental_prices",
            "e_invoicing.erpnext_france_fixes.before_validate",
            "e_invoicing.due_dates.before_validate",
        ],
        "before_cancel": "e_invoicing.pennylane.block_cancel",
        "on_submit": "e_invoicing.utils.attach_factur_x_pdf",
        "on_cancel": "e_invoicing.transaction_log.log_cancellation",
    },
    "Purchase Invoice": {
        "before_validate": "e_invoicing.due_dates.before_validate",
    },
    "Quotation": {
        "before_validate": [
            "e_invoicing.rental.check_rental_prices",
            "e_invoicing.erpnext_france_fixes.before_validate",
        ],
    },
    "Sales Order": {
        "before_validate": [
            "e_invoicing.rental.check_rental_prices",
            "e_invoicing.erpnext_france_fixes.before_validate",
        ],
    },
    "Payment Entry": {
        "before_validate": "e_invoicing.erpnext_france_fixes.before_validate",
        "on_cancel": "e_invoicing.transaction_log.log_cancellation",
    },
    "Item": {
        "on_update": "e_invoicing.renting_price.update_renting_price",
    },
 }

# Every migrate resets these records to the version in the fixtures folder. After changing one in the
# ERP, save it in the app with: bench --site ERP export-fixtures --app e_invoicing
fixtures = [
	{"dt": "Role", "filters": [["name", "in", ("Catalogue Site Web",)]]},
	{
		"dt": "Client Script",
		"filters": [
			[
				"name",
				"in",
				("Auto Create Renting Price", "Due Date", "Invoice Coefficient", "Quote Coefficient"),
			]
		],
	},
	{
		"dt": "Custom Field",
		"filters": [
			[
				"name",
				"in",
				(
					"Item-custom_standard_renting_rate",
					"Quotation-custom_section_break_wbdoy",
					"Quotation-custom_durée_de_location",
					"Quotation-custom_column_break_n9c4s",
					"Quotation-custom_remise_globale_materiel",
					"Quotation-custom_details_coefficients",
					"Quotation Item-custom_section_break_qwo55",
					"Quotation Item-custom_affectation",
					"Quotation Item-custom_nombre_de_jours",
					"Quotation Item-custom_tarif_base_location",
					"Sales Invoice-custom_siret",
					"Sales Invoice-custom_section_break_ruk7b",
					"Sales Invoice-custom_durée_de_location",
					"Sales Invoice-custom_column_break_4sdxw",
					"Sales Invoice-custom_remise_globale_materiel",
					"Sales Invoice-custom_details_coefficients",
					"Sales Invoice Item-custom_section_break_vasl4",
					"Sales Invoice Item-custom_affectation",
					"Sales Invoice Item-custom_nombre_de_jours",
					"Sales Invoice Item-custom_tarif_base_location",
					"Sales Order Item-custom_nombre_de_jours",
					"Sales Order Item-custom_tarif_base_location",
					"Sales Invoice-custom_pennylane_section",
					"Sales Invoice-custom_pennylane_status",
					"Sales Invoice-custom_pennylane_message",
					"Sales Invoice-custom_pennylane_column",
					"Sales Invoice-custom_pennylane_sent_on",
					"Sales Invoice-custom_pennylane_id",
					"Sales Invoice-custom_pennylane_test",
					"Sales Invoice-custom_pennylane_company",
					"Customer-custom_adresse_electronique",
				),
			]
		],
	},
	{
		"dt": "Print Format",
		"filters": [
			[
				"name",
				"in",
				("Devis Location Fair", "Facture Location FAIR", "Facture Location Fair Compacte"),
			]
		],
	},
]

before_migrate = ["e_invoicing.erpnext_france_fixes.apply_fixes"]
after_migrate = ["e_invoicing.erpnext_france_fixes.after_migrate"]

# Scheduled Tasks
# ---------------

scheduler_events = {"hourly_long": ["e_invoicing.pennylane.refresh_all"]}

# scheduler_events = {
# 	"all": [
# 		"e_invoicing.tasks.all"
# 	],
# 	"daily": [
# 		"e_invoicing.tasks.daily"
# 	],
# 	"hourly": [
# 		"e_invoicing.tasks.hourly"
# 	],
# 	"weekly": [
# 		"e_invoicing.tasks.weekly"
# 	],
# 	"monthly": [
# 		"e_invoicing.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "e_invoicing.install.before_tests"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "e_invoicing.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "e_invoicing.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
before_request = ["e_invoicing.erpnext_france_fixes.apply_fixes"]
# after_request = ["e_invoicing.utils.after_request"]

# Job Events
# ----------
before_job = ["e_invoicing.erpnext_france_fixes.apply_fixes"]
# after_job = ["e_invoicing.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"e_invoicing.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Translation
# ------------
# List of apps whose translatable strings should be excluded from this app's translations.
# ignore_translatable_strings_from = []

