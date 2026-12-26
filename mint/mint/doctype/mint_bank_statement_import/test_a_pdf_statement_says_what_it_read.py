# //// Neoffice — added file (no upstream equivalent).
# ////
# //// WHAT THE IMPORT OF A PDF STATEMENT SAYS OF WHAT IT READ, AND THE SAME PDF DROPPED TWICE (neoffice-maintenance#3467).
# ////
# //// A PDF is read by a model, so its lines are held against the statement by a person. Until 25.12 the rows read without a
# //// date were dropped without a word, and counted as found; the totals read were said nowhere; and the same file validated
# //// twice doubled every line of the bank, a PDF giving no reference to recognise them by.

import hashlib
import tempfile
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


class TestOneRequestFinishesAReading(FrappeTestCase):
	"""The form asks every two seconds, and what the last request does (the header, read by Nora) takes longer than that."""

	def setUp(self):
		self.statement = frappe.new_doc(IMPORT)
		self.statement.update({"name": "an-invented-import", "file_type": "PDF", "currency": "CHF"})
		self.statement.update({"document_scan_name": "an-invented-scan", "ocr_status": "Processing"})
		self.saved, self.headers = [], []
		scan = frappe._dict(source_file=FILE)
		for target in (
			patch.object(nora_ocr.frappe, "get_doc", lambda doctype, *a, **k: self.statement if doctype == IMPORT else scan),
			patch.object(nora_ocr, "check_document_scan_status", lambda name: {"status": "Completed", "transactions": [dict(r) for r in READ]}),
			patch.object(nora_ocr, "_ocr_statement_header", self._header),
			patch.object(type(self.statement), "save", lambda doc, *a, **k: self.saved.append(doc.ocr_status)),
			patch.object(type(self.statement), "check_permission", lambda doc, *a, **k: None),
		):
			target.start()
			self.addCleanup(target.stop)

	def _header(self, url):
		"""While the first request reads the header, the form asks again."""
		self.headers.append(url)
		if len(self.headers) == 1:
			self.meanwhile = nora_ocr.check_ocr_processing_status("an-invented-import")
		return {}

	def test_a_request_sent_meanwhile_waits_and_does_nothing(self):
		said = nora_ocr.check_ocr_processing_status("an-invented-import")
		self.assertEqual(self.meanwhile["status"], "Processing")
		self.assertEqual((said["status"], said["count"]), ("Completed", 2))
		self.assertEqual((len(self.headers), self.saved), (1, ["Completed"]))

	def test_a_finished_reading_never_fills_the_table_again(self):
		nora_ocr.check_ocr_processing_status("an-invented-import")
		self.statement.transactions[0].amount = 41  # corrected by the accountant
		again = nora_ocr.check_ocr_processing_status("an-invented-import")
		self.assertEqual((again["status"], again["count"]), ("Completed", 2))
		self.assertEqual((self.statement.transactions[0].amount, len(self.saved)), (41, 1))

	def test_a_request_that_began_before_the_end_writes_nothing_either(self):
		"""It read « Processing » before the first one was done, and took its turn after."""
		with patch.object(nora_ocr.frappe.db, "get_value", lambda *a, **k: "Completed"):
			said = nora_ocr.check_ocr_processing_status("an-invented-import")
		self.assertEqual((said["status"], said["count"], self.saved), ("Completed", 2, []))


class TestTheLinesAreHeldAgainstThePrintedBalances(FrappeTestCase):
	"""100.05 in and 40.00 out: a statement that opens on 1'000.00 ends on 1'060.05."""

	def _read(self, header, rows=READ[:2]):
		statement = frappe.new_doc(IMPORT)
		statement.update({"file_type": "PDF", "currency": "CHF"})
		statement._populate_transactions([dict(row) for row in rows])
		nora_ocr._apply_statement_metadata(statement, None, header)
		return statement

	def _balances(self, opening, closing):
		return {"opening_balance": nora_ocr._printed_balance(opening), "closing_balance": nora_ocr._printed_balance(closing)}

	def test_lines_that_lead_from_one_balance_to_the_other_are_said_to_match(self):
		statement = self._read(self._balances("1'000.00", "1'060.05"))
		self.assertEqual((statement.opening_balance, statement.closing_balance), (1000.0, 1060.05))
		self.assertIn("They match the balances", statement.import_summary)
		self.assertNotIn("not checked", statement.import_summary)

	def test_a_direction_turned_round_is_said_with_its_difference_until_the_line_is_corrected(self):
		statement = self._read(self._balances("1000.00", "1060.05"), [READ[0], dict(READ[1], type="Deposit")])
		self.assertIn("They do not match the balances", statement.import_summary)
		self.assertIn("80.00", statement.import_summary)  # twice the 40.00 read the wrong way
		statement.transactions[0].type = "Withdrawal"
		statement.before_validate()
		self.assertIn("They match the balances", statement.import_summary)

	def test_an_account_overdrawn_at_the_end_is_followed_below_zero(self):
		statement = self._read(self._balances("0.00", "-939.95"), [READ[0], dict(READ[1], amount="1040.00")])
		self.assertIn("They match the balances", statement.import_summary)

	def test_the_rows_without_a_date_stay_named_under_the_verdict(self):
		statement = self._read(self._balances("1000.00", "1060.05"), READ)
		said = statement.import_summary.splitlines()
		self.assertEqual(len(said), 3)
		self.assertIn("They match the balances", said[0])
		self.assertIn("Standing order", said[2])

	def test_a_statement_that_prints_no_balance_or_only_one_is_said_not_checked(self):
		for header in (self._balances("", ""), self._balances("1000.00", ""), self._balances("n/a", "1060.05"), {}):
			statement = self._read(header)
			self.assertIn("not checked", statement.import_summary)
			self.assertFalse(statement.opening_balance or statement.closing_balance)

	def test_a_file_of_several_statements_is_not_held_against_the_balances_of_its_first_and_last_pages(self):
		"""Three statements put end to end: the first page names the period of the first, the last page prints another account's."""
		balances = self._balances("1000.00", "160.92")
		for start, end in (("2026-10-01", "2026-10-31"), ("", "2026-10-31"), ("2026-12-01", "")):
			said = self._read({**balances, "period_start": start, "period_end": end}).import_summary
			self.assertIn("not checked", said, (start, end))
		# lines of the period, one of them on the day after its end: a value date
		for start, end in (("2026-11-01", "2026-11-11"), ("", ""), ("November", "2026")):
			said = self._read({**balances, "period_start": start, "period_end": end}).import_summary
			self.assertIn("They do not match", said, (start, end))

	def test_a_balance_keeps_its_sign_and_a_zero_is_a_balance(self):
		for text, amount in (("-1'234.55", -1234.55), ("\u22121234.55", -1234.55), ("246.487,19", 246487.19), ("0.00", 0.0), ("", None), ("-", None)):
			self.assertEqual(nora_ocr._printed_balance(text), amount, text)

	def test_nora_reads_the_first_page_and_the_last_one_in_one_question(self):
		import fitz

		def pages_sent(count):
			source = fitz.open()
			for number in range(count):
				source.new_page().insert_text((72, 72), f"page {number + 1}")
			sent = []

			def file_of(values):
				read = fitz.open(stream=values["content"], filetype="pdf")
				sent.extend(page.get_text().strip() for page in read)
				kept = frappe._dict(name="an-invented-file", file_url="/private/files/invented.pdf")
				kept.insert = lambda **k: kept
				return kept

			with tempfile.NamedTemporaryFile(suffix=".pdf") as kept_as:
				source.save(kept_as.name)
				with (
					patch.object(nora_ocr.frappe, "get_site_path", lambda *parts: kept_as.name),
					patch.object(nora_ocr.frappe, "get_doc", file_of),
					patch.object(nora_ocr.frappe, "delete_doc", lambda *a, **k: None),
					patch.object(nora_ocr.frappe, "call", lambda *a, **k: {"data": {"closing_balance": "12.50", "opening_balance": ""}}),
				):
					header = nora_ocr._ocr_statement_header("/private/files/invented.pdf")
			self.assertEqual((header["opening_balance"], header["closing_balance"]), (None, 12.5))
			return sent

		self.assertEqual(pages_sent(3), ["page 1", "page 3"])
		self.assertEqual(pages_sent(1), ["page 1"])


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
