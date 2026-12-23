// Rental prices on Quotation, Sales Order and Sales Invoice.
// The price is the base price of one day x a coefficient that depends on the number of days.
// rental.py checks the result when a draft is saved.

frappe.provide("e_invoicing.rental");

(() => {
	const rental = e_invoicing.rental;

	// Each of the three forms loads this file, but handlers must be added only once per page load.
	if (rental.get_coefficient) return;

	// Coefficient for 1, 2, 3... days. Keep identical to rental.py: test_rental.py compares them.
	// prettier-ignore
	const COEFFICIENTS = [
		1, 1.5, 2, 2.5, 3, 3.25, 3.5, 3.75, 4, 4.25, // 1 to 10 days
		4.5, 4.75, 5, 5.25, 5.5, 5.75, 5.95, 6.15, 6.35, 6.5, // 11 to 20
		6.65, 6.8, 6.95, 7.1, 7.25, 7.4, 7.55, 7.7, 7.85, 8, // 21 to 30
		8.5, 9, 9.5, 10, 10.5, 11, 11.5, 12, 12.5, 13, // 31 to 40
		13.5, 14, 14.5, 15, 15.5, 16, 16.5, 17, 17.5, 18, // 41 to 50
		18.5, 19, 19.5, 20, 20.5, 21, 21.5, 22, 22.5, 23, // 51 to 60
		23.5, 24, 24.5, 25, 25.5, 26, 26.5, 27, 27.5, 28, // 61 to 70
	];
	const LAST_DAY = COEFFICIENTS.length;
	const EXTRA_DAY = 0.4;

	const DAYS = "custom_nombre_de_jours";
	const BASE = "custom_tarif_base_location";
	const DURATION = "custom_durée_de_location";
	const DISCOUNT = "custom_remise_globale_materiel";
	const SUMMARY = "custom_details_coefficients";

	const round = (value) => Math.round(value * 10000) / 10000;
	const is_service = (row) => ["Service", "Services"].includes(row.item_group);

	// Rows copied from another document. Without a base price, their price already includes the days.
	const is_copied = (row) => Boolean(row.quotation_item || row.so_detail || row.dn_detail);

	// Row name -> number of days that its price includes, for copied rows without a base price
	const days_in_price = {};
	const row_timers = {};
	// Rows whose item has just changed: until the new price arrives, they hold the previous item's price
	const waiting_for_price = new Set();

	// Part of a day is priced between the two neighbouring whole days
	rental.get_coefficient = (days) => {
		if (days < 1) return days;
		if (days >= LAST_DAY) return round(COEFFICIENTS[LAST_DAY - 1] + (days - LAST_DAY) * EXTRA_DAY);

		const whole = Math.floor(days);
		const lower = COEFFICIENTS[whole - 1];
		return round(lower + (COEFFICIENTS[whole] - lower) * (days - whole));
	};

	const get_factor = (row, days) => (is_service(row) ? days : rental.get_coefficient(days));

	const get_base = (row) => {
		if (row[BASE]) return row[BASE];
		if (waiting_for_price.has(row.name)) return 0;
		if (!(row.price_list_rate > 0)) return 0;
		if (!is_copied(row)) return row.price_list_rate;

		const days = days_in_price[row.name];
		return days ? row.price_list_rate / get_factor(row, days) : 0;
	};

	const apply_price = (frm, cdt, cdn) => {
		const row = locals[cdt] && locals[cdt][cdn];
		// A credit note keeps the prices of its invoice
		if (!row || frm.doc.docstatus !== 0 || frm.doc.is_return) return;

		const base = get_base(row);
		if (!base) return;
		if (!row[BASE]) frappe.model.set_value(cdt, cdn, BASE, base);

		const factor = get_factor(row, row[DAYS] || 1);
		const price = base * factor;

		// The base price is stored rounded to the cent, and the factor multiplies that rounding
		if (Math.abs((row.price_list_rate || 0) - price) > 0.01 + 0.005 * factor) {
			frappe.model.set_value(cdt, cdn, "price_list_rate", price).then(() => {
				const discount = row.discount_percentage || 0;
				frappe.model.set_value(cdt, cdn, "rate", price * (1 - discount / 100));
			});
		}
		update_summary_later(frm);
	};

	// Wait for the item details, which contain the price
	const apply_price_later = (frm, cdt, cdn) => {
		clearTimeout(row_timers[cdn]);
		row_timers[cdn] = setTimeout(() => {
			delete row_timers[cdn];
			frappe.after_ajax(() => {
				waiting_for_price.delete(cdn);
				apply_price(frm, cdt, cdn);
			});
		}, 500);
	};

	const update_summary = (frm) => {
		// Sales Order does not have this field
		if (!frm.fields_dict[SUMMARY] || frm.doc.docstatus !== 0) return;

		const days = (frm.doc.items || [])
			.filter((row) => !is_service(row) && row[DAYS] > 1)
			.map((row) => row[DAYS]);
		const summary = [...new Set(days)]
			.sort((a, b) => a - b)
			.map((d) => `Coef appliqué pour ${d} jours de location : ${rental.get_coefficient(d)}`)
			.join("\n");

		if ((frm.doc[SUMMARY] || "") !== summary) frm.set_value(SUMMARY, summary);
	};

	const update_summary_later = (frm, delay = 500) => {
		clearTimeout(frm.rental_summary_timeout);
		frm.rental_summary_timeout = setTimeout(() => update_summary(frm), delay);
	};

	const form_events = {
		refresh(frm) {
			if (frm.doc.docstatus !== 0) return;
			(frm.doc.items || []).forEach((row) => {
				if (is_copied(row) && !row[BASE]) days_in_price[row.name] = row[DAYS] || 1;
			});
		},

		[DURATION](frm) {
			const days = frm.doc[DURATION];
			if (!days) return;

			(frm.doc.items || []).forEach((row) => {
				frappe.model.set_value(row.doctype, row.name, DAYS, days);
			});
			frappe.show_alert({ message: "Jours appliqués à toutes les lignes", indicator: "green" });
			update_summary_later(frm, 1000);
		},

		[DISCOUNT](frm) {
			const discount = frm.doc[DISCOUNT];
			if (discount === undefined || discount === null) return;

			(frm.doc.items || []).forEach((row) => {
				if (!is_service(row)) {
					frappe.model.set_value(row.doctype, row.name, "discount_percentage", discount);
				}
			});
			frappe.show_alert({
				message: "Remise appliquée sur le matériel (hors services)",
				indicator: "green",
			});
		},
	};

	const row_events = {
		item_code(frm, cdt, cdn) {
			// The base price and the days of the previous item do not apply to the new price
			const row = locals[cdt][cdn];
			row[BASE] = 0;
			days_in_price[cdn] = 1;
			waiting_for_price.add(cdn);
			apply_price_later(frm, cdt, cdn);
		},

		price_list_rate(frm, cdt, cdn) {
			waiting_for_price.delete(cdn);
			const row = locals[cdt][cdn];
			if (row[BASE] || frm.doc.is_return) return;

			const base = get_base(row);
			if (!base) return;
			frappe.model.set_value(cdt, cdn, BASE, base);
			apply_price_later(frm, cdt, cdn);
		},

		qty: apply_price,
		[DAYS]: apply_price,

		items_remove(frm) {
			update_summary_later(frm);
		},
	};

	["Quotation", "Sales Order", "Sales Invoice"].forEach((doctype) => {
		frappe.ui.form.on(doctype, form_events);
		frappe.ui.form.on(`${doctype} Item`, row_events);
	});
})();
