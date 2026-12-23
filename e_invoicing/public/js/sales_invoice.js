frappe.ui.form.on("Sales Invoice", {
	refresh(frm) {
		if (frm.doc.docstatus !== 1) return;
		add_factur_x_button(frm);
		add_pennylane_buttons(frm);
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

function add_pennylane_buttons(frm) {
	if (!frm.has_perm("submit")) return;

	const status = frm.doc.custom_pennylane_status;
	// Also after a sending to a test account: the server decides whether it can start again
	const can_send =
		!status ||
		frm.doc.custom_pennylane_test ||
		["Import en cours", "En vérification", "Non conforme", "Erreur d'envoi"].includes(status);

	if (can_send) frm.add_custom_button("Envoyer à Pennylane", () => send_to_pennylane(frm));
	if (frm.doc.custom_pennylane_id) {
		frm.add_custom_button("Actualiser le statut Pennylane", () =>
			call_pennylane(frm, "refresh_status", "Lecture du statut...")
				.then(() => frm.reload_doc())
		);
	}
}

function call_pennylane(frm, method, message) {
	return frappe.call({
		method: `e_invoicing.pennylane.${method}`,
		type: "POST",
		args: { name: frm.doc.name },
		freeze: true,
		freeze_message: message,
	});
}

async function send_to_pennylane(frm) {
	const { message } = await call_pennylane(frm, "prepare", "Vérification...");
	const escape = frappe.utils.escape_html;
	const total = format_currency(frm.doc.grand_total, frm.doc.currency);
	const invoice = `${escape(frm.doc.name)}, ${escape(frm.doc.customer_name || frm.doc.customer)}, ${total}`;
	const account = escape(message.account || "");

	frappe.confirm(
		message.is_test
			? `Envoyer ${invoice} au <b>compte de test</b> « ${account} » ?`
			: `Envoyer ${invoice} au client par Pennylane (« ${account} ») ?<br><br>` +
					"<b>Un envoi ne peut pas être annulé</b> : une erreur se corrige par un avoir.",
		async () => {
			// Reload after an error too: the status may have changed
			try {
				await call_pennylane(frm, "send", "Import dans Pennylane...");
				frappe.show_alert({
					message: "Facture importée. Pennylane la vérifie, puis elle sera envoyée.",
					indicator: "green",
				});
			} finally {
				frm.reload_doc();
			}
		}
	);
}
