frappe.ui.form.on("Pennylane Settings", {
	refresh(frm) {
		frm.add_custom_button("Tester la connexion", async () => {
			if (frm.is_dirty()) await frm.save();
			const { message } = await frappe.call({
				method: "e_invoicing.factur_x.doctype.pennylane_settings.pennylane_settings.test_connection",
				type: "POST",
				freeze: true,
			});
			const account = frappe.utils.escape_html(message.account || "");
			frappe.msgprint({
				title: "Pennylane",
				indicator: message.is_test ? "blue" : "green",
				message: message.is_test
					? `Connecté au compte de test « ${account} ». Rien ne sera envoyé aux clients.`
					: `Connecté au compte réel « ${account} ». Les factures seront envoyées aux clients.`,
			});
		});
	},
});
