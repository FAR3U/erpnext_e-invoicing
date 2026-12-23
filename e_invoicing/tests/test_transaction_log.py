import unittest
from types import SimpleNamespace
from unittest.mock import patch

from e_invoicing import transaction_log as tl


def make_chain(count, version=tl.CHECKSUM_VERSION):
	logs = []
	for index in range(1, count + 1):
		log = SimpleNamespace(
			row_index=str(index), timestamp=f"2026-12-23 10:00:0{index}", data=f"data {index}"
		)
		log.checksum_version = version
		log.transaction_hash = tl.sha256(log.row_index, log.timestamp, log.data)
		log.previous_hash = logs[-1].chaining_hash if logs else log.transaction_hash
		log.chaining_hash = tl.sha256(log.transaction_hash, log.previous_hash)
		logs.append(log)
	return logs


class TestCheckLogs(unittest.TestCase):
	def statuses(self, logs, last_index=None):
		return [status for _log, status in tl.check_logs(logs, last_index)]

	def test_correct_chain_in_any_order(self):
		self.assertEqual(self.statuses(reversed(make_chain(3)), 3), ["True"] * 3)

	def test_changed_data_is_detected(self):
		logs = make_chain(3)
		logs[1].data = "changed"
		self.assertEqual(self.statuses(logs), ["True", "False: data", "True"])

	def test_changed_data_with_new_hash_breaks_the_chain(self):
		logs = make_chain(3)
		logs[1].data = "changed"
		logs[1].transaction_hash = tl.sha256(logs[1].row_index, logs[1].timestamp, logs[1].data)
		self.assertEqual(self.statuses(logs)[1], "False: hash")

	def test_missing_entry_is_detected(self):
		logs = make_chain(4)
		del logs[1]
		self.assertTrue(self.statuses(logs)[1].startswith("False: previous entry"))

	def test_missing_first_and_last_entries_are_detected(self):
		logs = make_chain(4)
		self.assertTrue(self.statuses(logs[1:], 4)[0].startswith("False: previous entry"))
		self.assertTrue(self.statuses(logs[:3], 4)[-1].startswith("False: entries after"))

	def test_old_entry_is_not_called_false(self):
		logs = make_chain(1, version="v1.0.1")
		logs[0].data = "cleaned after it was hashed"
		self.assertTrue(self.statuses(logs)[0].startswith("Chain correct, data not verifiable"))


class TestHashStoredData(unittest.TestCase):
	def test_data_is_cleaned_before_it_is_hashed(self):
		class TransactionLog:
			def before_insert(self):
				self.hashed = self.data
				self.checksum_version = "v1.0.1"

		tl.hash_stored_data(TransactionLog)
		log = TransactionLog()
		log.data = "<b onclick='x'>text</b>"
		with patch.object(tl, "clean_until_stable", return_value="<b>text</b>"):
			log.before_insert()
		self.assertEqual((log.hashed, log.data), ("<b>text</b>", "<b>text</b>"))
		self.assertEqual(log.checksum_version, tl.CHECKSUM_VERSION)


class TestCancellation(unittest.TestCase):
	def test_cancellation_is_logged(self):
		doc = SimpleNamespace(doctype="Sales Invoice", name="F-1", docstatus=2)
		with (
			patch("erpnext_france.utils.transaction_log.create_transaction_log") as create,
			patch("e_invoicing.erpnext_france_fixes.apply_fixes") as apply_fixes,
		):
			tl.log_cancellation(doc, "on_cancel")
			apply_fixes.assert_called_once()
			create.assert_called_once_with(doc, "on_cancel")
