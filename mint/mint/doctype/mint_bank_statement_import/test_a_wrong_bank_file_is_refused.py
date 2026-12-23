# //// Neoffice — added file (no upstream equivalent).
# ////
# //// WHAT THE IMPORT DOES WITH A BANK FILE THAT IS NOT THE RIGHT ONE, OR NOT WHOLE.
# ////
# //// An accountant drops a camt.053 file on a bank account. Until 23.12 the statement of another account was only signalled
# //// and its lines went to the account chosen, a file cut on its way was imported up to the cut without a word, one line of
# //// 0.00 kept the whole statement a draft, and a « < » in a text spoilt every « & » of it. Each case was seen red on the
# //// screen first; the counterparts (a right file, an account whose IBAN is not known) stay accepted.

import json
import unittest
from unittest.mock import patch

import frappe
from frappe.tests.roles import as_role
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt, nowdate

from mint.apis import bank_account as bank_account_api
from mint.apis.test_payment_gap import COMPANY, LEDGER
from mint.mint.doctype.mint_bank_statement_import import mint_bank_statement_import as importer

IMPORT = "Mint Bank Statement Import"
OWN_IBAN = "CH5800791123000889012"  # the sample IBANs of the Swiss standard, on no account of a site
OTHER_IBAN = "CH5604835012345678009"
QR_IBAN = "CH4431999123000889012"
FILE = "/private/files/_test_wrong_bank_file.xml"


def entry(number, amount, text="A payment", party="An invented supplier"):
	return (
		f'<Ntry><Amt Ccy="CHF">{amount}</Amt><CdtDbtInd>DBIT</CdtDbtInd><Sts><Cd>BOOK</Cd></Sts>'
		f"<BookgDt><Dt>{nowdate()}</Dt></BookgDt><ValDt><Dt>{nowdate()}</Dt></ValDt><AcctSvcrRef>WRONGFILE-{number}</AcctSvcrRef>"
		f'<NtryDtls><TxDtls><Refs><AcctSvcrRef>WRONGFILE-{number}</AcctSvcrRef></Refs><Amt Ccy="CHF">{amount}</Amt>'
		f"<CdtDbtInd>DBIT</CdtDbtInd><RltdPties><Cdtr><Pty><Nm>{party}</Nm></Pty></Cdtr>"
		f"<CdtrAcct><Id><IBAN>{OTHER_IBAN}</IBAN></Id></CdtrAcct></RltdPties></TxDtls></NtryDtls>"
		f"<AddtlNtryInf>{text}</AddtlNtryInf></Ntry>"
	)


def statement(*entries, iban=OWN_IBAN, account=None):
	account = account or f"<IBAN>{iban}</IBAN>"
	return (
		'<?xml version="1.0" encoding="UTF-8"?>'
		'<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.08"><BkToCstmrStmt>'
		f"<GrpHdr><MsgId>WRONGFILE</MsgId></GrpHdr><Stmt><Id>WRONGFILE</Id><Acct><Id>{account}</Id><Ccy>CHF</Ccy></Acct>"
		f'<Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp><Amt Ccy="CHF">1440.00</Amt><CdtDbtInd>CRDT</CdtDbtInd>'
		f"<Dt><Dt>{nowdate()}</Dt></Dt></Bal>{''.join(entries)}</Stmt></BkToCstmrStmt></Document>"
	)


class TestAWrongBankFileIsRefused(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.bank_account = frappe.db.get_value("Bank Account", {"company": COMPANY, "account": LEDGER})
		if not cls.bank_account:
			raise unittest.SkipTest("needs the bank account of the company on its ledger account")

	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.savepoint("wrong_bank_file")
		self._know(ledger=OWN_IBAN)
		# a refusal is committed for the person to read it on the import; here it goes with the savepoint
		kept = patch.object(frappe.db, "commit", lambda *a, **k: None)
		kept.start()
		self.addCleanup(kept.stop)

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="wrong_bank_file")
		frappe.clear_document_cache("Account", LEDGER)
		frappe.clear_document_cache("Bank Account", self.bank_account)

	def _know(self, ledger=None, bank=None):
		"""The IBAN the site knows: on the ledger account, on the bank account."""
		frappe.db.set_value("Account", LEDGER, "iban", ledger, update_modified=False)
		frappe.db.set_value("Bank Account", self.bank_account, "iban", bank, update_modified=False)

	def _another_bank_account(self, iban):
		ledger = frappe.copy_doc(frappe.get_doc("Account", LEDGER))
		ledger.update({"account_name": "Second bank of the test", "account_number": "", "iban": iban})
		ledger.insert()
		return (
			frappe.get_doc(
				{
					"doctype": "Bank Account",
					"account_name": "Second bank of the test",
					"bank": frappe.db.get_value("Bank Account", self.bank_account, "bank"),
					"is_company_account": 1,
					"company": COMPANY,
					"account": ledger.name,
				}
			)
			.insert()
			.name
		)

	def _draft(self):
		return frappe.get_doc(
			{"doctype": IMPORT, "bank_account": self.bank_account, "file_type": "XML", "file": FILE}
		).insert()

	def _read(self, xml, doc=None):
		"""The accountant drops the file: the import, once read."""
		with as_role("accountant"), patch.object(importer, "_read_file_content", lambda url: xml.encode()):
			doc = doc or self._draft()
			importer.parse_xml_content(doc.name)
			return doc.reload()

	def _refused(self, xml):
		"""The import refused: its error, and not one line kept."""
		with as_role("accountant"), patch.object(importer, "_read_file_content", lambda url: xml.encode()):
			doc = self._draft()
			with self.assertRaises(frappe.ValidationError) as raised:
				importer.parse_xml_content(doc.name)
			doc.reload()
		self.assertEqual((doc.status, doc.docstatus, len(doc.transactions)), ("Error", 0, 0))
		self.assertEqual(doc.error, str(raised.exception))
		return doc

	# -- the statement of another bank account --------------------------------------------------------------------------

	def test_the_statement_of_another_bank_account_of_the_company_is_refused_and_named(self):
		other = self._another_bank_account(OTHER_IBAN)
		doc = self._refused(statement(entry(1, "10.00"), iban=OTHER_IBAN))
		self.assertIn(other, doc.error)
		self.assertIn(OTHER_IBAN, doc.error)

	def test_it_is_refused_too_when_the_account_chosen_has_no_iban(self):
		self._know()
		self._another_bank_account(OTHER_IBAN)
		self._refused(statement(entry(1, "10.00"), iban=OTHER_IBAN))

	def test_the_statement_of_an_account_nobody_knows_is_refused(self):
		doc = self._refused(statement(entry(1, "10.00"), iban=OTHER_IBAN))
		self.assertIn(OTHER_IBAN, doc.error)
		self.assertIn(OWN_IBAN, doc.error)

	def test_the_iban_may_be_typed_with_spaces_and_on_the_bank_account_alone(self):
		self._know(ledger="ch58 0079 1123 0008 8901 2")
		self.assertEqual(len(self._read(statement(entry(1, "10.00"))).transactions), 1)
		self._know(bank="CH58 0079 1123 0008 8901 2")
		self.assertEqual(len(self._read(statement(entry(1, "10.00"))).transactions), 1)

	def test_an_account_whose_iban_is_not_known_takes_the_file(self):
		for ledger in (None, QR_IBAN):
			self._know(ledger=ledger)
			self.assertEqual(len(self._read(statement(entry(1, "10.00"))).transactions), 1)

	def test_the_iban_of_who_is_paid_is_not_the_one_of_the_account(self):
		numbered = statement(entry(1, "10.00"), account="<Othr><Id>0123456789</Id></Othr>")
		self.assertEqual(len(self._read(numbered).transactions), 1)

	# -- a file cut on its way ------------------------------------------------------------------------------------------

	def test_a_file_cut_on_its_way_is_refused(self):
		whole = statement(entry(1, "10.00"), entry(2, "20.00"))
		for cut in (whole[: whole.rindex("<AddtlNtryInf>")], whole[: whole.rindex("<Ntry>")], whole[:-3]):
			self._refused(cut)

	def test_the_right_file_after_a_refusal_leaves_no_error_behind(self):
		whole = statement(entry(1, "10.00"))
		doc = self._refused(whole[:-3])
		doc = self._read(whole, doc)
		self.assertEqual((doc.status, doc.error or "", len(doc.transactions)), ("Not Started", "", 1))

	def test_a_file_refused_is_not_validated_until_it_is_read_again(self):
		whole = statement(entry(1, "10.00"))
		doc = self._refused(whole[:-3])
		with as_role("accountant"), self.assertRaises(frappe.ValidationError) as raised:
			doc.submit()
		self.assertIn(doc.error, str(raised.exception))
		doc.reload()
		self.assertEqual((doc.status, doc.docstatus), ("Error", 0))
		doc = self._read(whole, doc)
		with as_role("accountant"):
			doc.submit()
		self.assertEqual((doc.reload().status, doc.docstatus), ("Completed", 1))

	def test_a_wrong_file_put_after_a_right_one_does_not_import_the_lines_of_the_first(self):
		doc = self._read(statement(entry(1, "10.00")))
		with as_role("accountant"), patch.object(
			importer, "_read_file_content", lambda url: statement(entry(2, "20.00"))[:-3].encode()
		), self.assertRaises(frappe.ValidationError):
			importer.parse_xml_content(doc.name)
		with as_role("accountant"), self.assertRaises(frappe.ValidationError):
			doc.reload().submit()
		self.assertFalse(frappe.db.exists("Bank Transaction", {"reference_number": ["like", "WRONGFILE-%"]}))

	def test_a_file_with_a_prefix_on_its_elements_or_a_character_after_its_end_is_whole(self):
		self.assertFalse(importer._is_cut("<?xml version='1.0'?><!-- a --><ns2:Document><ns2:A/></ns2:Document>\n\x1a"))
		self.assertFalse(importer._is_cut(""))  # no file at all is said otherwise
		self.assertTrue(importer._is_cut("<ns2:Document><ns2:A/>"))

	# -- a line of 0.00 ---------------------------------------------------------------------------------------------------

	def test_a_line_of_zero_is_left_aside_and_the_others_reach_the_bank(self):
		frappe.clear_messages()
		doc = self._read(statement(entry(1, "0.00", "Closing of the account"), entry(2, "44.40")))
		self.assertEqual([flt(line.amount) for line in doc.transactions], [44.4])
		self.assertIn("0.00", " ".join(frappe.as_json(m) for m in frappe.get_message_log()))
		with as_role("accountant"):
			doc.submit()
		made = frappe.get_all("Bank Transaction", {"reference_number": ["like", "WRONGFILE-%"]}, ["withdrawal", "docstatus"])
		self.assertEqual([(flt(row.withdrawal), row.docstatus) for row in made], [(44.4, 1)])

	def test_a_statement_with_nothing_but_zero_ends_by_itself(self):
		doc = self._read(statement(entry(1, "0.00")))
		self.assertEqual((doc.docstatus, doc.status, len(doc.transactions)), (1, "Completed", 0))

	# -- the texts of the bank --------------------------------------------------------------------------------------------

	def test_an_ampersand_stays_an_ampersand_on_the_import_and_on_the_bank_transaction(self):
		text = "Dupont &amp; Fils &lt;ref 12&gt; &lt;b&gt;urgent&lt;/b&gt;"
		doc = self._read(statement(entry(1, "66.60", text, party="M&amp;M &lt;Services&gt;")))
		with as_role("accountant"):
			doc.submit()
		doc.reload()
		shown = frappe.db.get_value("Bank Transaction", {"reference_number": "WRONGFILE-1"}, "description")
		for said in (doc.transactions[0].description, shown):
			self.assertIn("Dupont & Fils ‹ref 12› ‹b›urgent‹/b›", said)
		self.assertEqual(doc.transactions[0].party_name, "M&M ‹Services›")

	# -- the same file twice, already right -------------------------------------------------------------------------------

	def test_the_same_file_twice_makes_its_lines_once(self):
		whole = statement(entry(1, "10.00"), entry(2, "10.00"))
		first = self._read(whole)
		with as_role("accountant"):
			first.submit()
		second = self._read(whole)
		self.assertEqual((second.docstatus, [line.status for line in second.transactions]), (1, ["Existing", "Existing"]))
		self.assertEqual(frappe.db.count("Bank Transaction", {"reference_number": ["like", "WRONGFILE-%"]}), 2)


class TestWhoImportsAndWhoSeesTheAccounts(FrappeTestCase):
	def test_the_accountants_of_a_new_site_may_validate_an_import(self):
		"""The doctype's own rights, those of a new site: an instance may hold customised ones, so its table proves nothing."""
		with open(frappe.get_app_path("mint", "mint", "doctype", "mint_bank_statement_import", "mint_bank_statement_import.json")) as f:
			rights = {row["role"]: row.get("submit") for row in json.load(f)["permissions"]}
		self.assertEqual((rights["Accounts User"], rights["Accounts Manager"]), (1, 1))

	def test_a_seller_and_a_buyer_do_not_read_the_accounts_of_the_bank_screen(self):
		for role in ("sales_user", "purchase_user", "portal_customer"):
			with as_role(role):
				self.assertRaises(frappe.PermissionError, bank_account_api.get_list, company=COMPANY)

	def test_the_accountant_still_reads_them(self):
		with as_role("accountant"):
			self.assertTrue(bank_account_api.get_list(company=COMPANY))
