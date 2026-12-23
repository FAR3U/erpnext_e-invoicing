import frappe
from frappe.model.document import Document


class PennylaneSettings(Document):
	def validate(self):
		self.site = frappe.local.site


@frappe.whitelist(methods=["POST"])
def test_connection():
	from e_invoicing import pennylane, platforms, utils

	frappe.get_doc("Pennylane Settings").check_permission("write")
	company = frappe.defaults.get_global_default("company")
	try:
		return pennylane.get_connection(company)
	except pennylane.PennylaneError as error:
		platforms.show_error(utils.clean(error))
