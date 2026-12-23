frappe.ui.form.on("Sales Invoice", {
	refresh(frm) {
		if (frm.doc.docstatus !== 1) return;
		add_factur_x_button(frm);
		add_platform_button(frm);
	},
});

function add_factur_x_button(frm) {
	if (!frm.has_perm("write")) return;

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
}

async function add_platform_button(frm) {
	const name = frm.doc.name;
	const { message } = await frappe.call(
		"e_invoicing.factur_x.doctype.approved_platform.approved_platform.get_portal"
	);
	// The user may have opened another invoice in the meantime
	if (!message.url || frm.doc.name !== name || frm.doc.docstatus !== 1) return;

	frm.add_custom_button(`Ouvrir ${message.name || "la plateforme"}`, () =>
		window.open(message.url, "_blank", "noopener")
	);
}
