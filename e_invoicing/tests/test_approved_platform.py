"""Tests of the page that describes the platform. They need no database."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

import frappe

from e_invoicing.factur_x.doctype.approved_platform import approved_platform

APP = Path(__file__).parent.parent
FOLDER = APP / "factur_x" / "doctype" / "approved_platform"


class TestApprovedPlatform(unittest.TestCase):
	def test_the_invoice_only_gets_the_name_and_the_address(self):
		doc = frappe._dict(platform_name="P", portal_url="https://p.example", api_secret="s", client_id="c")
		with (
			patch.object(approved_platform.frappe, "get_cached_doc", return_value=doc),
			patch.object(approved_platform.frappe, "has_permission", create=True) as has_permission,
		):
			self.assertEqual(approved_platform.get_portal(), {"name": "P", "url": "https://p.example"})
		has_permission.assert_called_once_with("Sales Invoice", throw=True)

	def test_the_key_is_encrypted_and_only_for_administrators(self):
		doctype = json.loads((FOLDER / "approved_platform.json").read_text(encoding="utf-8"))
		types = {field["fieldname"]: field["fieldtype"] for field in doctype["fields"]}
		self.assertEqual(types["api_secret"], "Password")
		self.assertEqual([row["role"] for row in doctype["permissions"]], ["System Manager"])

	def test_the_linked_guide_exists(self):
		text = (FOLDER / "approved_platform.json").read_text(encoding="utf-8")
		path = text.split("/blob/main/")[1].split("\\")[0]
		self.assertTrue((APP.parent / path).is_file(), path)
