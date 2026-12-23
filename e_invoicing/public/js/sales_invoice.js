frappe.ui.form.on("Sales Invoice", {
	refresh(frm) {
		if (frm.doc.docstatus !== 1 || !frm.has_perm("write")) return;

		frm.add_custom_button(__("Regenerate Factur-X"), () => {
			frappe.confirm(
				__("Create the Factur-X file again? It replaces the one attached to this invoice."),
				() =>
					frappe
						.call({
							method: "e_invoicing.utils.regenerate_factur_x",
							type: "POST",
							args: { name: frm.doc.name },
							freeze: true,
							freeze_message: __("Creating the Factur-X file..."),
						})
						.then(() => frm.reload_doc())
			);
		});
	},
});
