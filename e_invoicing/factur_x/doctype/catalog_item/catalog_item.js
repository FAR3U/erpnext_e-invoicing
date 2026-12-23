frappe.ui.form.on("Catalog Item", {
	refresh(frm) {
		if (!frm.is_new()) {
			frm.add_custom_button("Voir le catalogue", () => window.open("/catalogue"));
		}
	},
});
