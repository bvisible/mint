# //// Neoffice — added file (no upstream equivalent).
# ////
# //// WHAT THE IMPORT OF A PDF STATEMENT SAYS OF WHAT IT READ, AND THE SAME PDF DROPPED TWICE (neoffice-maintenance#3467).
# ////
# //// A PDF is read by a model, so its lines are held against the statement by a person. Until 25.12 the rows read without a
# //// date were dropped without a word, and counted as found; the totals read were said nowhere; and the same file validated
# //// twice doubled every line of the bank, a PDF giving no reference to recognise them by.

import hashlib
import unittest
from unittest.mock import patch

import frappe
from frappe.tests.roles import as_role
from frappe.tests.utils import FrappeTestCase

from mint.apis import nora_ocr
from mint.apis.test_payment_gap import COMPANY, LEDGER
from mint.mint.doctype.mint_bank_statement_import import mint_bank_statement_import as importer

IMPORT = "Mint Bank Statement Import"
FILE = "/private/files/_test_pdf_statement.pdf"
READ = [
	{"date": "2026-11-12", "amount": "100.05", "type": "Deposit", "description": "An invented customer"},
	{"date": "2026-11-10", "amount": "40.0", "type": "Withdrawal", "description": "An invented supplier"},
	{"date": "", "amount": "77.7", "type": "Withdrawal", "description": "Standing order <b>rent</b>"},
	{"date": "", "amount": "0.0", "type": "Deposit", "description": "Page 2"},
]


class TestAPdfStatementSaysWhatItRead(FrappeTestCase):
	def _read(self, rows=READ):
		statement = frappe.new_doc(IMPORT)
		statement.update({"file_type": "PDF", "currency": "CHF"})
		statement._populate_transactions([dict(row) for row in rows])
		return statement

	def test_the_totals_read_are_said_with_what_was_not_checked(self):
		statement = self._read(READ[:2])
		self.assertEqual([line.description for line in statement.transactions], ["An invented supplier", "An invented customer"])
		self.assertIn("100.05", statement.import_summary)
		self.assertIn("40.00", statement.import_summary)
		self.assertEqual(len(statement.import_summary.splitlines()), 1)  # every row had its date: nothing to add by hand

	def test_a_row_without_a_date_is_named_and_never_dropped_without_a_word(self):
		statement = self._read()
		self.assertEqual(len(statement.transactions), 2)
		said = statement.import_summary.splitlines()
		self.assertEqual(len(said), 3)  # the totals, how many rows, the one row that has an amount
		self.assertIn("77.70", said[2])
		self.assertIn("Standing order", said[2])
		self.assertNotIn("<", statement.import_summary)  # the statement's text stays text
		self.assertNotIn("Page 2", statement.import_summary)  # no date and no amount: nothing to import

	def test_a_long_list_of_rows_without_a_date_is_counted_whole(self):
		statement = self._read([dict(READ[2], description=f"Row {n}") for n in range(23)])
		said = statement.import_summary.splitlines()
		self.assertEqual(len(said), 2 + importer.UNDATED_LINES_NAMED + 1)
		self.assertIn("23", said[1])
		self.assertIn("3", said[-1])

	def test_the_reading_counts_the_lines_that_are_in_the_table(self):
		statement = frappe.new_doc(IMPORT)
		statement.update({"file_type": "PDF", "currency": "CHF", "document_scan_name": "an-invented-scan"})
		with (
			patch.object(nora_ocr.frappe, "get_doc", lambda *a, **k: statement),
			patch.object(nora_ocr, "check_document_scan_status", lambda name: {"status": "Completed", "transactions": [dict(r) for r in READ]}),
			patch.object(nora_ocr, "_ocr_statement_header", lambda url: {}),
			patch.object(type(statement), "save", lambda doc, *a, **k: doc),
			patch.object(type(statement), "check_permission", lambda doc, *a, **k: None),
		):
			said = nora_ocr.check_ocr_processing_status("an-invented-import")
		self.assertEqual(said["count"], 2)


class TestTheSamePdfIsNotImportedTwice(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.bank_account = frappe.db.get_value("Bank Account", {"company": COMPANY, "account": LEDGER})
		if not cls.bank_account:
			raise unittest.SkipTest("needs the bank account of the company on its ledger account")

	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.savepoint("pdf_statement")
		# the rule engine goes through every bank transaction of the site, and nothing here may outlive the savepoint
		for target in (patch("mint.apis.rules.run_rule_evaluation"), patch.object(frappe.db, "commit", lambda *a, **k: None)):
			target.start()
			self.addCleanup(target.stop)

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="pdf_statement")

	def _validate(self, content=b"%PDF the same statement", file=FILE):
		"""An accountant validates the import of a PDF whose reading gave the two dated lines."""
		with (
			patch.object(importer, "_read_file_content", lambda url: content),
			patch.object(importer, "file_type_of", lambda url: "PDF"),
			as_role("accountant"),
		):
			statement = frappe.new_doc(IMPORT)
			statement.update({"bank_account": self.bank_account, "file": file, "file_type": "PDF", "currency": "CHF"})
			statement._populate_transactions([dict(row) for row in READ])
			statement.insert()
			statement.submit()
		return statement

	def _in_the_bank(self):
		return frappe.get_all(
			"Bank Transaction",
			filters={"bank_account": self.bank_account, "description": ("like", "An invented %"), "docstatus": 1},
			pluck="name",
		)

	def test_the_same_file_validated_twice_is_refused_before_its_first_line(self):
		first = self._validate()
		self.assertEqual(first.content_hash, hashlib.md5(b"%PDF the same statement").hexdigest())
		self.assertEqual(len(self._in_the_bank()), 2)
		# the same bytes under another name, as a file dropped again often is
		with self.assertRaises(frappe.ValidationError) as refused:
			self._validate(file="/private/files/_test_pdf_statement_again.pdf")
		self.assertIn(first.name, str(refused.exception))
		self.assertEqual(len(self._in_the_bank()), 2)

	def test_an_import_made_before_the_hash_was_kept_is_recognised_by_its_attachment(self):
		first = self._validate()
		frappe.db.set_value(IMPORT, first.name, "content_hash", None)
		with self.assertRaises(frappe.ValidationError):
			self._validate()

	def test_another_statement_goes_in(self):
		self._validate()
		self._validate(content=b"%PDF the next month", file="/private/files/_test_pdf_statement_next.pdf")
		self.assertEqual(len(self._in_the_bank()), 4)

	def test_a_file_whose_lines_were_all_taken_away_can_be_imported_again(self):
		self._validate()
		frappe.db.set_value("Bank Transaction", {"name": ("in", self._in_the_bank())}, "docstatus", 2)
		self._validate()
		self.assertEqual(len(self._in_the_bank()), 2)
