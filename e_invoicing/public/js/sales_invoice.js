frappe.ui.form.on("Sales Invoice", {
	refresh(frm) {
		if (frm.doc.docstatus !== 1) return;
		add_factur_x_button(frm);
		add_platform_buttons(frm);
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

async function add_platform_buttons(frm) {
	if (!frm.has_perm("submit")) return;

	const name = frm.doc.name;
	const { message } = await frappe.call("e_invoicing.platforms.get_choices");
	// The user may have opened another invoice in the meantime
	if (frm.doc.name !== name || frm.doc.docstatus !== 1) return;

	const status = frm.doc.custom_platform_status;
	// Also after a sending to a test account: the server decides whether it can start again
	const can_send =
		!status ||
		frm.doc.custom_platform_test ||
		["Import en cours", "En vérification", "Non conforme", "Erreur d'envoi"].includes(status);

	if (message.platform && can_send) {
		frm.add_custom_button(`Envoyer à ${message.platform}`, () => send_to_platform(frm));
	}
	if (frm.doc.custom_platform_id) {
		frm.add_custom_button(`Actualiser le statut ${frm.doc.custom_platform_name}`, () =>
			call_platform(frm, "refresh_status", "Lecture du statut...").then(() => frm.reload_doc())
		);
	}
}

function call_platform(frm, method, message, args = {}) {
	return frappe.call({
		method: `e_invoicing.platforms.${method}`,
		type: "POST",
		args: { name: frm.doc.name, ...args },
		freeze: true,
		freeze_message: message,
	});
}

async function send_to_platform(frm) {
	const { message } = await call_platform(frm, "prepare", "Vérification...");
	const escape = frappe.utils.escape_html;
	const total = format_currency(frm.doc.grand_total, frm.doc.currency);
	const invoice = `${escape(frm.doc.name)}, ${escape(frm.doc.customer_name || frm.doc.customer)}, ${total}`;
	const platform = escape(message.platform);
	const account = escape(message.account || "");

	frappe.confirm(
		message.is_test
			? `Envoyer ${invoice} au <b>compte de test</b> « ${account} » de ${platform} ?`
			: `Envoyer ${invoice} au client par ${platform} (« ${account} ») ?<br><br>` +
					"<b>Un envoi ne peut pas être annulé</b> : une erreur se corrige par un avoir.",
		async () => {
			// Reload after an error too: the status may have changed
			try {
				await call_platform(frm, "send", "Envoi à la plateforme...", { platform: message.platform });
				frappe.show_alert({
					message: `Facture transmise à ${platform}, qui la vérifie avant l'envoi au client.`,
					indicator: "green",
				});
			} finally {
				frm.reload_doc();
			}
		}
	);
}
