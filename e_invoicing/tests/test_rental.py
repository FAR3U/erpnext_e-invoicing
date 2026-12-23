import ast
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from e_invoicing import rental

APP = Path(__file__).parent.parent
SCRIPT = APP / "public" / "js" / "rental.js"
NODE = shutil.which("node")
HALF_DAYS = [n / 2 for n in range(1, 161)]

# Whole-day values of the Client Scripts that rental.js replaces
WHOLE_DAYS = {
	**{1: 1, 2: 1.5, 3: 2, 4: 2.5, 5: 3, 6: 3.25, 7: 3.5, 8: 3.75, 9: 4, 10: 4.25, 11: 4.5, 12: 4.75},
	**{13: 5, 14: 5.25, 15: 5.5, 16: 5.75, 17: 5.95, 18: 6.15, 19: 6.35, 20: 6.5, 21: 6.65, 22: 6.8},
	**{23: 6.95, 24: 7.1, 25: 7.25, 26: 7.4, 27: 7.55, 28: 7.7, 29: 7.85, 30: 8},
	**{day: 8 + (day - 30) / 2 for day in range(31, 71)},
}

# A small imitation of the form, enough to run the handlers of rental.js
FORM = """
const handlers = {};
let timers = [];
global.locals = {};
global.setTimeout = (fn) => timers.push(fn);
global.clearTimeout = (id) => { if (id) timers[id - 1] = null; };
const run_timers = () => { while (timers.some(Boolean)) { const t = timers; timers = []; t.forEach((f) => f && f()); } };
const trigger = (dt, field, ...args) => ((handlers[dt] || {})[field] || []).forEach((fn) => fn(...args));
let frm;
global.frappe = {
	provide: () => { global.e_invoicing = global.e_invoicing || {}; e_invoicing.rental = e_invoicing.rental || {}; },
	show_alert: () => {},
	after_ajax: (fn) => fn(),
	ui: { form: { on: (dt, events) => {
		handlers[dt] = handlers[dt] || {};
		for (const key in events) (handlers[dt][key] = handlers[dt][key] || []).push(events[key]);
	} } },
	model: { set_value: (cdt, cdn, field, value) => {
		const row = locals[cdt][cdn];
		if (row[field] !== value) { row[field] = value; trigger(cdt, field, frm, cdt, cdn); }
		return { then: (fn) => fn() };
	} },
};
const open_form = (doctype, rows, values = {}) => {
	const cdt = doctype + " Item";
	rows.forEach((row, i) => Object.assign(row, { doctype: cdt, name: "row" + i }));
	locals[cdt] = Object.fromEntries(rows.map((row) => [row.name, row]));
	frm = { doc: { docstatus: 0, items: rows, ...values }, fields_dict: {} };
	if (doctype !== "Sales Order") frm.fields_dict.custom_details_coefficients = {};
	frm.set_value = (field, value) => {
		if (!(field in frm.fields_dict)) throw new Error("no field " + field);
		frm.doc[field] = value;
	};
	trigger(doctype, "refresh", frm);
	return frm;
};
const change = (row, field, value) => { frappe.model.set_value(row.doctype, row.name, field, value); run_timers(); };
const load = () => new Function(require("fs").readFileSync(process.argv[1], "utf8"))();
load();
"""


def run_js(code):
	"""Run `code` after loading rental.js in the imitated form. Return what it passes to `out`."""
	program = FORM + "const out = (v) => console.log(JSON.stringify(v));\n" + code
	result = subprocess.run(
		[NODE, "-e", program, str(SCRIPT)], capture_output=True, text=True, encoding="utf-8", check=False
	)
	if result.returncode:
		raise AssertionError(result.stderr)
	return json.loads(result.stdout)


class Row(SimpleNamespace):
	def get(self, key, default=None):
		return getattr(self, key, default)

	def precision(self, field):
		return 2


def make_row(price, days=3, base=100, **kwargs):
	values = {
		"name": "row1",
		"idx": 1,
		"item_name": "Console",
		"item_group": "Son",
		"custom_tarif_base_location": base,
		"custom_nombre_de_jours": days,
		"price_list_rate": price,
		"discount_percentage": 0,
		"pricing_rules": "",
	}
	row = Row(**{**values, **kwargs})
	if "rate" not in kwargs:
		row.rate = None if price is None else price * (1 - row.discount_percentage / 100)
	return row


class TestCoefficient(unittest.TestCase):
	def test_whole_days_are_unchanged(self):
		self.assertEqual({day: rental.get_coefficient(day) for day in range(1, 71)}, WHOLE_DAYS)
		self.assertEqual(rental.get_coefficient(71), 28.4)
		self.assertEqual(rental.get_coefficient(80), 32)

	def test_half_days_are_halfway(self):
		for days, coefficient in {0.5: 0.5, 1.5: 1.25, 2.5: 1.75, 3.5: 2.25, 69.5: 27.75, 70.5: 28.2}.items():
			self.assertEqual(rental.get_coefficient(days), coefficient)

	def test_never_decreases(self):
		values = [rental.get_coefficient(days) for days in HALF_DAYS]
		self.assertEqual(values, sorted(values))

	def test_same_table_in_javascript(self):
		script = SCRIPT.read_text(encoding="utf-8")
		table = re.search(r"COEFFICIENTS = (\[.*?\]);", script, re.S).group(1)
		self.assertEqual(ast.literal_eval(re.sub(r"//.*", "", table)), list(rental.COEFFICIENTS))
		self.assertEqual(float(re.search(r"EXTRA_DAY = ([\d.]+);", script).group(1)), rental.EXTRA_DAY)

	@unittest.skipUnless(NODE, "node is not installed")
	def test_same_result_in_javascript(self):
		result = run_js(f"out({HALF_DAYS}.map(e_invoicing.rental.get_coefficient));")
		self.assertEqual(result, [rental.get_coefficient(days) for days in HALF_DAYS])


@unittest.skipUnless(NODE, "node is not installed")
class TestForm(unittest.TestCase):
	def test_price_follows_days_and_keeps_discount(self):
		for doctype in ("Quotation", "Sales Order", "Sales Invoice"):
			row = run_js(
				f"const row = {{ price_list_rate: 100, discount_percentage: 10 }}; open_form('{doctype}', [row]);"
				"change(row, 'custom_nombre_de_jours', 2.5); change(row, 'custom_nombre_de_jours', 3); out(row);"
			)
			self.assertEqual(
				(row["custom_tarif_base_location"], row["price_list_rate"], row["rate"]), (100, 200, 180)
			)

	def test_global_fields_and_summary(self):
		doc = run_js(
			"""
			const rows = [{ price_list_rate: 100 }, { price_list_rate: 50, item_group: "Services" }];
			const form = open_form("Quotation", rows, { custom_durée_de_location: 4, custom_remise_globale_materiel: 20 });
			trigger("Quotation", "custom_durée_de_location", form); run_timers();
			trigger("Quotation", "custom_remise_globale_materiel", form); run_timers();
			out(form.doc);
			"""
		)
		self.assertEqual([row["price_list_rate"] for row in doc["items"]], [250, 200])
		self.assertEqual([row.get("discount_percentage") for row in doc["items"]], [20, None])
		self.assertEqual(doc["custom_details_coefficients"], "Coef appliqué pour 4 jours de location : 2.5")

	def test_loading_the_file_again_adds_no_handler(self):
		self.assertEqual(run_js("load(); load(); out(handlers['Quotation Item'].qty.length);"), 1)

	def test_copied_row_without_base_is_not_multiplied_twice(self):
		row = run_js(
			"""
			const row = { price_list_rate: 200, custom_nombre_de_jours: 3, so_detail: "x" };
			open_form("Sales Invoice", [row]);
			change(row, "qty", 2);
			const after_qty = row.price_list_rate;
			change(row, "custom_nombre_de_jours", 5);
			out({ ...row, after_qty });
			"""
		)
		self.assertEqual(
			(row["after_qty"], row["custom_tarif_base_location"], row["price_list_rate"]), (200, 100, 300)
		)

	def test_new_item_replaces_the_base_price(self):
		row = run_js(
			"""
			const row = { item_code: "A", price_list_rate: 200, custom_tarif_base_location: 100, custom_nombre_de_jours: 3 };
			open_form("Quotation", [row]);
			frappe.model.set_value(row.doctype, row.name, "item_code", "B");
			// The answer of the server can change the quantity before the price
			frappe.model.set_value(row.doctype, row.name, "qty", 1);
			frappe.model.set_value(row.doctype, row.name, "price_list_rate", 40);
			run_timers();
			out(row);
			"""
		)
		self.assertEqual((row["custom_tarif_base_location"], row["price_list_rate"]), (40, 80))

	def test_credit_note_keeps_its_price(self):
		row = run_js(
			"const row = { price_list_rate: 150, custom_tarif_base_location: 100, custom_nombre_de_jours: 3 };"
			"open_form('Sales Invoice', [row], { is_return: 1 }); change(row, 'qty', -1); out(row);"
		)
		self.assertEqual(row["price_list_rate"], 150)


class TestServerCheck(unittest.TestCase):
	def check(self, row, previous=None, **values):
		"""Run the hook. Return the price, the rate and the colours of the messages."""
		previous_doc = Row(items=[previous]) if previous else None
		doc = Row(**{"docstatus": 0, "items": [row], **values}, get_doc_before_save=lambda: previous_doc)
		with (
			patch.object(rental, "frappe") as frappe,
			patch.object(rental, "fmt_money", side_effect=lambda value, currency=None: f"{value:.2f}"),
		):
			rental.check_rental_prices(doc)
		self.message = " ".join(call.args[0] for call in frappe.msgprint.call_args_list)
		colours = [call.kwargs["indicator"] for call in frappe.msgprint.call_args_list]
		return row.price_list_rate, row.rate, colours

	def assert_untouched(self, row, previous=None, colours=(), **values):
		before = (row.price_list_rate, row.rate)
		self.assertEqual(self.check(row, previous, **values), (*before, list(colours)))

	def test_correct_price(self):
		self.assert_untouched(make_row(200))
		self.assert_untouched(make_row(300, item_group="Services"))
		self.assert_untouched(make_row(175, days=2.5))

	def test_new_row_with_the_price_of_one_day(self):
		self.assertEqual(self.check(make_row(500, base=500, item_group="Services")), (1500, 1500, ["blue"]))
		self.assertEqual(self.check(make_row(100, discount_percentage=10)), (200, 180, ["blue"]))

	def test_days_changed_without_the_price(self):
		self.assertEqual(self.check(make_row(200, days=5), make_row(200, days=3)), (300, 300, ["blue"]))

	def test_item_changed_without_the_coefficient(self):
		self.assertEqual(self.check(make_row(40, base=40), make_row(200)), (80, 80, ["blue"]))

	def test_manual_price_is_kept(self):
		orange = ["orange"]
		self.assert_untouched(make_row(1400, days=4, base=400, item_group="Services"), colours=orange)
		# One day charged on purpose: accepted on the second save, and after a change of days
		self.assert_untouched(make_row(100), make_row(200), orange)
		self.assert_untouched(make_row(100), make_row(100), orange)
		self.assert_untouched(make_row(150, days=5), make_row(150, days=3), orange)

	def test_final_rate_typed_by_the_user_is_kept(self):
		self.assert_untouched(make_row(100, rate=80), colours=["orange"])
		self.assert_untouched(make_row(100, rate=120, margin_rate_or_amount=20), colours=["orange"])

	def test_copied_rows_are_kept(self):
		for field in rental.SOURCE_ROW_FIELDS:
			self.assert_untouched(make_row(100, **{field: "x"}), colours=["orange"])
		self.assert_untouched(make_row(100), amended_from="D-1", colours=["orange"])

	def test_ignored_documents(self):
		for values in ({"docstatus": 1}, {"docstatus": 2}, {"is_return": 1}, {"is_consolidated": 1}):
			self.assert_untouched(make_row(100), **values)

	def test_ignored_rows(self):
		self.assert_untouched(make_row(100, base=0))
		self.assert_untouched(make_row(100, base=None))
		self.assert_untouched(make_row(100, days=0))
		self.assert_untouched(make_row(None))
		self.assert_untouched(make_row(100, pricing_rules='["PR-1"]'))
		self.assert_untouched(make_row(100, is_free_item=1))
		self.assert_untouched(make_row(100, pos_invoice="POS-1"))

	def test_rounded_base_price_gives_no_message(self):
		# 1000 for 30 days is 125 a day; 100 for 6 days is 30.769..., stored as 30.77
		self.assert_untouched(make_row(100, days=6, base=30.77))

	def test_one_message_with_escaped_names(self):
		rows = [make_row(150, item_name="<b>A</b>"), make_row(160, name="row2", idx=2)]
		self.assertEqual(self.check(rows[0], items=rows)[2], ["orange"])
		self.assertIn("Ligne", self.message)
		self.assertNotIn("<b>A", self.message)


class TestFixtures(unittest.TestCase):
	def load(self, name):
		return {row["name"]: row for row in json.loads((APP / "fixtures" / name).read_text(encoding="utf-8"))}

	def test_replaced_scripts_are_disabled(self):
		scripts = self.load("client_script.json")
		for name in ("Invoice Coefficient", "Quote Coefficient", "Due Date"):
			self.assertEqual(scripts[name]["enabled"], 0)

	def test_base_price_is_copied_from_quotation_to_invoice(self):
		fields = self.load("custom_field.json")
		for doctype in ("Quotation Item", "Sales Order Item", "Sales Invoice Item"):
			field = fields[f"{doctype}-custom_tarif_base_location"]
			self.assertEqual((field["dt"], field["fieldtype"], field["no_copy"]), (doctype, "Currency", 0))
