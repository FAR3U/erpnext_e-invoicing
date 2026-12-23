import frappe
from frappe.model.document import Document


class FacturXSettings(Document):
	def validate(self):
		from e_invoicing import platforms

		if self.platform and self.platform not in platforms.get_platforms():
			frappe.throw(f"Plateforme inconnue : {frappe.utils.escape_html(self.platform)}")
