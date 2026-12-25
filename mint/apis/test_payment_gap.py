# //// Neoffice — added file (no upstream equivalent).
# ////
# //// WHAT A PAYMENT IS TO THE INVOICE IT SETTLES: THE VERDICTS, WHEN THEY MAY BE PASSED BY THEMSELVES, AND THE ENTRY.
# ////
# //// Played on real invoices of the site, with the settings of the company set in the test's transaction. The
# //// entries are made the way the bank statement import makes them: by the system, nobody in front of the screen
# //// (hence the `role-check` on the tests that book).

import unittest
from unittest.mock import patch

import frappe
from frappe.tests.roles import as_role
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, flt, nowdate

from mint.apis import payment_gap

COMPANY = "AlpInnovate SA"
LEDGER = "1020 - Compte courant Banques CHF - pri"
GAP_ACCOUNT = "3295 - Pertes sur clients, variation de prix - pri"
FREE_OF_TERMS = (
	"not exists (select 1 from `tabPayment Schedule` ps where ps.parent = inv.name and ps.discount > 0)"
)


def _an_invoice(doctype: str, at_least: float, **extra):
	# A field another app adds (`scor_reference` comes with erpnextswiss) is not a column on the bare site of the
	# CI: no such invoice there, so the test class skips instead of dying in SQL.
	if any(not frappe.db.has_column(doctype, field) for field in extra):
		return None
	conditions = [
		"inv.docstatus = 1",
		f"inv.outstanding_amount >= {at_least}",
		f"inv.company = '{COMPANY}'",
		"inv.currency = 'CHF'",
		FREE_OF_TERMS,
	] + [f"inv.{field} {condition}" for field, condition in extra.items()]
	rows = frappe.db.sql(
		f"select inv.name from `tab{doctype}` inv where {' and '.join(conditions)} order by inv.creation desc limit 1"
	)
	return rows[0][0] if rows else None


def _a_dunning_on(invoice: str, fee: float = 20.0):
	"""A validated dunning of the sales invoice that asks `fee`, made in the test's transaction. Its Dunning Type books
	the fee on the income account of the company, which is not the account of the gaps: an entry that went to the gap
	account would not be the dunning's."""
	from erpnext.accounts.doctype.sales_invoice.sales_invoice import create_dunning

	# a dunning is raised on what is overdue
	overdue = add_days(nowdate(), -20)
	frappe.db.set_value("Sales Invoice", invoice, "due_date", overdue)
	frappe.db.sql("update `tabPayment Schedule` set due_date = %s where parent = %s", (overdue, invoice))
	dunning_type = frappe.new_doc("Dunning Type")
	dunning_type.dunning_type = "Gap Test Fee Notice"
	dunning_type.company = COMPANY
	dunning_type.dunning_fee = fee
	dunning_type.rate_of_interest = 0
	dunning_type.income_account = frappe.get_cached_value("Company", COMPANY, "default_income_account")
	dunning_type.cost_center = frappe.get_cached_value("Company", COMPANY, "cost_center")
	dunning_type.append("dunning_letter_text", {"language": "en", "body_text": "test", "closing_text": "test"})
	dunning_type.insert()
	dunning = create_dunning(invoice)
	dunning.dunning_type = dunning_type.name
	dunning.dunning_fee = fee
	dunning.save()
	dunning.submit()
	return dunning


def _grant_a_discount(invoice: str, percent: float = 2, days: int = 10) -> bool:
	"""The terms of the invoice grant `percent` % for `days` more days (in the test's transaction). False without a schedule."""
	row = frappe.get_all("Payment Schedule", filters={"parent": invoice}, pluck="name", limit=1)
	if row:
		terms = {"discount_type": "Percentage", "discount": percent, "discount_date": add_days(nowdate(), days)}
		frappe.db.set_value("Payment Schedule", row[0], terms)
	return bool(row)


class TestPaymentGap(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.sales = _an_invoice("Sales Invoice", 200, total_taxes_and_charges="> 0", scor_reference="is not null")
		cls.purchase = _an_invoice("Purchase Invoice", 100, is_proposed="= 0")
		if not (cls.sales and cls.purchase):
			raise unittest.SkipTest("needs an open sales invoice with VAT and a SCOR reference and an open purchase invoice")
		# a gap on a sale goes to an income account, a gap on a purchase to an expense account of its own
		cls.expense = frappe.db.get_value(
			"Account", {"company": COMPANY, "root_type": "Expense", "is_group": 0, "disabled": 0}, "name", order_by="name"
		)
		if not (cls.expense and frappe.db.has_column("Neoffice Company Settings", "payment_gap_account_purchases")):
			raise unittest.SkipTest("needs an expense account and the purchases gap account on the company settings")

	def setUp(self):
		# Each test has the invoices as the site has them: what one books, the next does not see.
		frappe.db.savepoint("payment_gap_test")
		self._settings()

	def tearDown(self):
		frappe.db.rollback(save_point="payment_gap_test")
		frappe.clear_document_cache("Company", COMPANY)

	def _settings(self, **values):
		defaults = {
			"payment_gap_automatic": 0,
			"payment_gap_partial_automatic": 0,
			"rounding_tolerance": 0.05,
			"accepted_rebate_floor": 0,
			"accepted_rebate_percent": 0,
			"accepted_rebate_cap": 0,
			"payment_gap_account": GAP_ACCOUNT,
			"payment_gap_account_purchases": self.expense,
		}
		frappe.db.set_value("Neoffice Company Settings", COMPANY, {**defaults, **values})

	def _outstanding(self, doctype, name):
		return flt(frappe.db.get_value(doctype, name, "outstanding_amount"), 2)

	def _judge(self, doctype, name, amount, reference=None):
		return payment_gap.judge(doctype, name, amount, nowdate(), reference)

	# -- the verdicts ---------------------------------------------------------------------------------------------

	def test_to_the_cent_is_exact_and_always_automatic(self):
		owed = self._outstanding("Sales Invoice", self.sales)
		for amount in (owed, owed - 0.01, owed + 0.01):
			verdict = self._judge("Sales Invoice", self.sales, amount)
			self.assertEqual((verdict.kind, verdict.automatic), ("exact", True))

	def test_a_few_centimes_either_way_are_a_rounding(self):
		owed = self._outstanding("Sales Invoice", self.sales)
		for amount in (owed - 0.03, owed + 0.04):
			self.assertEqual(self._judge("Sales Invoice", self.sales, amount).kind, "rounding")
		self.assertEqual(self._judge("Sales Invoice", self.sales, owed - 0.06).kind, "partial")

	def test_more_than_owed_is_never_passed_by_itself(self):
		self._settings(payment_gap_automatic=1, payment_gap_partial_automatic=1)
		verdict = self._judge("Sales Invoice", self.sales, self._outstanding("Sales Invoice", self.sales) + 9.25)
		self.assertEqual((verdict.kind, verdict.automatic), ("overpaid", False))
		self.assertTrue(verdict.reason)

	def test_nothing_is_automatic_until_the_company_switches_it_on(self):
		owed = self._outstanding("Sales Invoice", self.sales)
		off = self._judge("Sales Invoice", self.sales, owed - 0.03)
		self.assertEqual((off.kind, off.automatic), ("rounding", False))
		self._settings(payment_gap_automatic=1)
		self.assertTrue(self._judge("Sales Invoice", self.sales, owed - 0.03).automatic)

	def test_a_rebate_is_accepted_within_the_percentage_on_sales_only(self):
		self._settings(payment_gap_automatic=1, accepted_rebate_percent=5, accepted_rebate_cap=500)
		owed = self._outstanding("Sales Invoice", self.sales)
		four_percent = flt(owed * 0.96, 2)
		verdict = self._judge("Sales Invoice", self.sales, four_percent)
		self.assertEqual((verdict.kind, verdict.automatic, verdict.needs_confirmation), ("accepted_rebate", True, False))
		# beyond the percentage, and a percentage left at 0: a partial payment
		self.assertEqual(self._judge("Sales Invoice", self.sales, flt(owed * 0.90, 2)).kind, "partial")
		self._settings(payment_gap_automatic=1, accepted_rebate_percent=0, accepted_rebate_cap=500)
		self.assertEqual(self._judge("Sales Invoice", self.sales, four_percent).kind, "partial")
		# a supplier is never granted a rebate by us
		self._settings(payment_gap_automatic=1, accepted_rebate_percent=5, accepted_rebate_cap=500)
		owed_purchase = self._outstanding("Purchase Invoice", self.purchase)
		self.assertEqual(self._judge("Purchase Invoice", self.purchase, flt(owed_purchase * 0.96, 2)).kind, "partial")

	def test_the_amount_to_confirm_does_not_refuse_a_rebate_it_asks_a_person_to_look_at_it(self):
		owed = self._outstanding("Sales Invoice", self.sales)
		four_percent = flt(owed * 0.96, 2)
		gap = flt(owed - four_percent, 2)
		self.assertGreater(gap, 1)
		# the percentage accepts it; the amount to confirm is below it: accepted, but not passed by itself
		self._settings(payment_gap_automatic=1, accepted_rebate_percent=5, accepted_rebate_cap=1)
		verdict = self._judge("Sales Invoice", self.sales, four_percent)
		self.assertEqual((verdict.kind, verdict.automatic, verdict.needs_confirmation), ("accepted_rebate", False, True))
		self.assertEqual(verdict.confirm_above, 1)
		self.assertIn("confirm", verdict.reason)
		# a gap of exactly that amount is passed by itself, one cent more is not
		self._settings(payment_gap_automatic=1, accepted_rebate_percent=5, accepted_rebate_cap=gap)
		self.assertTrue(self._judge("Sales Invoice", self.sales, four_percent).automatic)
		self._settings(payment_gap_automatic=1, accepted_rebate_percent=5, accepted_rebate_cap=flt(gap - 0.01, 2))
		self.assertFalse(self._judge("Sales Invoice", self.sales, four_percent).automatic)
		# no amount named (0): nothing above the small sum is passed by itself, a person confirms every rebate
		self._settings(payment_gap_automatic=1, accepted_rebate_percent=5, accepted_rebate_cap=0)
		verdict = self._judge("Sales Invoice", self.sales, four_percent)
		self.assertEqual((verdict.kind, verdict.automatic, verdict.needs_confirmation), ("accepted_rebate", False, True))
		self.assertTrue(verdict.reason)

	def test_a_small_sum_is_accepted_whatever_the_invoice_where_the_percentage_alone_refuses_it(self):
		owed = self._outstanding("Sales Invoice", self.sales)
		gap = 0.60
		paid = flt(owed - gap, 2)
		# half the gap as a percentage of the balance: the percentage door cannot let it in
		half_the_gap = flt(gap / 2 / owed * 100, 6)
		self._settings(payment_gap_automatic=1, accepted_rebate_percent=half_the_gap, accepted_rebate_cap=100)
		self.assertEqual(self._judge("Sales Invoice", self.sales, paid).kind, "partial")
		self._settings(
			payment_gap_automatic=1, accepted_rebate_floor=1.00, accepted_rebate_percent=half_the_gap, accepted_rebate_cap=100
		)
		verdict = self._judge("Sales Invoice", self.sales, paid)
		self.assertEqual((verdict.kind, verdict.automatic), ("accepted_rebate", True))

	def test_the_small_sum_stops_where_it_says_and_needs_no_percentage_nor_cap(self):
		owed = self._outstanding("Sales Invoice", self.sales)
		self._settings(payment_gap_automatic=1, accepted_rebate_floor=1.00)
		self.assertEqual(self._judge("Sales Invoice", self.sales, flt(owed - 1.00, 2)).kind, "accepted_rebate")
		self.assertEqual(self._judge("Sales Invoice", self.sales, flt(owed - 1.01, 2)).kind, "partial")

	def test_the_small_sum_is_for_a_customer_who_pays_less_never_a_supplier_or_a_surplus(self):
		self._settings(payment_gap_automatic=1, payment_gap_partial_automatic=1, accepted_rebate_floor=1.00)
		owed_purchase = self._outstanding("Purchase Invoice", self.purchase)
		self.assertEqual(self._judge("Purchase Invoice", self.purchase, flt(owed_purchase - 0.60, 2)).kind, "partial")
		verdict = self._judge("Sales Invoice", self.sales, self._outstanding("Sales Invoice", self.sales) + 0.60)
		self.assertEqual((verdict.kind, verdict.automatic), ("overpaid", False))

	def test_beyond_the_small_sum_the_percentage_alone_decides_and_the_amount_to_confirm_only_asks_for_a_look(self):
		# 3 % of the balance, a small sum of 1 franc, 100 francs above which a person confirms
		with_small_sum = frappe._dict(rebate_floor=1.0, rebate_percent=3.0, rebate_cap=100.0)
		without = frappe._dict(rebate_floor=0.0, rebate_percent=3.0, rebate_cap=100.0)
		cases = [
			# balance, gap, accepted with the small sum, accepted without it, confirmed by a person (with the small sum)
			(12, 0.45, True, False, False),  # the percentage alone (0.36) refuses a few centimes on a small invoice
			(150, 4.50, True, True, False),  # exactly 3 % of a small invoice, under the amount to confirm
			(100, 3.00, True, True, False),
			(1000, 45.00, False, False, None),  # 4.5 %: over the percentage
			(10000, 90.00, True, True, False),
			(10000, 150.00, True, True, True),  # 1.5 % of a large invoice: accepted, a person confirms it
			(36112, 150.00, True, True, True),
			(10000, 300.00, True, True, True),  # exactly 3 %
			(10000, 300.01, False, False, None),
			(100, 60.00, False, False, None),
		]
		for balance, gap, accepted, accepted_without, confirmed in cases:
			with self.subTest(balance=balance, gap=gap):
				self.assertEqual(payment_gap._within_accepted_rebate(gap, balance, with_small_sum), accepted)
				self.assertEqual(payment_gap._within_accepted_rebate(gap, balance, without), accepted_without)
				if accepted:
					self.assertEqual(payment_gap._needs_confirmation(gap, with_small_sum), confirmed)
		# the small sum is accepted without a look even when it is above the amount to confirm
		odd = frappe._dict(rebate_floor=150.0, rebate_percent=3.0, rebate_cap=100.0)
		self.assertTrue(payment_gap._within_accepted_rebate(120, 500, odd))
		self.assertFalse(payment_gap._needs_confirmation(120, odd))
		# no amount named: accepted by the percentage, confirmed by a person, the small sum excepted
		no_amount = frappe._dict(rebate_floor=1.0, rebate_percent=3.0, rebate_cap=0.0)
		self.assertTrue(payment_gap._within_accepted_rebate(300, 10000, no_amount))
		self.assertTrue(payment_gap._needs_confirmation(300, no_amount))
		self.assertFalse(payment_gap._needs_confirmation(0.80, no_amount))

	def test_a_partial_payment_is_validated_by_itself_only_when_the_invoice_is_certain(self):
		self._settings(payment_gap_automatic=1, payment_gap_partial_automatic=1)
		half = flt(self._outstanding("Sales Invoice", self.sales) / 2, 2)
		scor = frappe.db.get_value("Sales Invoice", self.sales, "scor_reference")
		sure = self._judge("Sales Invoice", self.sales, half, reference=scor)
		self.assertEqual((sure.kind, sure.sure, sure.automatic), ("partial", True, True))
		# the name of the invoice in the text of the line is not a certainty
		by_name = self._judge("Sales Invoice", self.sales, half, reference=f"Payment {self.sales}")
		self.assertEqual((by_name.sure, by_name.automatic), (False, False))
		# a person's switch left off
		self._settings(payment_gap_automatic=1, payment_gap_partial_automatic=0)
		self.assertFalse(self._judge("Sales Invoice", self.sales, half, reference=scor).automatic)

	def test_the_qr_reference_of_neoffice_is_as_certain_as_the_creditor_reference(self):
		# neoffice_theme writes qr_ref (the QR reference of the slips it prints) and leaves esr_reference empty
		if not frappe.db.has_column("Sales Invoice", "qr_ref"):
			self.skipTest("this site has no qr_ref on its sales invoices (neoffice_theme is not installed)")
		qr_ref = frappe.db.get_value("Sales Invoice", self.sales, "qr_ref")
		if not qr_ref:
			self.skipTest("the invoice of the test has no qr_ref")
		self._settings(payment_gap_automatic=1, payment_gap_partial_automatic=1)
		half = flt(self._outstanding("Sales Invoice", self.sales) / 2, 2)
		sure = self._judge("Sales Invoice", self.sales, half, reference=qr_ref)
		self.assertEqual((sure.kind, sure.sure, sure.automatic), ("partial", True, True))

	def test_the_early_discount_of_the_terms_is_recognised_inside_its_window(self):
		invoice = self._with_a_discount(self.purchase, percent=3, days=10)
		owed = self._outstanding("Purchase Invoice", invoice)
		net = flt(owed * 0.97, 2)
		self._settings(payment_gap_automatic=1)
		no_account = self._judge("Purchase Invoice", invoice, net)
		self.assertEqual((no_account.kind, no_account.automatic), ("early_discount", False))
		frappe.db.set_value("Company", COMPANY, "default_discount_account", GAP_ACCOUNT)
		frappe.clear_document_cache("Company", COMPANY)
		verdict = self._judge("Purchase Invoice", invoice, net)
		self.assertEqual((verdict.kind, verdict.automatic), ("early_discount", True))
		self.assertAlmostEqual(verdict.discount, flt(owed - net, 2), places=2)
		# the same sum a day after the window is a partial payment
		late = payment_gap.judge("Purchase Invoice", invoice, net, add_days(nowdate(), 30))
		self.assertEqual(late.kind, "partial")

	def _with_a_discount(self, name, percent, days):
		"""The invoice, with a payment term that grants `percent` % within `days` days (in the test's transaction)."""
		if not _grant_a_discount(name, percent, days):
			self.skipTest("the invoice has no payment schedule")
		return name

	# -- the entry --------------------------------------------------------------------------------------------------

	def _book(self, doctype, name, amount, reference="REF-1"):
		verdict = payment_gap.judge(doctype, name, amount, nowdate(), reference)
		entry = payment_gap.book(verdict, doctype, name, LEDGER, nowdate(), reference, "gap test")
		return frappe.get_doc("Payment Entry", entry), verdict

	def test_a_rounding_on_a_sale_settles_the_invoice_with_the_gap_as_a_deduction(self):  # role-check: ok the import runs as the system
		self._settings(payment_gap_automatic=1)
		owed = self._outstanding("Sales Invoice", self.sales)
		entry, verdict = self._book("Sales Invoice", self.sales, owed - 0.03)
		self.assertEqual(flt(entry.paid_amount), flt(owed - 0.03, 2))
		self.assertEqual(self._outstanding("Sales Invoice", self.sales), 0)
		self.assertEqual([(d.account, flt(d.amount, 2)) for d in entry.deductions], [(GAP_ACCOUNT, 0.03)])

	def test_a_rounding_on_a_sale_paid_a_little_too_much_is_a_negative_deduction(self):  # role-check: ok the import runs as the system
		self._settings(payment_gap_automatic=1)
		owed = self._outstanding("Sales Invoice", self.sales)
		entry, _verdict = self._book("Sales Invoice", self.sales, owed + 0.04)
		self.assertEqual(self._outstanding("Sales Invoice", self.sales), 0)
		self.assertEqual([flt(d.amount, 2) for d in entry.deductions], [-0.04])

	def test_a_rounding_on_a_purchase_settles_the_invoice_too(self):  # role-check: ok the import runs as the system
		self._settings(payment_gap_automatic=1)
		owed = self._outstanding("Purchase Invoice", self.purchase)
		entry, _verdict = self._book("Purchase Invoice", self.purchase, owed - 0.03)
		self.assertEqual(entry.payment_type, "Pay")
		self.assertEqual(flt(entry.paid_amount), flt(owed - 0.03, 2))
		self.assertEqual(self._outstanding("Purchase Invoice", self.purchase), 0)
		self.assertEqual([flt(d.amount, 2) for d in entry.deductions], [-0.03])
		# the gap of a purchase goes to the expense account, never to the income account of the sales
		self.assertEqual([d.account for d in entry.deductions], [self.expense])

	def test_a_purchase_without_a_gap_account_of_its_own_is_not_passed_to_the_account_of_the_sales(self):  # role-check: ok the import runs as the system, and here it books nothing
		self._settings(payment_gap_automatic=1, payment_gap_account_purchases=None)
		owed = self._outstanding("Purchase Invoice", self.purchase)
		verdict = self._judge("Purchase Invoice", self.purchase, owed - 0.03)
		self.assertEqual((verdict.kind, verdict.automatic), ("rounding", False))
		self.assertIn("purchases", verdict.reason)
		# a sale is untouched by that: its own account is there
		self.assertTrue(self._judge("Sales Invoice", self.sales, self._outstanding("Sales Invoice", self.sales) - 0.03).automatic)
		# a person who looks at it is told what is missing, and passes it on the account they choose
		self.assertIn("purchases", payment_gap.account_problem(verdict))
		self.assertEqual(payment_gap.account_problem(verdict, self.expense), "")
		name = payment_gap.book(
			verdict, "Purchase Invoice", self.purchase, LEDGER, nowdate(), "REF-1", "gap test", by_person=True, account=self.expense
		)
		self.assertEqual([d.account for d in frappe.get_doc("Payment Entry", name).deductions], [self.expense])

	def test_an_accepted_rebate_settles_the_invoice_and_cuts_the_vat_from_the_account(self):  # role-check: ok the import runs as the system
		self._settings(payment_gap_automatic=1, accepted_rebate_percent=5, accepted_rebate_cap=500)
		owed = self._outstanding("Sales Invoice", self.sales)
		paid = flt(owed * 0.96, 2)
		entry, verdict = self._book("Sales Invoice", self.sales, paid)
		self.assertEqual(verdict.kind, "accepted_rebate")
		self.assertEqual(flt(entry.paid_amount), paid)
		self.assertEqual(self._outstanding("Sales Invoice", self.sales), 0)
		# the net of the gap and its VAT make the whole gap
		self.assertAlmostEqual(sum(flt(d.amount) for d in entry.deductions), flt(owed - paid, 2), places=2)
		self.assertEqual(entry.deductions[0].account, GAP_ACCOUNT)

	def test_a_rebate_above_the_amount_to_confirm_is_not_booked_by_the_import_but_a_person_books_it(self):  # role-check: ok the import runs as the system
		self._settings(payment_gap_automatic=1, accepted_rebate_percent=5, accepted_rebate_cap=1)
		owed = self._outstanding("Sales Invoice", self.sales)
		paid = flt(owed * 0.96, 2)
		verdict = payment_gap.judge("Sales Invoice", self.sales, paid, nowdate(), "REF-1")
		self.assertEqual((verdict.kind, verdict.automatic), ("accepted_rebate", False))
		with self.assertRaises(frappe.ValidationError):
			payment_gap.book(verdict, "Sales Invoice", self.sales, LEDGER, nowdate(), "REF-1", "gap test")
		self.assertEqual(self._outstanding("Sales Invoice", self.sales), owed)
		name = payment_gap.book(verdict, "Sales Invoice", self.sales, LEDGER, nowdate(), "REF-1", "gap test", by_person=True)
		entry = frappe.get_doc("Payment Entry", name)
		self.assertEqual(flt(entry.paid_amount), paid)
		self.assertEqual(self._outstanding("Sales Invoice", self.sales), 0)
		self.assertAlmostEqual(sum(flt(d.amount) for d in entry.deductions), flt(owed - paid, 2), places=2)

	def test_a_partial_payment_is_recorded_for_what_came_in_and_the_rest_stays_open(self):  # role-check: ok the import runs as the system
		self._settings(payment_gap_automatic=1, payment_gap_partial_automatic=1)
		owed = self._outstanding("Sales Invoice", self.sales)
		half = flt(owed / 2, 2)
		scor = frappe.db.get_value("Sales Invoice", self.sales, "scor_reference")
		entry, verdict = self._book("Sales Invoice", self.sales, half, reference=scor)
		self.assertEqual(verdict.kind, "partial")
		self.assertEqual(flt(entry.paid_amount), half)
		self.assertEqual(self._outstanding("Sales Invoice", self.sales), flt(owed - half, 2))
		self.assertEqual(len(entry.deductions), 0)

	def test_the_early_discount_is_taken_once_and_the_entry_pays_what_the_bank_moved(self):  # role-check: ok the import runs as the system
		invoice = self._with_a_discount(self.purchase, percent=3, days=10)
		frappe.db.set_value("Company", COMPANY, "default_discount_account", GAP_ACCOUNT)
		frappe.clear_document_cache("Company", COMPANY)
		self._settings(payment_gap_automatic=1)
		owed = self._outstanding("Purchase Invoice", invoice)
		net = flt(owed * 0.97, 2)
		entry, verdict = self._book("Purchase Invoice", invoice, net)
		self.assertEqual(verdict.kind, "early_discount")
		# ERPNext keeps four decimals on the entry; the ledger posts the cent
		self.assertAlmostEqual(flt(entry.paid_amount), net, delta=0.01)
		self.assertEqual(self._outstanding("Purchase Invoice", invoice), 0)
		self.assertEqual([d.account for d in entry.deductions], [GAP_ACCOUNT])

	# -- a discount still open that the money did not take ------------------------------------------------------------

	def _paid_within_the_discount_days(self, doctype, extra, **choice):
		"""The accountant passes a line that moved `extra` more than the invoice owes while its terms still grant 2 %: what the
		payment carries and what the invoice still owes, undone afterwards."""
		invoice, discount_account = (
			(self.sales, self.expense) if doctype == "Sales Invoice" else (self.purchase, GAP_ACCOUNT)
		)
		frappe.db.savepoint("one_payment")
		try:
			self._with_a_discount(invoice, percent=2, days=10)
			# an account of its own: a discount taken is told from a gap
			frappe.db.set_value("Company", COMPANY, "default_discount_account", discount_account)
			frappe.clear_document_cache("Company", COMPANY)
			verdict = self._judge(doctype, invoice, self._outstanding(doctype, invoice) + extra)
			with as_role("accountant"):
				name = payment_gap.book(
					verdict, doctype, invoice, LEDGER, nowdate(), "REF-1", "gap test", by_person=True, **choice
				)
			entry = frappe.get_doc("Payment Entry", name)
			return frappe._dict(
				kind=verdict.kind,
				passed=flt(sum(abs(flt(row.amount)) for row in entry.deductions if row.account != discount_account), 2),
				discount=flt(sum(abs(flt(row.amount)) for row in entry.deductions if row.account == discount_account), 2),
				left_on_the_payment=flt(entry.unallocated_amount, 2),
				left_on_the_invoice=self._outstanding(doctype, invoice),
			)
		finally:
			frappe.db.rollback(save_point="one_payment")

	def test_a_few_centimes_within_the_discount_days_are_a_rounding_and_no_discount(self):
		# ERPNext takes an early payment discount by itself on the date it is given: 99.98 received on 100 was booked with a
		# discount of 2 beside the 0.02, and 2 stayed open on the payment (2026-12-25)
		for doctype, extra in (("Sales Invoice", -0.02), ("Sales Invoice", 0.02), ("Purchase Invoice", -0.02)):
			with self.subTest(doctype, extra=extra):
				paid = self._paid_within_the_discount_days(doctype, extra)
				self.assertEqual((paid.kind, paid.passed, paid.discount), ("rounding", 0.02, 0))
				self.assertEqual((paid.left_on_the_payment, paid.left_on_the_invoice), (0, 0))

	def test_a_surplus_kept_within_the_discount_days_is_the_surplus_alone(self):
		paid = self._paid_within_the_discount_days("Sales Invoice", 5)
		self.assertEqual((paid.kind, paid.passed, paid.discount), ("overpaid", 0, 0))
		self.assertEqual((paid.left_on_the_payment, paid.left_on_the_invoice), (5, 0))

	def test_a_balance_settled_within_the_discount_days_is_the_balance_alone(self):
		self._settings(accepted_rebate_percent=5, accepted_rebate_cap=500)
		owed = self._outstanding("Sales Invoice", self.sales)
		for share, choice in ((0.10, {"settle_in_full": True}), (0.10, {"deduct_from_sales": True}), (0.04, {})):
			with self.subTest(share=share, **choice):
				gap = flt(owed * share, 2)
				paid = self._paid_within_the_discount_days("Sales Invoice", -gap, **choice)
				self.assertEqual((paid.passed, paid.discount), (gap, 0))
				self.assertEqual((paid.left_on_the_payment, paid.left_on_the_invoice), (0, 0))

	# -- a supplier invoice that a person put on hold -----------------------------------------------------------------

	def _hold_the_purchase(self, until=None):
		frappe.get_doc("Purchase Invoice", self.purchase).block_invoice("waiting for a credit note", until)

	def test_a_supplier_invoice_on_hold_is_never_passed_by_itself_and_says_why(self):
		self._settings(payment_gap_automatic=1)
		owed = self._outstanding("Purchase Invoice", self.purchase)
		for until in (None, add_days(nowdate(), 30)):
			self._hold_the_purchase(until)
			for amount, kind in ((owed, "exact"), (owed - 0.03, "rounding")):
				with self.subTest(until=until, kind=kind):
					verdict = self._judge("Purchase Invoice", self.purchase, amount)
					self.assertEqual((verdict.kind, verdict.automatic), (kind, False))
					self.assertIn(self.purchase, verdict.reason)
		# the day it was held until has come: an invoice like another
		frappe.db.set_value("Purchase Invoice", self.purchase, "release_date", nowdate())
		self.assertTrue(self._judge("Purchase Invoice", self.purchase, owed - 0.03).automatic)

	def test_nothing_is_booked_on_a_supplier_invoice_on_hold(self):
		# ERPNext leaves it off the payment: the money was an advance on no invoice and the invoice stayed due (2026-12-25)
		self._hold_the_purchase()
		owed = self._outstanding("Purchase Invoice", self.purchase)
		payments = frappe.db.count("Payment Entry")
		for amount in (owed, owed - 0.02, flt(owed / 2, 2)):
			with self.subTest(amount=amount):
				verdict = self._judge("Purchase Invoice", self.purchase, amount)
				with as_role("accountant"), self.assertRaises(frappe.ValidationError) as refused:
					payment_gap.book(
						verdict, "Purchase Invoice", self.purchase, LEDGER, nowdate(), "REF-1", "gap test", by_person=True
					)
				self.assertIn(self.purchase, str(refused.exception))
		self.assertEqual(frappe.db.count("Payment Entry"), payments)
		self.assertEqual(self._outstanding("Purchase Invoice", self.purchase), owed)

	def _said_of_the_hold(self, invoice):
		lang, frappe.local.lang = frappe.local.lang, "en"
		try:
			return payment_gap.hold_problem(invoice)
		finally:
			frappe.local.lang = lang

	def test_an_invoice_on_hold_says_the_reason_that_was_given(self):
		# whoever reads « on hold » in front of the bank line decides on the reason: a credit note that is awaited, broken goods
		invoice = frappe.get_doc("Purchase Invoice", self.purchase)
		for given, said in (
			("waiting for a credit note.", "« waiting for a credit note »"),
			("two pieces <b>broken</b>", "« two pieces broken »"),
			("<img src=x onerror=alert(1) ", "« img src=x onerror=alert(1) »"),
			("", ""),
		):
			with self.subTest(given=given):
				invoice.block_invoice(given)
				sentence = self._said_of_the_hold(invoice)
				self.assertIn(said, sentence)
				self.assertEqual("(" in sentence.split(":")[0], bool(given))
				# a refusal is shown as HTML
				self.assertNotIn("<", sentence)
				# the entry that releases it is in another menu in each mode of the desk: both are named
				self.assertIn("« Unblock Invoice »", sentence)
				self.assertIn("« ··· » in Simple mode", sentence)
				self.assertIn("« Create » in Advanced mode", sentence)

	def test_an_invoice_held_by_its_control_is_sent_to_its_decision(self):
		# the control of what was ordered, received and invoiced (neoffice_theme, logistics/invoice_match.py) holds the payment of
		# an invoice with a gap: « Unblock Invoice » would pay it past its control. Its field is not on every site, the document
		# carries it here
		invoice = frappe.get_doc("Purchase Invoice", self.purchase)
		invoice.block_invoice("Held by the control: 2 pieces not received")
		invoice.neo_held_by_match = 1
		sentence = self._said_of_the_hold(invoice)
		self.assertIn(self.purchase, sentence)
		self.assertIn("« Control »", sentence)
		self.assertNotIn("Unblock Invoice", sentence)

	def test_a_payment_that_leaves_its_invoice_off_is_not_booked_whatever_the_reason(self):
		# ERPNext has reasons of its own to leave an invoice off a payment, without refusing it: here the hold, as if nobody had
		# foreseen it
		self._hold_the_purchase()
		owed = self._outstanding("Purchase Invoice", self.purchase)
		payments = frappe.db.count("Payment Entry")
		for amount in (owed, owed - 0.02):
			with self.subTest(amount=amount), patch.object(payment_gap, "hold_problem", return_value=""):
				verdict = self._judge("Purchase Invoice", self.purchase, amount)
				with as_role("accountant"), self.assertRaises(frappe.ValidationError):
					payment_gap.book(
						verdict, "Purchase Invoice", self.purchase, LEDGER, nowdate(), "REF-1", "gap test", by_person=True
					)
		self.assertEqual(frappe.db.count("Payment Entry"), payments)

	def test_what_is_not_automatic_is_not_booked(self):  # role-check: ok the import runs as the system, and here it books nothing
		owed = self._outstanding("Sales Invoice", self.sales)
		with self.assertRaises(frappe.ValidationError):
			self._book("Sales Invoice", self.sales, owed - 0.03)  # nothing switched on
		self._settings(payment_gap_automatic=1)
		with self.assertRaises(frappe.ValidationError):
			self._book("Sales Invoice", self.sales, owed + 9.25)  # overpaid

	# -- a surplus that a person decides ----------------------------------------------------------------------------

	def _decided(self, doctype, name, amount, **options):
		"""What the card does once a person chose: the entry of an overpaid line, booked with by_person."""
		verdict = payment_gap.judge(doctype, name, amount, nowdate(), "REF-1")
		entry = payment_gap.book(verdict, doctype, name, LEDGER, nowdate(), "REF-1", "gap test", by_person=True, **options)
		return frappe.get_doc("Payment Entry", entry), verdict

	def test_a_person_can_keep_a_surplus_as_an_amount_left_open_on_the_payment(self):  # role-check: ok the book function is the system's, the rights of the person are tested in test_gap_decision
		owed = self._outstanding("Sales Invoice", self.sales)
		entry, verdict = self._decided("Sales Invoice", self.sales, owed + 9.25)
		self.assertEqual(verdict.kind, "overpaid")
		# the whole payment is booked, the invoice is settled, and the surplus stays on the payment for a next invoice
		self.assertEqual(flt(entry.paid_amount, 2), flt(owed + 9.25, 2))
		self.assertEqual(flt(entry.unallocated_amount, 2), 9.25)
		self.assertEqual(len(entry.deductions), 0)
		self.assertEqual(self._outstanding("Sales Invoice", self.sales), 0)
		self.assertEqual(entry.docstatus, 1)

	def test_a_person_can_pass_a_surplus_as_a_difference_on_an_account(self):  # role-check: ok the book function is the system's, the rights of the person are tested in test_gap_decision
		owed = self._outstanding("Sales Invoice", self.sales)
		entry, _verdict = self._decided("Sales Invoice", self.sales, owed + 9.25, settle_in_full=True)
		# like the fee of a dunning: a negative deduction, with no VAT cut from it
		self.assertEqual([(d.account, flt(d.amount, 2)) for d in entry.deductions], [(GAP_ACCOUNT, -9.25)])
		self.assertEqual(flt(entry.unallocated_amount, 2), 0)
		self.assertEqual(flt(entry.paid_amount, 2), flt(owed + 9.25, 2))
		self.assertEqual(self._outstanding("Sales Invoice", self.sales), 0)

	def test_a_surplus_passed_as_a_difference_needs_an_account(self):  # role-check: ok the book function is the system's, the rights of the person are tested in test_gap_decision
		self._settings(payment_gap_account=None)
		owed = self._outstanding("Sales Invoice", self.sales)
		with self.assertRaises(frappe.ValidationError):
			self._decided("Sales Invoice", self.sales, owed + 9.25, settle_in_full=True)
		# keeping it needs none
		entry, _verdict = self._decided("Sales Invoice", self.sales, owed + 9.25)
		self.assertEqual(flt(entry.unallocated_amount, 2), 9.25)

	def test_a_surplus_paid_to_a_supplier_is_kept_or_passed_the_same_way(self):  # role-check: ok the book function is the system's, the rights of the person are tested in test_gap_decision
		owed = self._outstanding("Purchase Invoice", self.purchase)
		kept, _verdict = self._decided("Purchase Invoice", self.purchase, owed + 9.25)
		self.assertEqual((flt(kept.unallocated_amount, 2), len(kept.deductions)), (9.25, 0))
		self.assertEqual(self._outstanding("Purchase Invoice", self.purchase), 0)

	def test_a_surplus_paid_to_a_supplier_can_be_passed_on_the_expense_account(self):  # role-check: ok the book function is the system's, the rights of the person are tested in test_gap_decision
		owed = self._outstanding("Purchase Invoice", self.purchase)
		entry, _verdict = self._decided("Purchase Invoice", self.purchase, owed + 9.25, settle_in_full=True)
		self.assertEqual([(d.account, abs(flt(d.amount, 2))) for d in entry.deductions], [(self.expense, 9.25)])
		self.assertEqual((flt(entry.unallocated_amount, 2), entry.docstatus), (0, 1))
		self.assertEqual(self._outstanding("Purchase Invoice", self.purchase), 0)

	# -- the balance of a sale taken off the turnover ---------------------------------------------------------------

	def _taken_off(self, share=0.2, **options):
		"""What the card does once a person chose « deduct it from the turnover » for a short payment of the sale."""
		owed = self._outstanding("Sales Invoice", self.sales)
		part = flt(owed * (1 - share), 2)
		verdict = payment_gap.judge("Sales Invoice", self.sales, part, nowdate(), "REF-1")
		entry = payment_gap.book(
			verdict, "Sales Invoice", self.sales, LEDGER, nowdate(), "REF-1", "gap test", by_person=True, deduct_from_sales=True, **options
		)
		return frappe.get_doc("Payment Entry", entry), verdict, frappe.get_doc("Sales Invoice", self.sales)

	def test_the_balance_of_a_sale_can_be_taken_off_the_turnover_on_the_accounts_of_the_invoice(self):  # role-check: ok the book function is the system's, the rights of the person are tested in test_gap_decision
		entry, verdict, invoice = self._taken_off()
		self.assertEqual(verdict.kind, "partial")
		incomes = {item.income_account for item in invoice.items}
		taxes = {tax.account_head for tax in invoice.taxes if flt(tax.tax_amount)}
		accounts = {row.account for row in entry.deductions}
		# a debit on the sales account of the invoice and on its VAT account, nothing on the gap account
		self.assertTrue(incomes & accounts)
		self.assertTrue(accounts <= incomes | taxes)
		self.assertNotIn(GAP_ACCOUNT, accounts - incomes)
		# the rows add up to the balance to the cent, the invoice is settled, the payment is booked as it came in
		self.assertAlmostEqual(sum(flt(row.amount) for row in entry.deductions), verdict.gap, places=2)
		self.assertEqual(self._outstanding("Sales Invoice", self.sales), 0)
		self.assertEqual(flt(entry.paid_amount, 2), flt(verdict.amount, 2))
		self.assertEqual((entry.docstatus, flt(entry.unallocated_amount, 2)), (1, 0))

	def test_the_vat_taken_off_is_the_share_of_the_vat_the_invoice_charged(self):  # role-check: ok the book function is the system's, the rights of the person are tested in test_gap_decision
		entry, verdict, invoice = self._taken_off(share=0.25)
		charged = sum(flt(tax.tax_amount) for tax in invoice.taxes)
		taxes = {tax.account_head for tax in invoice.taxes}
		taken = sum(flt(row.amount) for row in entry.deductions if row.account in taxes)
		self.assertAlmostEqual(taken, charged * verdict.gap / flt(invoice.grand_total), delta=0.02)

	def test_the_rows_of_a_deduction_from_the_sales_add_up_to_the_balance_to_the_cent(self):
		invoice = frappe.get_doc("Sales Invoice", self.sales)
		for gap in (0.07, 33.33, flt(invoice.grand_total / 3, 2), flt(invoice.grand_total, 2)):
			rows = payment_gap.sales_deduction_rows(invoice, gap)
			self.assertAlmostEqual(sum(flt(row["amount"]) for row in rows), gap, places=2, msg=gap)

	def test_a_purchase_cannot_be_taken_off_the_turnover(self):  # role-check: ok the book function is the system's, the rights of the person are tested in test_gap_decision
		owed = self._outstanding("Purchase Invoice", self.purchase)
		verdict = payment_gap.judge("Purchase Invoice", self.purchase, flt(owed / 2, 2), nowdate(), "REF-1")
		with self.assertRaises(frappe.ValidationError):
			payment_gap.book(
				verdict, "Purchase Invoice", self.purchase, LEDGER, nowdate(), "REF-1", "gap test", by_person=True, deduct_from_sales=True
			)

	def test_a_sale_in_another_currency_cannot_be_taken_off_the_turnover(self):  # role-check: ok the book function is the system's, the rights of the person are tested in test_gap_decision
		frappe.db.set_value("Company", COMPANY, "default_currency", "EUR")
		frappe.clear_document_cache("Company", COMPANY)
		owed = self._outstanding("Sales Invoice", self.sales)
		verdict = payment_gap.judge("Sales Invoice", self.sales, flt(owed / 2, 2), nowdate(), "REF-1")
		with self.assertRaises(frappe.ValidationError):
			payment_gap.book(
				verdict, "Sales Invoice", self.sales, LEDGER, nowdate(), "REF-1", "gap test", by_person=True, deduct_from_sales=True
			)

	# -- a surplus that is the fee of a dunning ---------------------------------------------------------------------

	def _a_dunning_on_the_sale(self, fee: float = 20.0):
		return _a_dunning_on(self.sales, fee)

	def test_a_surplus_that_is_the_fee_of_a_dunning_is_that_fee(self):
		dunning = self._a_dunning_on_the_sale(fee=20)
		owed = self._outstanding("Sales Invoice", self.sales)
		verdict = self._judge("Sales Invoice", self.sales, owed + 20)
		self.assertEqual(verdict.kind, "dunning_fee")
		self.assertEqual([charge.name for charge in verdict.dunnings], [dunning.name])
		self.assertAlmostEqual(verdict.gap, -20, places=2)

	def test_a_surplus_that_is_not_what_a_dunning_asks_stays_an_overpayment(self):
		self._a_dunning_on_the_sale(fee=20)
		owed = self._outstanding("Sales Invoice", self.sales)
		for surplus in (7, 19.5, 20.5, 40):
			self.assertEqual(self._judge("Sales Invoice", self.sales, owed + surplus).kind, "overpaid", surplus)

	def test_the_fee_of_a_dunning_is_booked_on_its_own_account_and_resolves_it(self):  # role-check: ok the import runs as the system
		self._settings(payment_gap_automatic=1)
		dunning = self._a_dunning_on_the_sale(fee=20)
		owed = self._outstanding("Sales Invoice", self.sales)
		scor = frappe.db.get_value("Sales Invoice", self.sales, "scor_reference")
		entry, verdict = self._book("Sales Invoice", self.sales, owed + 20, reference=scor)
		self.assertTrue(verdict.automatic)
		self.assertEqual(self._outstanding("Sales Invoice", self.sales), 0)
		income_account = frappe.get_cached_value("Company", COMPANY, "default_income_account")
		self.assertNotEqual(income_account, GAP_ACCOUNT)
		# the account and the link of the dunning, a negative deduction, and no VAT line
		self.assertEqual(
			[(d.account, flt(d.amount, 2), d.dunning) for d in entry.deductions],
			[(income_account, -20.0, dunning.name)],
		)
		# what makes ERPNext resolve it: a dunning whose fee is paid with its invoice
		self.assertEqual(frappe.db.get_value("Dunning", dunning.name, "status"), "Resolved")

	def test_a_fee_waits_for_a_person_without_a_certain_invoice_or_an_account_on_the_dunning(self):  # role-check: ok the import runs as the system, and here it books nothing
		self._settings(payment_gap_automatic=1)
		dunning = self._a_dunning_on_the_sale(fee=20)
		owed = self._outstanding("Sales Invoice", self.sales)
		scor = frappe.db.get_value("Sales Invoice", self.sales, "scor_reference")
		# the name of the invoice in the text of the line: the sum is the only evidence that the surplus is the fee
		by_name = self._judge("Sales Invoice", self.sales, owed + 20, reference=f"Payment {self.sales}")
		self.assertEqual((by_name.kind, by_name.automatic), ("dunning_fee", False))
		# a dunning raised before its type had an account has none: it is said where to set it, and nobody can book it
		frappe.db.set_value("Dunning", dunning.name, "income_account", None)
		verdict = self._judge("Sales Invoice", self.sales, owed + 20, reference=scor)
		self.assertEqual((verdict.kind, verdict.automatic), ("dunning_fee", False))
		self.assertIn(dunning.name, verdict.reason)
		self.assertIn(dunning.name, payment_gap.account_problem(verdict))
		with self.assertRaises(frappe.ValidationError):
			payment_gap.book(verdict, "Sales Invoice", self.sales, LEDGER, nowdate(), scor, "gap test", by_person=True)


QR_REF = "210000000003139471430009017"
OLD_REF = "000000000000000099900000714"
SCOR_REF = "RF18539007547034"


def _sales(**fields):
	return frappe._dict(doctype="Sales Invoice", name="SINV-ZZ-1", **fields)


class TestSureReference(unittest.TestCase):
	"""A payment is « sure » when the reference it carries is one of the sales invoice's own: one of its fields (esr_reference,
	scor_reference, qr_ref) or the reference it had in the billing program it was taken over from. Played on invoices made
	up in memory, so that it runs on a site that has neither erpnextswiss, neoffice_theme nor neoffice_archive."""

	def test_the_qr_reference_neoffice_wrote_is_the_invoices_own_whatever_its_spaces(self):
		invoice = _sales(qr_ref=QR_REF, esr_reference=None, scor_reference=None)
		self.assertTrue(payment_gap._is_sure(invoice, QR_REF))
		self.assertTrue(payment_gap._is_sure(invoice, "21 00000 00003 13947 14300 09017"))

	def test_the_creditor_reference_and_the_qr_reference_of_erpnextswiss_still_are(self):
		invoice = _sales(scor_reference=SCOR_REF, esr_reference="1 2345 6789 0123")
		self.assertTrue(payment_gap._is_sure(invoice, "rf18 5390 0754 7034"))
		self.assertTrue(payment_gap._is_sure(invoice, "1234567890123"))

	def test_the_reference_the_invoice_had_before_a_takeover_is_its_own(self):
		invoice = _sales(
			qr_ref=QR_REF,
			original_references=[frappe._dict(payment_reference=""), frappe._dict(payment_reference=OLD_REF)],
		)
		self.assertTrue(payment_gap._is_sure(invoice, OLD_REF))
		self.assertTrue(payment_gap._is_sure(invoice, "00 00000 00000 00009 99000 00714"))
		# and the reference Neoffice gave it afterwards, which is the one of its new slips
		self.assertTrue(payment_gap._is_sure(invoice, QR_REF))

	def test_a_reference_that_is_not_the_invoices_is_not_sure(self):
		invoice = _sales(qr_ref=QR_REF, original_references=[frappe._dict(payment_reference=OLD_REF)])
		for reference in ("210000000003139471430009018", "RF18539007547034", "Payment SINV-ZZ-1", "", None):
			with self.subTest(reference=reference):
				self.assertFalse(payment_gap._is_sure(invoice, reference))

	def test_an_invoice_that_has_no_reference_is_never_sure_not_even_of_an_empty_one(self):
		for invoice in (_sales(), _sales(qr_ref="", scor_reference=None, original_references=[frappe._dict(payment_reference=None)])):
			with self.subTest(invoice=invoice):
				self.assertFalse(payment_gap._is_sure(invoice, ""))
				self.assertFalse(payment_gap._is_sure(invoice, None))
				self.assertFalse(payment_gap._is_sure(invoice, QR_REF))

	def test_a_purchase_invoice_is_sure_only_as_a_line_of_a_payment_run(self):
		self.assertTrue(payment_gap._is_sure(frappe._dict(doctype="Purchase Invoice", is_proposed=1), "anything"))
		self.assertFalse(payment_gap._is_sure(frappe._dict(doctype="Purchase Invoice", is_proposed=0, qr_ref=QR_REF), QR_REF))
