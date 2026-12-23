import frappe
from frappe.model.document import Document


class ApprovedPlatform(Document):
	def validate(self):
		for field in ("portal_url", "api_url"):
			url = (self.get(field) or "").strip()
			if url and not url.startswith("https://"):
				frappe.throw(f"L'adresse doit commencer par https:// : {frappe.utils.escape_html(url)}")
			self.set(field, url)


@frappe.whitelist()
def get_portal():
	"""Return what the button on the invoice needs. Users of invoices cannot read the page itself."""
	frappe.has_permission("Sales Invoice", throw=True)
	platform = frappe.get_cached_doc("Approved Platform")
	return {"name": platform.get("platform_name") or "", "url": platform.get("portal_url") or ""}
