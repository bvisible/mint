# //// Neoffice — added file (no upstream equivalent).
# ////
# //// A BANK LINE AND A PAYMENT THAT SAYS MORE: NEVER MATCHED WITHOUT A WORD.
# ////
# //// A line of 160 was closed in one click on a payment of 6,900 of somebody else, and nothing said that 6,740 stayed open.
# //// The payment is matched only once the person said what becomes of the difference: it comes in another transfer, or it is
# //// booked on an account and the payment made again for what the bank moved. A smaller payment goes through as before. The
# //// accountant plays the act; Administrator only lays the scenery.

import json

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from frappe.tests.roles import as_role
from frappe.utils import flt, getdate, nowdate

from mint.apis import bank_reconciliation as br
from mint.apis import statement_follow_up as follow_up
from mint.apis import voucher_difference as vd
from mint.apis.test_payment_gap import COMPANY, LEDGER
from mint.apis.test_payment_gap_import import GapImportCase

# //// Neoffice — the undoing of a match is ERPNext's on Frappe 16, ours on Frappe 15; the question and the payment given back are ours on both.
try:
	from erpnext.accounts.doctype.bank_transaction.bank_transaction import (
		unreconcile_transaction,
		unreconcile_transaction_entry,
	)
except ImportError:
	from mint.apis.bank_reconciliation import undo_reconciliation_action as unreconcile_transaction_entry
	from mint.apis.bank_reconciliation import unreconcile_transaction


class BankLineCase(GapImportCase):
	"""A payment typed by hand, a bank line, and the accountant who matches them."""

	def _payment(self, amount, invoice_type="Sales Invoice"):
		"""A payment typed by hand for a part of an open invoice, before the bank says anything."""
		invoice = self.sales if invoice_type == "Sales Invoice" else self.purchase
		pe = get_payment_entry(invoice_type, invoice, party_amount=amount, bank_account=LEDGER)
		pe.posting_date = pe.reference_date = nowdate()
		pe.reference_no = f"ZZ-{frappe.generate_hash(length=8)}"
		with as_role("accountant"):
			pe.insert()
			pe.submit()
		return pe

	def _bank_line(self, amount, receiving=True):
		line = frappe.get_doc(
			{
				"doctype": "Bank Transaction",
				"date": nowdate(),
				"bank_account": self.bank_account,
				"company": COMPANY,
				"currency": "CHF",
				"deposit": amount if receiving else 0,
				"withdrawal": 0 if receiving else amount,
				"description": "ZZ-MINT-VOUCHER-DIFFERENCE",
				"reference_number": f"ZZ-{frappe.generate_hash(length=8)}",
			}
		)
		line.insert()
		line.submit()
		return line

	def _match(self, line, voucher, **said):
		vouchers = json.dumps([{"payment_doctype": voucher.doctype, "payment_name": voucher.name, "amount": 0}])
		with as_role("accountant"):
			return br.reconcile_vouchers(line.name, vouchers, **said)

	def _facts(self, line, voucher, **said):
		with as_role("accountant"):
			return vd.get_voucher_difference(line.name, voucher.doctype, voucher.name, **said)

	def _state(self, line):
		status, left = frappe.db.get_value("Bank Transaction", line.name, ["status", "unallocated_amount"])
		return status, flt(left, 2)

	def _cleared(self, name):
		return bool(frappe.db.get_value("Payment Entry", name, "clearance_date"))

	def _comments(self, doctype, name):
		return " ".join(
			frappe.get_all(
				"Comment", filters={"reference_doctype": doctype, "reference_name": name, "comment_type": "Info"}, pluck="content"
			)
		)


class TestVoucherDifference(BankLineCase):
	# -- a payment larger than the line -----------------------------------------------------------------------------------

	def test_a_larger_payment_is_not_matched_until_the_difference_is_said(self):
		payment, line = self._payment(100), self._bank_line(60)
		with self.assertRaises(frappe.ValidationError) as refused:
			self._match(line, payment)
		self.assertIn(payment.name, str(refused.exception))
		self.assertEqual(self._state(line), ("Unreconciled", 60))
		self.assertFalse(frappe.db.exists("Bank Transaction Payments", {"payment_entry": payment.name}))

	def test_the_two_sums_and_the_two_names_are_shown_before_the_choice(self):
		payment, line = self._payment(100), self._bank_line(98)
		said = self._facts(line, payment, account=self.expense)
		self.assertEqual((said["line_amount"], said["voucher_amount"], said["difference"]), (98, 100, 2))
		self.assertEqual((said["voucher_party"], said["can_book"], said["receiving"]), (payment.party_name, True, True))
		self.assertEqual(flt(sum(row["amount"] for row in said["rows"]), 2), 2)
		# a question writes nothing
		self.assertEqual(frappe.db.get_value("Payment Entry", payment.name, "docstatus"), 1)

	def test_a_rest_expected_later_stays_open_and_says_who_left_it(self):
		payment, line = self._payment(100), self._bank_line(60)
		self._match(line, payment, difference="awaiting")
		self.assertEqual(self._state(line), ("Reconciled", 0))
		self.assertFalse(self._cleared(payment.name))
		for doctype, name in (("Bank Transaction", line.name), ("Payment Entry", payment.name)):
			self.assertIn(payment.name, self._comments(doctype, name))
		# the other transfer comes in: it is the rest to the cent, and nothing is asked
		second = self._bank_line(40)
		self.assertEqual(self._facts(second, payment)["difference"], 0)
		self._match(second, payment)
		self.assertEqual(self._state(second), ("Reconciled", 0))
		self.assertTrue(self._cleared(payment.name))

	def test_a_difference_that_will_not_come_is_booked_and_the_invoice_stays_settled(self):
		owed_before = self._owed("Sales Invoice", self.sales)
		payment, line = self._payment(100), self._bank_line(98)
		self._match(line, payment, difference="booked", difference_account=self.expense)
		self.assertEqual(self._state(line), ("Reconciled", 0))
		self.assertEqual(frappe.db.get_value("Payment Entry", payment.name, "docstatus"), 2)
		again = frappe.get_doc("Payment Entry", {"amended_from": payment.name})
		self.assertEqual((again.docstatus, again.paid_amount, again.received_amount), (1, 98, 98))
		self.assertEqual(flt(sum(row.amount for row in again.deductions), 2), 2)
		self.assertIn(self.expense, [row.account for row in again.deductions])
		self.assertTrue(self._cleared(again.name))
		self.assertEqual(getdate(again.posting_date), getdate(payment.posting_date))
		# the invoice was paid 100 and still is
		self.assertEqual(self._owed("Sales Invoice", self.sales), flt(owed_before - 100, 2))
		bank = frappe.db.get_value(
			"GL Entry", {"voucher_no": again.name, "account": LEDGER, "is_cancelled": 0}, "debit"
		)
		self.assertEqual(flt(bank, 2), 98)

	def test_a_payment_to_a_supplier_is_booked_the_other_way_round(self):
		owed_before = self._owed("Purchase Invoice", self.purchase)
		payment, line = self._payment(50, "Purchase Invoice"), self._bank_line(49, receiving=False)
		self._match(line, payment, difference="booked", difference_account=self.expense)
		again = frappe.get_doc("Payment Entry", {"amended_from": payment.name})
		self.assertEqual((again.paid_amount, flt(sum(row.amount for row in again.deductions), 2)), (49, -1))
		self.assertEqual(self._owed("Purchase Invoice", self.purchase), flt(owed_before - 50, 2))
		self.assertEqual(self._state(line), ("Reconciled", 0))

	def test_a_payment_already_matched_in_part_is_not_made_again(self):
		payment, first, second = self._payment(100), self._bank_line(60), self._bank_line(38)
		self._match(first, payment, difference="awaiting")
		self.assertFalse(self._facts(second, payment)["can_book"])
		with self.assertRaises(frappe.ValidationError):
			self._match(second, payment, difference="booked", difference_account=self.expense)
		self.assertEqual(frappe.db.get_value("Payment Entry", payment.name, "docstatus"), 1)
		self.assertEqual(self._state(first), ("Reconciled", 0))

	def test_a_difference_goes_to_an_income_or_expense_account_only(self):
		payment, line = self._payment(100), self._bank_line(98)
		with self.assertRaises(frappe.ValidationError):
			self._match(line, payment, difference="booked", difference_account=LEDGER)
		self.assertEqual(frappe.db.get_value("Payment Entry", payment.name, "docstatus"), 1)

	def test_an_entry_that_is_no_payment_waits_for_its_rest_but_is_not_booked_here(self):
		entry = frappe.get_doc(
			{
				"doctype": "Journal Entry",
				"company": COMPANY,
				"posting_date": nowdate(),
				"cheque_no": "ZZ-DIFF",
				"cheque_date": nowdate(),
				"accounts": [
					{"account": LEDGER, "debit_in_account_currency": 100},
					{
						"account": self.expense,
						"credit_in_account_currency": 100,
						"cost_center": frappe.get_cached_value("Company", COMPANY, "cost_center"),
					},
				],
			}
		)
		entry.insert()
		entry.submit()
		line = self._bank_line(60)
		said = self._facts(line, entry)
		self.assertEqual((said["difference"], said["can_book"]), (40, False))
		self.assertTrue(said["book_problem"])
		self._match(line, entry, difference="awaiting")
		self.assertEqual(self._state(line), ("Reconciled", 0))

	# -- undoing the match --------------------------------------------------------------------------------------------------

	def _booked(self):
		"""A payment of 100 matched with a line of 98, its difference booked: the line, the payment made again, what is owed."""
		owed = self._owed("Sales Invoice", self.sales)
		payment, line = self._payment(100), self._bank_line(98)
		self._match(line, payment, difference="booked", difference_account=self.expense)
		return line, frappe.db.get_value("Payment Entry", {"amended_from": payment.name}), flt(owed - 100, 2)

	def _back_as_it_was(self, line, again, owed, status="Unreconciled", left=98):
		self.assertEqual(self._state(line), (status, left))
		self.assertEqual(frappe.db.get_value("Payment Entry", again, "docstatus"), 2)
		back = frappe.get_doc("Payment Entry", {"amended_from": again})
		self.assertEqual((back.docstatus, back.paid_amount, back.received_amount), (1, 100, 100))
		self.assertEqual((len(back.deductions), back.clearance_date), (0, None))
		self.assertEqual(self._owed("Sales Invoice", self.sales), owed)
		# nothing of the difference stays on its account
		vouchers = frappe.get_all("Payment Entry", filters={"name": ("in", [again, back.name])}, pluck="name")
		booked = frappe.get_all(
			"GL Entry", filters={"voucher_no": ("in", vouchers), "account": self.expense, "is_cancelled": 0}
		)
		self.assertFalse(booked)
		return back

	def test_undoing_the_match_gives_the_payment_back_without_its_difference(self):
		line, again, owed = self._booked()
		with as_role("accountant"):
			said = vd.get_payments_given_back(line.name)
			unreconcile_transaction(line.name)
		self.assertEqual(said, [{"voucher": again, "amount": 100, "difference": 2}])
		back = self._back_as_it_was(line, again, owed)
		# matched again and undone again, it is a payment like any other
		self._match(line, back, difference="awaiting")
		with as_role("accountant"):
			self.assertEqual(vd.get_payments_given_back(line.name), [])
			unreconcile_transaction(line.name)
		self.assertEqual(frappe.db.get_value("Payment Entry", back.name, "docstatus"), 1)

	def test_undoing_it_from_the_history_does_the_same(self):
		line, again, owed = self._booked()
		with as_role("accountant"):
			unreconcile_transaction_entry(line.name, "Payment Entry", again)
		self._back_as_it_was(line, again, owed)

	def test_cancelling_the_bank_line_itself_gives_the_payment_back_too(self):
		line, again, owed = self._booked()
		with as_role("head_accountant"):  # an accountant may not cancel a bank line
			frappe.get_doc("Bank Transaction", line.name).cancel()
		self._back_as_it_was(line, again, owed, status="Cancelled", left=0)

	def test_a_corrected_payment_the_person_cancels_is_not_made_again(self):
		line, again, _owed = self._booked()
		with as_role("accountant"):
			frappe.get_doc("Payment Entry", again).cancel()
		self.assertEqual(self._state(line), ("Unreconciled", 98))
		self.assertFalse(frappe.db.exists("Payment Entry", {"amended_from": again}))

	def test_a_payment_amended_by_hand_stays_as_the_person_left_it(self):
		payment, line = self._payment(100), self._bank_line(98)
		with as_role("accountant"):
			frappe.get_doc("Payment Entry", payment.name).cancel()
			amended = frappe.copy_doc(payment)
			amended.amended_from = payment.name
			amended.paid_amount = amended.received_amount = 98
			amended.references[0].allocated_amount = 98
			amended.insert()
			amended.submit()
		self._match(line, amended)
		with as_role("accountant"):
			self.assertEqual(vd.get_payments_given_back(line.name), [])
			unreconcile_transaction(line.name)
		self.assertEqual(frappe.db.get_value("Payment Entry", amended.name, "docstatus"), 1)

	def test_a_request_cannot_say_that_the_payment_was_just_made_for_the_line(self):
		payment, line = self._payment(100), self._bank_line(60)
		vouchers = json.dumps([{"payment_doctype": "Payment Entry", "payment_name": payment.name, "amount": 0}])
		with as_role("accountant"), self.assertRaises(frappe.ValidationError):
			frappe.call(
				br.reconcile_vouchers, bank_transaction_name=line.name, vouchers=vouchers, is_new_voucher=1
			)
		self.assertEqual(self._state(line), ("Unreconciled", 60))

	# -- what does not change ---------------------------------------------------------------------------------------------

	def test_the_same_sum_and_a_smaller_payment_ask_nothing(self):
		payment, line = self._payment(100), self._bank_line(150)
		self._match(line, payment)
		self.assertEqual(self._state(line), ("Unreconciled", 50))
		self.assertTrue(self._cleared(payment.name))
		other = self._payment(50)
		self._match(line, other)
		self.assertEqual(self._state(line), ("Reconciled", 0))

	def test_somebody_who_may_not_read_the_bank_learns_nothing(self):
		payment, line = self._payment(100), self._bank_line(98)
		for role in ("Guest", "sales_user"):
			with self.subTest(role), as_role(role), self.assertRaises(frappe.PermissionError):
				vd.get_voucher_difference(line.name, "Payment Entry", payment.name)
			with self.subTest(role), as_role(role), self.assertRaises(frappe.PermissionError):
				vd.get_payments_given_back(line.name)

	def test_somebody_who_may_not_match_changes_nothing_and_learns_no_sum(self):
		payment, line = self._payment(100), self._bank_line(98)
		vouchers = json.dumps([{"payment_doctype": payment.doctype, "payment_name": payment.name, "amount": 0}])
		for role in ("Guest", "sales_user"):
			for said in ({}, {"difference": "booked", "difference_account": self.expense}):
				with self.subTest(role, **said), as_role(role), self.assertRaises(frappe.PermissionError):
					br.reconcile_vouchers(line.name, vouchers, **said)
		self.assertEqual(frappe.db.get_value("Payment Entry", payment.name, "docstatus"), 1)
		self.assertEqual(self._state(line), ("Unreconciled", 98))


class TestWhoMatchedTheLine(BankLineCase):
	def test_the_screen_says_who_matched_the_line_not_who_typed_the_payment(self):
		payment, line = self._payment(100), self._bank_line(100)
		frappe.db.set_value(
			"Payment Entry", payment.name, {"creation": "2026-01-02 08:00:00", "owner": "Guest"}, update_modified=False
		)
		vouchers = json.dumps([{"payment_doctype": "Payment Entry", "payment_name": payment.name, "amount": 100}])
		with as_role("accountant"):
			who = frappe.session.user
			br.reconcile_vouchers(line.name, vouchers)
		voucher = follow_up._vouchers(line.name)[0]
		self.assertEqual(voucher["by"], who)
		self.assertNotEqual(str(voucher["on"])[:10], "2026-01-02")


class TestTheImportTakesOnlyThePaymentOfTheLine(GapImportCase):
	"""# role-check: ok the statement import is a job of the system"""

	def _typed(self, amount):
		pe = get_payment_entry("Sales Invoice", self.sales, party_amount=amount, bank_account=LEDGER)
		pe.posting_date = pe.reference_date = nowdate()
		# a payment typed by hand often carries the number of the invoice as its reference
		pe.reference_no = self.sales
		with as_role("accountant"):
			pe.insert()
			pe.submit()
		return pe.name

	def _linked(self, statement):
		line = statement.transactions[0]
		return frappe.get_all("Bank Transaction Payments", filters={"parent": line.bank_transaction}, pluck="payment_entry")

	def test_a_payment_of_another_sum_is_not_the_payment_of_the_line(self):
		typed = self._typed(100)
		statement = self._import(self._line("Sales Invoice", self.sales, 37))
		self.assertNotIn(typed, self._linked(statement))

	def test_a_second_transfer_is_not_matched_with_the_payment_of_the_first(self):
		typed = self._typed(100)
		first = self._import(self._line("Sales Invoice", self.sales, 100))
		self.assertEqual(self._linked(first), [typed])
		second = self._import(self._line("Sales Invoice", self.sales, 100))
		self.assertNotIn(typed, self._linked(second))
		self.assertNotEqual(second.transactions[0].status, "Paid")
