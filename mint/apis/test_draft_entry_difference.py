# //// Neoffice — added file (no upstream equivalent).
# ////
# //// A DRAFT ENTRY MADE FROM A TICKET, AGAINST A BANK LINE THAT SAYS ANOTHER SUM (A TIP ADDED ON THE TERMINAL).
# ////
# //// The ticket said 975.60, the card paid 990.00. The accountant sees the difference, chooses the account it goes
# //// to (by default the account of the entry's own expense line), and the entry is completed with one line for it
# //// and submitted for what the bank says. Without a difference nothing changes; a difference with no account is
# //// refused and the entry stays a draft. The accountant plays the act; Administrator only lays the scenery.

import unittest

import frappe
from frappe.tests.roles import as_role
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt, nowdate

from mint.apis import bank_reconciliation as br

TICKET = 975.60


class TestDraftEntryDifference(FrappeTestCase):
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
				"Account", {"company": row.company, "root_type": "Expense", "is_group": 0, "account_type": ["!=", "Tax"]}
			)
			other = frappe.db.get_value(
				"Account",
				{"company": row.company, "root_type": "Expense", "is_group": 0, "account_type": ["!=", "Tax"], "name": ["!=", expense]},
			)
			if expense and other:
				cls.bank_account, cls.gl, cls.company, cls.expense, cls.other = row.name, row.account, row.company, expense, other
				cls.cost_center = frappe.db.get_value("Company", row.company, "cost_center")
				break
		if not cls.bank_account:
			raise unittest.SkipTest("no bank account of a company with an open fiscal year and two expense accounts")

	def _line(self, amount):
		"""A card payment of `amount` the bank reports today."""
		line = frappe.get_doc(
			{
				"doctype": "Bank Transaction",
				"date": nowdate(),
				"bank_account": self.bank_account,
				"currency": frappe.get_cached_value("Company", self.company, "default_currency"),
				"withdrawal": amount,
				"description": "ZZ-MINT-TICKET-DIFFERENCE",
				"reference_number": f"ZZ-{frappe.generate_hash(length=8)}",
			}
		)
		line.insert(ignore_permissions=True)
		line.submit()
		return line

	def _draft_entry(self, amount=TICKET):
		entry = frappe.get_doc(
			{
				"doctype": "Journal Entry",
				"company": self.company,
				"posting_date": nowdate(),
				"cheque_no": "ZZ-TICKET",
				"cheque_date": nowdate(),
				"accounts": [
					{"account": self.expense, "debit_in_account_currency": amount, "cost_center": self.cost_center},
					{"account": self.gl, "credit_in_account_currency": amount, "cost_center": self.cost_center},
				],
			}
		)
		entry.insert(ignore_permissions=True)
		return entry

	def _submit(self, line, entry, **kwargs):
		with as_role("accountant"):
			return br.submit_draft_je_and_reconcile(line.name, entry.name, **kwargs)

	def _table(self, line, entry, account=None, with_difference=True):
		"""The rows the table of the bank entry comes with, as the window posts them (bank row first)."""
		with as_role("accountant"):
			said = br.get_draft_je_difference(line.name, entry.name)
		bank_row = {"account": self.gl, "bank_account": line.bank_account, "debit": 0, "credit": line.withdrawal, "cost_center": ""}
		rows = [bank_row] + said["entries"]
		if with_difference and said["difference_entry"]:
			row = dict(said["difference_entry"])
			if account:
				row["account"] = account
			rows.append(row)
		return said, rows

	def _complete(self, line, entry, rows, **kwargs):
		with as_role("accountant"):
			return br.complete_draft_je_and_reconcile(
				line.name,
				entry.name,
				cheque_date=nowdate(),
				posting_date=nowdate(),
				cheque_no="ZZ-TICKET",
				entries=rows,
				**kwargs,
			)

	def _account_with_vat(self, rate=8.1):
		"""`other` becomes an account whose rule says VAT, as a company sets it in its tax template."""
		tax_account = frappe.db.get_value("Account", {"company": self.company, "account_type": "Tax", "is_group": 0, "disabled": 0})
		if not tax_account:
			raise unittest.SkipTest("the company has no tax account")
		template = frappe.get_doc(
			{
				"doctype": "Item Tax Template",
				"title": f"ZZ-MINT-DIFF-VAT-{frappe.generate_hash(length=6)}",
				"company": self.company,
				"taxes": [{"tax_type": tax_account, "tax_rate": rate}],
			}
		).insert(ignore_permissions=True)
		frappe.db.set_value("Account", self.other, "taxable_account", template.name)
		frappe.clear_document_cache("Account", self.other)
		return tax_account

	def test_the_table_comes_filled_with_the_ticket_and_one_row_for_the_difference(self):
		line, entry = self._line(990), self._draft_entry()

		said, rows = self._table(line, entry)

		self.assertEqual(said["difference"], 14.40)
		self.assertEqual(said["default_source"], "entry")
		self.assertEqual(said["difference_entry"]["account"], self.expense)
		self.assertEqual(said["difference_entry"]["debit"], 14.40)
		self.assertEqual([row["account"] for row in said["entries"]], [self.expense])
		self.assertTrue(said["entries"][0]["skip_vat"])
		self.assertTrue(said["can_complete"])

	def test_the_difference_is_completed_in_the_same_entry_with_its_vat(self):
		tax_account = self._account_with_vat(8.1)
		line, entry = self._line(990), self._draft_entry()
		_, rows = self._table(line, entry, account=self.other)

		with as_role("accountant"):
			preview = br.preview_bank_entry_with_vat(
				line.name, nowdate(), nowdate(), "ZZ-TICKET", rows
			)
		self.assertTrue(preview["is_balanced"])

		self._complete(line, entry, rows)

		entry.reload()
		self.assertEqual(entry.docstatus, 1)
		by_account = {}
		for row in entry.accounts:
			by_account.setdefault(row.account, 0)
			by_account[row.account] += flt(row.debit - row.credit, 2)
		self.assertEqual(by_account[self.expense], TICKET)
		self.assertEqual(by_account[self.other], 13.32)
		self.assertEqual(by_account[tax_account], 1.08)
		self.assertEqual(by_account[self.gl], -990)
		self.assertEqual(frappe.db.get_value("Bank Transaction", line.name, "status"), "Reconciled")

	def test_a_difference_on_an_account_without_vat_is_booked_whole(self):
		line, entry = self._line(990), self._draft_entry()
		_, rows = self._table(line, entry, account=self.other)

		self._complete(line, entry, rows)

		entry.reload()
		self.assertEqual(len(entry.accounts), 3)
		self.assertEqual(flt(entry.total_debit, 2), 990)

	def test_the_screen_is_answered_the_accounts_an_entry_was_booked_on(self):
		# the history of the bank screen reads them: with the name of the entry alone, opening it left a blank page
		line, entry = self._line(990), self._draft_entry()
		_, rows = self._table(line, entry, account=self.other)
		completed = self._complete(line, entry, rows, disable_vat_calculation=True)

		made_line = self._line(50)
		with as_role("accountant"):
			made = br.create_bank_entry_and_reconcile(
				made_line.name,
				cheque_date=nowdate(),
				posting_date=nowdate(),
				cheque_no="ZZ-TICKET",
				user_remark="",
				entries=[
					{"account": self.gl, "bank_account": made_line.bank_account, "debit": 0, "credit": 50},
					{"account": self.expense, "debit": 50, "credit": 0, "cost_center": self.cost_center},
				],
				disable_vat_calculation=True,
			)

		for said, accounts in ((completed, {self.gl, self.expense, self.other}), (made, {self.gl, self.expense})):
			self.assertEqual(said["journal_entry_doc"].name, said["journal_entry"])
			self.assertEqual({row.account for row in said["journal_entry_doc"].accounts}, accounts)

	def test_the_rest_of_the_bank_line_can_be_left_for_the_next_ticket(self):
		line, entry = self._line(990), self._draft_entry()
		_, rows = self._table(line, entry, with_difference=False)

		self._complete(line, entry, rows, keep_open=1)

		entry.reload()
		self.assertEqual(entry.docstatus, 1)
		self.assertEqual(flt(entry.total_debit, 2), TICKET)
		line.reload()
		self.assertNotEqual(line.status, "Reconciled")
		self.assertEqual(flt(line.unallocated_amount, 2), 14.40)

	def test_an_entry_bigger_than_the_bank_line_cannot_be_left_open(self):
		line, entry = self._line(970), self._draft_entry()
		_, rows = self._table(line, entry, with_difference=False)

		with self.assertRaises(frappe.ValidationError):
			self._complete(line, entry, rows, keep_open=1)

		self.assertEqual(frappe.db.get_value("Journal Entry", entry.name, "docstatus"), 0)

	def test_a_difference_is_never_submitted_without_the_table(self):
		line, entry = self._line(990), self._draft_entry()

		with self.assertRaises(frappe.ValidationError):
			self._submit(line, entry)

		self.assertEqual(frappe.db.get_value("Journal Entry", entry.name, "docstatus"), 0)
		self.assertEqual(frappe.db.get_value("Bank Transaction", line.name, "status"), "Unreconciled")

	def test_equal_sums_ask_for_nothing_and_change_nothing(self):
		line, entry = self._line(TICKET), self._draft_entry()

		with as_role("accountant"):
			said = br.get_draft_je_difference(line.name, entry.name)
		self._submit(line, entry)

		self.assertEqual(said["difference"], 0)
		self.assertIsNone(said["difference_entry"])
		entry.reload()
		self.assertEqual(len(entry.accounts), 2)
		self.assertEqual(frappe.db.get_value("Bank Transaction", line.name, "status"), "Reconciled")
