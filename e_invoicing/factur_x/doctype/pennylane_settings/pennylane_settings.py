import frappe
from frappe.model.document import Document


class PennylaneSettings(Document):
	def validate(self):
		self.site = frappe.local.site


@frappe.whitelist(methods=["POST"])
def test_connection():
	from e_invoicing import pennylane, utils

	frappe.get_doc("Pennylane Settings").check_permission("write")
	company = frappe.defaults.get_global_default("company")
	try:
		account = pennylane.get_account(pennylane.get_client(), company)
	except pennylane.PennylaneError as error:
		pennylane.show_error(utils.clean(error))
	return {"account": account.name, "is_test": account.is_test}
