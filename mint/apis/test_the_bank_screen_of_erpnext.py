# //// Neoffice — added file (no upstream equivalent).
# ////
# //// WHAT THE BANK SCREEN OF ERPNEXT 16 READS FROM US.
# ////
# //// On Frappe 16 our screens live in the banking module of ERPNext and call these methods by name. Two answers were made
# //// for it: the closing balance, typed there in ERPNext's own document, and the entry that a bank line was booked as,
# //// whose rows the history of the screen shows. The accountant plays the act; Administrator only lays the scenery.

import unittest
import unittest.mock

import frappe
from frappe.tests.roles import as_role
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, flt, nowdate

from erpnext.accounts.doctype.bank_account import bank_account as erpnext_bank_account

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
			accounts.set_closing_balance_as_per_statement(self.bank_account, day, 10.0)
			erpnext_bank_account.set_closing_balance_as_per_statement(self.bank_account, add_days(day, 1), 20.0)
		self.assertEqual(self._balance(add_days(day, 5)), (add_days(day, 1), 20.0, "typed"))
		# asked for the day before, the older figure answers
		self.assertEqual(self._balance(day), (day, 10.0, "typed"))

	def test_the_same_day_typed_in_both_is_the_one_written_last(self):
		day = add_days(nowdate(), 400)
		with as_role("accountant"):
			accounts.set_closing_balance_as_per_statement(self.bank_account, day, 10.0)
			erpnext_bank_account.set_closing_balance_as_per_statement(self.bank_account, day, 30.0)
		self.assertEqual(self._balance(day), (day, 30.0, "typed"))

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
