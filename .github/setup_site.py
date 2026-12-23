"""Fill in the setup screen of ERPNext with a made-up French company. Used by the automatic tests."""

import frappe

frappe.init(site="test_site", sites_path=".")
frappe.connect()

from frappe.desk.page.setup_wizard.setup_wizard import setup_complete
from frappe.utils import now_datetime

year = now_datetime().year
result = setup_complete(
	{
		"language": "English",
		"country": "France",
		"currency": "EUR",
		"timezone": "Europe/Paris",
		"full_name": "Test User",
		"email": "test@example.com",
		"password": "a-made-up-Password-42",
		"company_name": "Société Exemple",
		"company_abbr": "SE",
		"chart_of_accounts": "France - Plan Comptable General 2025 avec code",
		"fy_start_date": f"{year}-01-01",
		"fy_end_date": f"{year}-12-31",
		"setup_demo": 0,
	}
)
frappe.db.commit()
print("Setup:", result)
if not frappe.db.exists("Company", "Société Exemple"):
	raise SystemExit("The company was not created")
frappe.destroy()
