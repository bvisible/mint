# //// Neoffice — added file (no upstream equivalent).
# ////
# //// A BANK ACCOUNT IN EUROS IS WORKED FROM THE BANK SCREEN LIKE THE ONE IN FRANCS.
# ////
# //// Found on 2026-12-23 on a site with a bank account in euros: the fees of such an account could not be recorded (ERPNext
# //// refused the entry: « Please check Multi Currency option… »), and the card that shows the open invoices of the customer
# //// let the person tick them, then refused the payment. The company books in francs: what the person reads and types is in
# //// euros, what the books receive is in the currency of each account, at the rate of the day of the bank line.

import unittest
from unittest.mock import patch

import frappe
from frappe.tests.roles import as_role
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt, nowdate

from mint.apis import bank_reconciliation, line_invoices

RATE = 0.93  # the day of the bank line
INVOICE_RATE = 0.97  # the day of the invoices
LESS, MORE = 10.5, 10.1
PREFIX = "MINT EUR TEST"


def _leaf(doctype):
	return frappe.get_all(doctype, filters={"is_group": 0}, pluck="name", limit=1)[0]


class TestABankLineInAForeignCurrency(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		bank = frappe.db.sql(
			"""select a.name, a.company, a.parent_account from `tabBank Account` b join `tabAccount` a on a.name = b.account
			join `tabCompany` c on c.name = a.company
			where b.is_company_account = 1 and a.account_currency = 'CHF' and c.default_currency = 'CHF'
				and exists (select 1 from `tabAccount` r where r.company = a.company and r.account_type = 'Receivable'
					and r.account_currency = 'EUR' and r.is_group = 0 and r.disabled = 0)
			order by b.is_default desc, b.creation limit 1""",
			as_dict=True,
		)
		if not bank:
			raise unittest.SkipTest("needs a company in francs with a bank account and a receivable account in euros")
		cls.company, cls.bank_group = bank[0].company, bank[0].parent_account
		if not frappe.get_cached_value("Company", cls.company, "exchange_gain_loss_account"):
			raise unittest.SkipTest("needs the account of the exchange gains and losses of the company")
		cls.debtors = {
			currency: frappe.db.get_value(
				"Account",
				{"company": cls.company, "account_type": "Receivable", "account_currency": currency, "is_group": 0, "disabled": 0},
			)
			for currency in ("EUR", "CHF")
		}
		cls._scene()

	def setUp(self):
		frappe.set_user("Administrator")

	@classmethod
	def _scene(cls):
		"""A bank account in euros, an account for its fees, and the rate of today. Undone with the class."""
		expense_group = frappe.db.get_value(
			"Account", {"company": cls.company, "root_type": "Expense", "is_group": 1, "parent_account": ["is", "set"]}, order_by="lft desc"
		)
		tax_group = frappe.db.get_value(
			"Account", {"company": cls.company, "root_type": "Liability", "is_group": 1, "parent_account": ["is", "set"]}, order_by="lft desc"
		)
		cls.ledger = cls._account("bank", cls.bank_group, "Bank", "EUR")
		cls.fees = cls._account("fees", expense_group, "", "CHF")
		cls.fees_with_vat = cls._account("fees with VAT", expense_group, "", "CHF")
		vat = cls._account("vat", tax_group, "Tax", "CHF")
		template = frappe.get_doc(
			{
				"doctype": "Item Tax Template",
				"title": PREFIX,
				"company": cls.company,
				"taxes": [{"tax_type": vat, "tax_rate": 8.1}],
			}
		).insert()
		frappe.db.set_value("Account", cls.fees_with_vat, "taxable_account", template.name)
		if not frappe.db.exists("Bank", PREFIX):
			frappe.get_doc({"doctype": "Bank", "bank_name": PREFIX}).insert()
		cls.bank_account = (
			frappe.get_doc(
				{
					"doctype": "Bank Account",
					"account_name": PREFIX,
					"bank": PREFIX,
					"account": cls.ledger,
					"company": cls.company,
					"is_company_account": 1,
				}
			)
			.insert()
			.name
		)
		frappe.db.delete("Currency Exchange", {"date": nowdate(), "from_currency": "EUR", "to_currency": "CHF"})
		frappe.get_doc(
			{
				"doctype": "Currency Exchange",
				"date": nowdate(),
				"from_currency": "EUR",
				"to_currency": "CHF",
				"exchange_rate": RATE,
				"for_buying": 1,
				"for_selling": 1,
			}
		).insert()

	@classmethod
	def _account(cls, name, parent, account_type, currency):
		return (
			frappe.get_doc(
				{
					"doctype": "Account",
					"company": cls.company,
					"account_name": f"{PREFIX} {name}",
					"account_type": account_type,
					"account_currency": currency,
					"parent_account": parent,
				}
			)
			.insert()
			.name
		)

	def _line(self, amount, party=None):
		doc = frappe.get_doc(
			{
				"doctype": "Bank Transaction",
				"date": nowdate(),
				"bank_account": self.bank_account,
				"company": self.company,
				"currency": "EUR",
				"deposit": max(amount, 0),
				"withdrawal": max(-amount, 0),
				"description": PREFIX,
				"reference_number": f"{PREFIX} {amount}",
				"party_type": "Customer" if party else None,
				"party": party,
			}
		).insert()
		doc.submit()
		return doc.name

	def _customer(self, name):
		return (
			frappe.get_doc(
				{
					"doctype": "Customer",
					"customer_name": f"{PREFIX} {name}",
					"customer_group": _leaf("Customer Group"),
					"territory": _leaf("Territory"),
				}
			)
			.insert()
			.name
		)

	def _invoice(self, customer, amount, debtors="EUR"):
		income = frappe.get_cached_value("Company", self.company, "default_income_account")
		doc = frappe.get_doc(
			{
				"doctype": "Sales Invoice",
				"company": self.company,
				"customer": customer,
				"currency": "EUR",
				"conversion_rate": INVOICE_RATE,
				"plc_conversion_rate": 1,
				"debit_to": self.debtors[debtors],
				"items": [
					{
						"item_name": PREFIX,
						"description": PREFIX,
						"qty": 1,
						"uom": "Nos" if frappe.db.exists("UOM", "Nos") else _leaf_uom(),
						"rate": amount,
						"income_account": income,
						"cost_center": frappe.get_cached_value("Company", self.company, "cost_center"),
					}
				],
			}
		)
		doc.insert()
		doc.submit()
		return doc

	def _fee(self, line, amount, account=None):
		"""What the window « Bank Entry » posts for a sum taken by the bank: every amount is in the currency of the line."""
		with as_role("accountant"):
			answer = bank_reconciliation.create_bank_entry_and_reconcile(
				bank_transaction_name=line,
				cheque_date=nowdate(),
				posting_date=nowdate(),
				cheque_no=PREFIX,
				user_remark=PREFIX,
				entries=[
					{"account": self.ledger, "bank_account": self.bank_account, "debit": 0, "credit": amount},
					{"account": account or self.fees, "debit": amount, "credit": 0},
				],
			)
		return frappe.get_doc("Journal Entry", answer["journal_entry"])

	def _row(self, entry, account):
		return next(row for row in entry.accounts if row.account == account)

	# -- the bank entry ----------------------------------------------------------------------------------------------------

	def test_the_fees_of_an_account_in_euros_are_booked_in_francs(self):
		line = self._line(-15)
		entry = self._fee(line, 15)
		bank, fees = self._row(entry, self.ledger), self._row(entry, self.fees)
		self.assertEqual((flt(bank.credit_in_account_currency, 2), flt(bank.credit, 2)), (15.0, 13.95))
		self.assertEqual((flt(fees.debit_in_account_currency, 2), flt(fees.debit, 2)), (13.95, 13.95))
		done = frappe.db.get_value("Bank Transaction", line, ["status", "unallocated_amount"], as_dict=True)
		self.assertEqual((done.status, flt(done.unallocated_amount)), ("Reconciled", 0.0))

	def test_a_sum_cut_for_its_vat_stays_balanced_to_the_cent(self):
		# at 0.93, the base and the VAT rounded each by itself make one cent less, then one cent more, than the bank row
		for amount, francs in ((LESS, flt(LESS * RATE, 2)), (MORE, flt(MORE * RATE, 2))):
			entry = self._fee(self._line(-amount), amount, self.fees_with_vat)
			self.assertEqual(len(entry.accounts), 3)
			self.assertEqual(flt(self._row(entry, self.ledger).credit, 2), francs)
			self.assertEqual((flt(entry.total_debit, 2), flt(entry.total_credit, 2)), (francs, francs))

	def test_an_entry_that_does_not_balance_is_still_refused(self):
		line = self._line(-15)
		with as_role("accountant"), self.assertRaises(frappe.ValidationError):
			bank_reconciliation.create_bank_entry_and_reconcile(
				bank_transaction_name=line,
				cheque_date=nowdate(),
				posting_date=nowdate(),
				cheque_no=PREFIX,
				entries=[
					{"account": self.ledger, "bank_account": self.bank_account, "debit": 0, "credit": 15},
					{"account": self.fees, "debit": 14, "credit": 0},
				],
			)

	def test_without_a_rate_nothing_is_booked_and_the_person_is_told(self):
		line = self._line(-15)
		with patch("erpnext.setup.utils.get_exchange_rate", return_value=0):
			with self.assertRaisesRegex(frappe.ValidationError, "EUR"):
				self._fee(line, 15)
		self.assertEqual(flt(frappe.db.get_value("Bank Transaction", line, "unallocated_amount")), 15.0)

	# -- the open invoices of the customer -----------------------------------------------------------------------------------

	def test_two_invoices_in_euros_are_settled_from_the_card_at_the_rate_of_the_day(self):
		customer = self._customer("euros")
		one, two = self._invoice(customer, 100), self._invoice(customer, 50)
		owed = [flt(doc.outstanding_amount, 2) for doc in (one, two)]
		line = self._line(sum(owed), customer)
		with as_role("accountant"):
			card = line_invoices.get_candidates(line)
			self.assertEqual({row["name"]: row["outstanding"] for row in card["invoices"]}, {one.name: owed[0], two.name: owed[1]})
			answer = line_invoices.settle(
				line, [{"invoice": one.name, "amount": owed[0]}, {"invoice": two.name, "amount": owed[1]}], customer
			)
		pe = frappe.get_doc("Payment Entry", answer["payment_entry"])
		self.assertEqual(flt(pe.received_amount, 2), sum(owed))
		self.assertEqual(flt(pe.base_received_amount, 2), flt(sum(owed) * RATE, 2))
		for doc in (one, two):
			self.assertEqual(flt(frappe.db.get_value("Sales Invoice", doc.name, "outstanding_amount"), 2), 0.0)
		self.assertEqual(frappe.db.get_value("Bank Transaction", line, "status"), "Reconciled")
		# the customer owed francs at the rate of the invoice: what the rate moved since is a loss, not a sum still owed
		left = frappe.db.sql(
			"select sum(debit - credit) from `tabGL Entry` where party = %s and is_cancelled = 0 and account = %s",
			(customer, self.debtors["EUR"]),
		)[0][0]
		self.assertEqual(flt(left, 2), 0.0)

	def test_an_invoice_in_euros_booked_in_francs_is_left_to_the_payment_window(self):
		field = "allow_multi_currency_invoices_against_single_party_account"
		before = frappe.db.get_single_value("Accounts Settings", field)
		self.addCleanup(frappe.db.set_single_value, "Accounts Settings", field, before)
		frappe.db.set_single_value("Accounts Settings", field, 1)
		customer = self._customer("francs")
		invoice = self._invoice(customer, 100, debtors="CHF")
		line = self._line(100, customer)
		with as_role("accountant"):
			self.assertEqual(line_invoices.get_candidates(line)["invoices"], [])
			with self.assertRaisesRegex(frappe.ValidationError, "payment window"):
				line_invoices.settle(line, [{"invoice": invoice.name, "amount": 100}], customer)


def _leaf_uom():
	return frappe.get_all("UOM", pluck="name", limit=1)[0]
