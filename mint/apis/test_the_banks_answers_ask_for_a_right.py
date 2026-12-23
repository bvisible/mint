# //// Neoffice — added file (no upstream equivalent).
# ////
# //// WHAT THE BANK ANSWERS IS FOR WHOEVER MAY DO WHAT THE SCREEN DOES WITH THE ANSWER.
# ////
# //// The preview of an entry, the VAT of a deduction, the lines read on a scanned statement and the making of a scan or of a
# //// processor each ask for the right of the act they serve. Every refusal below was red before the right was asked, and every
# //// refusal has its counterpart: the accountant, whose work it is, still gets the answer. Administrator only lays the scenery.

import io
import json
import unittest
from unittest.mock import MagicMock, patch

import frappe
from frappe.permissions import add_user_permission
from frappe.tests.roles import as_role, make_persona
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt, nowdate
from pypdf import PdfWriter

from mint.apis import bank_reconciliation as br
from mint.apis import google_ai, nora_ocr

SCAN = "Document Scan"
IMPORT = "Mint Bank Statement Import"
PREFIX = "_TestBankAnswers_"
SCOPED = "mint-other-company-accountant@yopmail.com"
READ_ON_THE_SCAN = [{"date": "2026-01-15", "amount": "120.50", "type": "Deposit", "description": "An invented line"}]


def _purge():
	"""What the scan's own code commits, by its name: a scan, its import, its file."""
	scans = frappe.get_all(SCAN, filters={"generated_document_name": ["like", f"%{PREFIX}%"]}, pluck="name")
	if scans:
		for name in frappe.get_all(IMPORT, filters={"document_scan_name": ["in", scans]}, pluck="name"):
			frappe.delete_doc(IMPORT, name, force=True, ignore_permissions=True)
		frappe.db.delete(SCAN, {"name": ["in", scans]})
	for name in frappe.get_all("File", filters={"file_name": ["like", f"{PREFIX}%"]}, pluck="name"):
		frappe.delete_doc("File", name, force=True, ignore_permissions=True)


class TestTheBanksAnswersAskForARight(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.line = None
		for row in frappe.get_all(
			"Bank Transaction",
			filters={"docstatus": 1, "unallocated_amount": [">", 0], "withdrawal": [">", 0]},
			fields=["name", "bank_account", "withdrawal", "company"],
			limit=50,
		):
			gl = frappe.db.get_value("Bank Account", row.bank_account, "account")
			company = gl and frappe.db.get_value("Account", gl, "company")
			expense = company and frappe.db.get_value(
				"Account", {"company": company, "root_type": "Expense", "is_group": 0, "disabled": 0, "account_type": ["!=", "Tax"]}
			)
			if expense:
				cls.line, cls.gl, cls.company, cls.expense = row, gl, company, expense
				break
		if not cls.line:
			raise unittest.SkipTest("no open withdrawal of a company with an expense account on this site")

	def _preview(self):
		amount = flt(self.line.withdrawal)
		return br.preview_bank_entry_with_vat(
			self.line.name,
			cheque_date=nowdate(),
			posting_date=nowdate(),
			cheque_no="ZZ-PREVIEW",
			entries=[
				{"account": self.gl, "bank_account": self.line.bank_account, "debit": 0, "credit": amount},
				{"account": self.expense, "debit": amount, "credit": 0},
			],
		)

	# -- the preview of an entry ----------------------------------------------------------------------------------

	def test_the_preview_of_an_entry_is_not_told_to_a_customer_of_the_portal(self):
		with as_role("portal_customer"):
			self.assertRaises(frappe.PermissionError, self._preview)

	def test_the_preview_of_an_entry_is_not_told_to_the_accountant_of_another_company(self):
		other = frappe.get_all("Company", filters={"name": ["!=", self.company]}, pluck="name", limit=1)
		if not other:
			self.skipTest("the site has a single company")
		make_persona("accountant", SCOPED)
		add_user_permission("Company", other[0], SCOPED)
		frappe.clear_cache(user=SCOPED)
		with as_role("accountant", email=SCOPED):
			self.assertRaises(frappe.PermissionError, self._preview)

	def test_the_accountant_still_sees_the_preview(self):
		with as_role("accountant"):
			said = self._preview()
		self.assertEqual(said["company"], self.company)
		self.assertTrue(said["is_balanced"], said)
		self.assertIn(self.expense, [row["account"] for row in said["accounts"]])

	# -- the VAT of a deduction -----------------------------------------------------------------------------------

	def test_the_vat_of_a_charge_is_not_told_to_a_customer_of_the_portal(self):
		charge = {"account": self.expense, "amount": 10.81, "description": "", "cost_center": None}
		with as_role("portal_customer"):
			self.assertRaises(frappe.PermissionError, br.calculate_deductions_with_vat, [charge], company=self.company)

	def test_the_accountant_still_gets_the_vat_of_a_charge(self):
		charge = {"account": self.expense, "amount": 10.81, "description": "", "cost_center": None}
		with as_role("accountant"):
			said = br.calculate_deductions_with_vat([charge], company=self.company)
		self.assertEqual(flt(said["total_deductions"], 2), 10.81)

	# -- the processor made with the Google key of the site -------------------------------------------------------

	def _make_a_processor(self):
		"""The call, up to a stand-in of Google: nothing leaves the test."""
		settings = MagicMock(google_project_id="scene", google_processor_location="eu")
		settings.get_password.return_value = "{}"
		single = frappe.get_single
		with (
			patch.object(frappe, "get_single", lambda name: settings if name == "Mint Settings" else single(name)),
			patch.object(google_ai, "service_account"),
			patch.object(google_ai.documentai, "DocumentProcessorServiceClient") as client,
		):
			client.return_value.common_location_path.return_value = "projects/scene/locations/eu"
			google_ai.create_document_processor()
			return client.return_value.create_processor

	def test_a_customer_of_the_portal_makes_no_processor(self):
		with as_role("portal_customer"):
			self.assertRaises(frappe.PermissionError, self._make_a_processor)

	def test_the_accountant_who_may_change_the_settings_still_makes_one(self):
		with as_role("accountant"):
			made = self._make_a_processor()
		made.assert_called_once()

	def test_the_trial_reading_of_a_statement_is_gone(self):
		# it had no screen and no caller: any file of the site could be handed to it
		self.assertFalse(hasattr(nora_ocr, "test_bank_statement_extraction"))


class TestTheScanOfAStatementAsksForARight(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		if not frappe.db.exists("DocType", SCAN):
			raise unittest.SkipTest("the scans (neoffice_theme) are not on this site")
		cls.bank_account = frappe.db.get_value("Bank Account", {"is_company_account": 1, "account": ["is", "set"]})
		if not cls.bank_account:
			raise unittest.SkipTest("no bank account of a company on this site")

	def setUp(self):
		frappe.set_user("Administrator")
		_purge()
		queued = patch("frappe.enqueue")  # no reading ever starts
		queued.start()
		self.addCleanup(self._purge_after)
		self.addCleanup(queued.stop)

	def _purge_after(self):
		frappe.set_user("Administrator")
		_purge()
		frappe.db.commit()  # nosemgrep: frappe-manual-commit -- the making of a scan commits, so does its removal

	def _read_scan(self):
		"""The scan of a statement, already read."""
		scan = frappe.get_doc(
			{
				"doctype": SCAN,
				"generated_document_name": f"{PREFIX}read",
				"source_file": f"/private/files/{PREFIX}read.pdf",
				"document_type": "Bank Statement",
			}
		).insert(ignore_permissions=True)
		frappe.db.set_value(
			SCAN, scan.name, {"ocr_status": "Completed", "ocr_results": json.dumps(READ_ON_THE_SCAN)}, update_modified=False
		)
		return scan.name

	def _statement(self):
		"""A statement of one blank page, put on the site by whoever is acting."""
		page = io.BytesIO()
		writer = PdfWriter()
		writer.add_blank_page(width=200, height=200)
		writer.write(page)
		return (
			frappe.get_doc({"doctype": "File", "file_name": f"{PREFIX}made.pdf", "is_private": 1, "content": page.getvalue()})
			.insert()
			.file_url
		)

	# -- the lines read on a statement ------------------------------------------------------------------------------

	def test_the_lines_of_a_scanned_statement_are_not_told_to_a_customer_of_the_portal(self):
		scan = self._read_scan()
		with as_role("portal_customer"):
			self.assertRaises(frappe.PermissionError, nora_ocr.check_document_scan_status, scan)

	def test_the_accountant_still_reads_the_lines_of_a_scanned_statement(self):
		scan = self._read_scan()
		with as_role("accountant"):
			said = nora_ocr.check_document_scan_status(scan)
		self.assertEqual((said["status"], said["count"]), ("Completed", 1), said)
		self.assertEqual(flt(said["transactions"][0]["amount"], 2), 120.5)

	def test_the_import_of_the_accountant_is_still_filled_once_the_scan_is_read(self):
		# the path of the screen: the form of the import asks, and the lines land in its table
		statement = frappe.get_doc(
			{
				"doctype": IMPORT,
				"bank_account": self.bank_account,
				"file": f"/private/files/{PREFIX}read.pdf",
				"file_type": "PDF",
				"document_scan_name": self._read_scan(),
			}
		).insert(ignore_permissions=True)
		with as_role("accountant"), patch.object(nora_ocr, "_ocr_statement_header", return_value={}):
			said = nora_ocr.check_ocr_processing_status(statement.name)
		self.assertEqual((said["status"], said.get("count")), ("Completed", 1), said)
		self.assertEqual(len(frappe.get_doc(IMPORT, statement.name).transactions), 1)

	# -- the making of a scan -----------------------------------------------------------------------------------------

	def test_a_customer_of_the_portal_makes_no_scan_of_a_statement(self):
		url = self._statement()
		with as_role("portal_customer"):
			self.assertRaises(frappe.PermissionError, nora_ocr.create_document_scan_for_bank_statement, url)

	def test_the_accountant_still_makes_the_scan_of_a_statement(self):
		with as_role("accountant"):
			said = nora_ocr.create_document_scan_for_bank_statement(self._statement())
		self.assertTrue(said["success"], said)
		self.assertTrue(frappe.db.exists(SCAN, said["document_scan_name"]))

	def test_the_making_of_a_scan_answers_to_post_only(self):
		methods = frappe.allowed_http_methods_for_whitelisted_func[nora_ocr.create_document_scan_for_bank_statement]
		self.assertEqual(tuple(methods), ("POST",))


@unittest.skipUnless(hasattr(br, "get_party_details"), "on Frappe 16 the screen asks ERPNext's own method, which asks for the right")
class TestAPartyIsToldToWhoeverMayPayIt(FrappeTestCase):
	"""A company with no default account for the party: no account is found, so nothing further down refuses the caller.

	The search of the account is replaced, not the right: emptying the default account of a company would outlive the test.
	"""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.company = frappe.get_all("Company", filters={"is_group": 0}, pluck="name", limit=1)[0]
		employee = frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": f"{PREFIX} Somebody",
				"company": cls.company,
				"status": "Active",
				"gender": frappe.get_all("Gender", pluck="name", limit=1)[0],
				"date_of_birth": "1990-01-01",
				"date_of_joining": "2020-01-01",
			}
		)
		employee.flags.ignore_mandatory = True
		cls.employee = employee.insert().name

	def test_an_employee_is_not_told_to_a_customer_of_the_portal(self):
		with as_role("portal_customer"), patch.object(br, "get_party_account", return_value=None):
			self.assertRaises(frappe.PermissionError, br.get_party_details, self.company, "Employee", self.employee)

	def test_the_accountant_still_pays_an_employee(self):
		with as_role("accountant"):
			said = br.get_party_details(self.company, "Employee", self.employee)
		self.assertIn(PREFIX, said["party_name"])
