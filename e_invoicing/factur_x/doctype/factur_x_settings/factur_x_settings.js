frappe.ui.form.on("Factur-X Settings", {
	async refresh(frm) {
		const { message } = await frappe.call("e_invoicing.platforms.get_choices");
		frm.set_df_property("platform", "options", message.platforms);
		// A platform of this app or of another one has its settings in "<name> Settings"
		if (frm.doc.platform && frappe.model.can_read(`${frm.doc.platform} Settings`)) {
			frm.add_custom_button(`Réglages ${frm.doc.platform}`, () =>
				frappe.set_route("Form", `${frm.doc.platform} Settings`)
			);
		}
	},
});
