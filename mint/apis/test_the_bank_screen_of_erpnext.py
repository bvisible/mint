# //// Neoffice — added file (no upstream equivalent).
# ////
# //// WHAT THE BANK SCREEN OF ERPNEXT 16 READS FROM US.
# ////
# //// On Frappe 16 our screens live in the banking module of ERPNext and call these methods by name. Three answers were made
# //// for it: the list of the accounts, with what finds a bank's logo; the closing balance, typed there in ERPNext's own
# //// document; the entry that a bank line was booked as, whose rows the history of the screen shows. The accountant plays the act; Administrator only lays the scenery.

import unittest
import unittest.mock

import frappe
from frappe.tests.roles import as_role
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, flt, nowdate

from erpnext.accounts.doctype.bank_account import bank_account as erpnext_bank_account
from erpnext.accounts.doctype.bank_reconciliation_tool import bank_reconciliation_tool as tool

from mint.apis import bank_account as accounts
from mint.apis import bank_reconciliation as br
from mint.apis import vat_utils


class TestTheBankScreenOfErpnext(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		from erpnext.accounts.utils import FiscalYearError, get_fiscal_year

		cls.bank_account = None
		for row in frappe.get_all("Bank Account", filters={"account": ["is", "set"], "company": ["is", "set"]}, fields=["name", "account", "company"]):
			if frappe.db.get_value("Account", row.account, "disabled"):
				continue
			try:
				get_fiscal_year(nowdate(), company=row.company)
			except FiscalYearError:
				continue
			expense = frappe.db.get_value(
				"Account", {"company": row.company, "root_type": "Expense", "is_group": 0, "disabled": 0, "account_type": ["!=", "Tax"]}
			)
			if expense:
				cls.bank_account, cls.gl, cls.company, cls.expense = row.name, row.account, row.company, expense
				break
		if not cls.bank_account:
			raise unittest.SkipTest("no bank account of a company with an open fiscal year and an expense account")

	def _balance(self, date):
		with as_role("accountant"):
			said = accounts.get_closing_balance_as_per_statement(self.bank_account, date)
		return str(said["date"]), flt(said["balance"], 2), said["source"]

	def test_a_balance_typed_in_the_screen_of_erpnext_is_the_balance(self):
		# far enough ahead for no file and no figure of the site to be more recent
		day = add_days(nowdate(), 400)
		with as_role("accountant"):
			erpnext_bank_account.set_closing_balance_as_per_statement(self.bank_account, day, 10.0)
			erpnext_bank_account.set_closing_balance_as_per_statement(self.bank_account, add_days(day, 1), 20.0)
		self.assertEqual(self._balance(add_days(day, 5)), (add_days(day, 1), 20.0, "typed"))
		# asked for the day before, the older figure answers; typed again, the day keeps the last one
		self.assertEqual(self._balance(day), (day, 10.0, "typed"))
		with as_role("accountant"):
			erpnext_bank_account.set_closing_balance_as_per_statement(self.bank_account, day, 30.0)
		self.assertEqual(self._balance(day), (day, 30.0, "typed"))

	def test_an_account_with_no_figure_at_all_says_so(self):
		with unittest.mock.patch("mint.apis.statement_follow_up.latest_file_balance", return_value=None), as_role("accountant"):
			said = accounts.get_closing_balance_as_per_statement(self.bank_account, "1990-01-01")
		self.assertEqual((said["date"], said["source"], flt(said["balance"])), (None, None, 0.0))

	def test_the_list_of_the_accounts_names_what_finds_the_logo(self):
		"""ERPNext's list, with the BIC and the bank's number in the IBAN; the IBAN itself is not sent."""
		frappe.db.set_value("Bank Account", self.bank_account, "iban", "CH93 0076 2011 6238 5295 7")
		with as_role("accountant"):
			rows = {row.name: row for row in accounts.get_list(self.company)}
			theirs = {row.name for row in erpnext_bank_account.get_list(self.company)}
		self.assertEqual(set(rows), theirs)
		self.assertEqual(rows[self.bank_account].bank_iid, "00762")
		self.assertIn("bic", rows[self.bank_account])
		self.assertNotIn("iban", rows[self.bank_account])
		with as_role("portal_customer"):
			self.assertRaises(frappe.PermissionError, accounts.get_list, self.company)

	def test_a_line_said_reconciled_does_not_come_back_for_a_residue(self):
		line = frappe.get_doc(
			{
				"doctype": "Bank Transaction",
				"date": nowdate(),
				"bank_account": self.bank_account,
				"currency": frappe.get_cached_value("Company", self.company, "default_currency"),
				"deposit": 33.5,
				"description": "ZZ-MINT-RESIDUE",
			}
		).insert(ignore_permissions=True)
		line.submit()

		def listed(**kwargs):
			with as_role("accountant"):
				return line.name in {row.name for row in tool.get_bank_transactions(self.bank_account, nowdate(), nowdate(), **kwargs)}

		self.assertTrue(listed())
		line.db_set({"status": "Reconciled", "unallocated_amount": 0.01})
		self.assertFalse(listed())
		self.assertTrue(listed(all_transactions=True))

	def test_the_entry_of_a_bank_line_comes_back_with_its_rows(self):
		line = frappe.get_doc(
			{
				"doctype": "Bank Transaction",
				"date": nowdate(),
				"bank_account": self.bank_account,
				"currency": frappe.get_cached_value("Company", self.company, "default_currency"),
				"withdrawal": 12.5,
				"description": "ZZ-MINT-ENTRY-ROWS",
				"reference_number": f"ZZ-{frappe.generate_hash(length=8)}",
			}
		)
		line.insert(ignore_permissions=True)
		line.submit()
		with as_role("accountant"):
			said = br.create_bank_entry_and_reconcile(
				line.name,
				cheque_date=nowdate(),
				posting_date=nowdate(),
				cheque_no="ZZ",
				entries=[
					{"account": self.gl, "bank_account": self.bank_account, "debit": 0, "credit": 12.5},
					{"account": self.expense, "debit": 12.5, "credit": 0},
				],
			)
		self.assertEqual(said["journal_entry"], said["journal_entry_doc"].name)
		booked = {row.account: flt(row.debit - row.credit, 2) for row in said["journal_entry_doc"].accounts}
		self.assertEqual(booked[self.gl], -12.5)
		self.assertEqual(flt(sum(booked.values()), 2), 0)

	def test_the_vat_of_a_charge_without_a_description_names_its_account(self):
		tax_account = frappe.db.get_value("Account", {"company": self.company, "account_type": "Tax", "is_group": 0, "disabled": 0})
		if not tax_account:
			self.skipTest("the company has no tax account")
		charge = {"account": self.expense, "amount": 10.81, "description": "", "cost_center": None}
		rule = {"tax_rate": 8.1, "tax_account": tax_account}
		with unittest.mock.patch.object(vat_utils, "get_company_vat_method", return_value=None), unittest.mock.patch.object(
			vat_utils, "get_account_tax_info", return_value=rule
		), as_role("accountant"):
			empty = br.calculate_deductions_with_vat([dict(charge)], company=self.company)["deductions"]
			named = br.calculate_deductions_with_vat([dict(charge, description="Discount")], company=self.company)["deductions"]
		self.assertEqual([row["description"] for row in empty], ["", f"TVA - {self.expense}"])
		self.assertEqual(named[1]["description"], "TVA - Discount")
		self.assertEqual([flt(row["amount"], 2) for row in empty], [10.0, 0.81])

	def test_the_vat_of_a_charge_is_not_told_to_a_customer_of_the_portal(self):
		charge = {"account": self.expense, "amount": 10.81, "description": "", "cost_center": None}
		with as_role("portal_customer"):
			self.assertRaises(frappe.PermissionError, br.calculate_deductions_with_vat, [charge], company=self.company)
