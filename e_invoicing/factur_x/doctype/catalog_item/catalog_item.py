import frappe
from frappe.model.document import Document


class CatalogItem(Document):
	def validate(self):
		if self.published and (self.image or "").startswith("/private/"):
			frappe.msgprint(
				"La photo est un fichier privé : les visiteurs ne la verront pas. Ajoutez-la à nouveau en décochant « Privé ».",
				title="Catalogue",
				indicator="orange",
			)
