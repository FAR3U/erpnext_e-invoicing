frappe.ui.form.on("Fiscal Year", {
	refresh(frm) {
		if (frm.is_new() || !frappe.user.has_role("Accounts Manager")) return;

		frm.add_custom_button(__("Export FEC"), async () => {
			const companies = await frappe.db.get_list("Company", { pluck: "name", limit: 0 });
			if (companies.length === 1) {
				check_and_download_fec(companies[0], frm.doc.name);
				return;
			}
			frappe.prompt(
				{
					fieldname: "company",
					fieldtype: "Link",
					options: "Company",
					label: __("Company"),
					default: frappe.defaults.get_user_default("Company"),
					reqd: 1,
				},
				(values) => check_and_download_fec(values.company, frm.doc.name),
				__("Export FEC")
			);
		});
	},
});

async function check_and_download_fec(company, fiscal_year) {
	const args = { company, fiscal_year };
	const { message: fec } = await frappe.call({
		method: "e_invoicing.fec.check_fec",
		args,
		freeze: true,
	});
	if (!fec) return;

	const warnings = fec.warnings
		.map((warning) => `<li>${frappe.utils.escape_html(warning)}</li>`)
		.join("");

	const dialog = new frappe.ui.Dialog({
		title: fec.filename,
		fields: [
			{
				fieldname: "summary",
				fieldtype: "HTML",
				options: `
					<p>${__("Lines")}: ${fec.lines}<br>
					${__("Debit")}: ${fec.debit}<br>
					${__("Credit")}: ${fec.credit}</p>
					${warnings ? `<p><b>${__("To check")}</b></p><ul>${warnings}</ul>` : ""}`,
			},
		],
		primary_action_label: __("Download"),
		primary_action() {
			open_url_post("/api/method/e_invoicing.fec.download_fec", args);
			dialog.hide();
		},
	});
	dialog.show();
}
