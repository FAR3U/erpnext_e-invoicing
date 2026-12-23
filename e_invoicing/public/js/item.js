frappe.ui.form.on("Item", {
	refresh(frm) {
		if (frm.is_new() || !frappe.model.can_create("Catalog Item")) return;

		frm.add_custom_button("Catalogue du site", async () => {
			const { message } = await frappe.db.get_value("Catalog Item", { item: frm.doc.name }, "name");
			if (message && message.name) {
				frappe.set_route("Form", "Catalog Item", message.name);
			} else {
				frappe.new_doc("Catalog Item", { item: frm.doc.name });
			}
		});
	},
});
