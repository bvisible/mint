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

	def test_the_difference_is_told_with_the_account_of_the_expense(self):
		line, entry = self._line(990), self._draft_entry()

		with as_role("accountant"):
			said = br.get_draft_je_difference(line.name, entry.name)

		self.assertEqual(said["difference"], 14.40)
		self.assertEqual(said["bank_amount"], 990)
		self.assertEqual(said["entry_amount"], TICKET)
		self.assertEqual(said["default_account"], self.expense)
		self.assertTrue(said["can_complete"])

	def test_a_tip_is_booked_on_the_chosen_account_and_the_line_closes(self):
		line, entry = self._line(990), self._draft_entry()

		self._submit(line, entry, difference_account=self.other)

		entry.reload()
		self.assertEqual(entry.docstatus, 1)
		self.assertEqual(flt(entry.total_debit, 2), 990)
		self.assertEqual(flt(entry.total_credit, 2), 990)
		rows = {row.account: row for row in entry.accounts}
		self.assertEqual(flt(rows[self.gl].credit, 2), 990)
		self.assertEqual(flt(rows[self.other].debit, 2), 14.40)
		self.assertEqual(frappe.db.get_value("Bank Transaction", line.name, "status"), "Reconciled")

	def test_a_bank_line_below_the_ticket_credits_the_difference(self):
		line, entry = self._line(970), self._draft_entry()

		self._submit(line, entry, difference_account=self.other)

		entry.reload()
		rows = {row.account: row for row in entry.accounts}
		self.assertEqual(flt(rows[self.gl].credit, 2), 970)
		self.assertEqual(flt(rows[self.other].credit, 2), 5.60)
		self.assertEqual(flt(entry.total_debit, 2), flt(entry.total_credit, 2))

	def test_a_difference_without_an_account_is_refused_and_the_entry_stays_a_draft(self):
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
		entry.reload()
		self.assertEqual(len(entry.accounts), 2)
		self.assertEqual(frappe.db.get_value("Bank Transaction", line.name, "status"), "Reconciled")
