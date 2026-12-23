import frappe
from frappe.model.document import Document


class CatalogItem(Document):
	def validate(self):
		if self.published and (self.photo or "").startswith("/private/"):
			frappe.msgprint(
				"La photo est un fichier privé : le site ne pourra pas l'afficher. Ajoutez-la à nouveau en décochant « Privé ».",
				title="Catalogue",
				indicator="orange",
			)
