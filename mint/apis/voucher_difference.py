# //// Neoffice — added file (no upstream equivalent).
# ////
# //// A BANK LINE MATCHED WITH A PAYMENT THAT SAYS MORE THAN THE BANK MOVED.
# ////
# //// ERPNext and upstream Mint match a line with any voucher of the account and allocate the smaller of the two sums: a line
# //// of 160 matched with a payment of 6,900 was closed in one click, 6,740 stayed open on the payment, and nothing said so
# //// (asked on 2026-12-23, after a line was closed on the payment of another customer). A payment that is SMALLER than the
# //// line still goes through as it did: one transfer may pay several vouchers, and the rest of the line stays to be matched.
# //// A payment that is LARGER is matched only once a person has said what becomes of the difference:
# ////   awaiting  the rest goes through another transfer: the line is matched for its own sum, the rest stays open on the
# ////             payment, and both documents say who decided it
# ////   booked    the rest will never come (a fee kept by a bank, a small loss): the payment is made again for what the bank
# ////             moved, with the difference as a deduction on the account the person chose, its VAT cut as the rule of the
# ////             account says, exactly as the decider of the gaps does for an invoice (payment_gap.py). What the payment
# ////             settled stays settled.
# //// Facts only: sums, accounts and what is already matched. Whether it is the right payment is for the person, who is shown
# //// the two sums, the two dates and the two names side by side.

import frappe
from frappe import _
from frappe.utils import flt, fmt_money

from mint.apis import payment_gap

# a difference under half a cent is none
CENT = 0.005
AWAITING, BOOKED = "awaiting", "booked"


def _ledger_of(transaction) -> str:
	return frappe.get_cached_value("Bank Account", transaction.bank_account, "account")


def open_amounts(transaction, vouchers: list[dict]) -> list[float]:
	"""What each voucher still has to match on the ledger account of the line: its bank entries less what other lines took."""
	from erpnext.accounts.doctype.bank_transaction.bank_transaction import (
		get_related_bank_gl_entries,
		get_total_allocated_amount,
	)

	keys = [(v["payment_doctype"], v["payment_name"]) for v in vouchers]
	booked = get_related_bank_gl_entries(keys)
	taken = get_total_allocated_amount(keys)
	ledger = _ledger_of(transaction)
	amounts = []
	for doctype, name in keys:
		if doctype == "Bank Transaction":
			# a refund that answers another line: what that line still has open
			amounts.append(abs(flt(frappe.db.get_value(doctype, name, "unallocated_amount"), 2)))
			continue
		whole = flt((booked.get((doctype, name)) or {}).get(ledger))
		already = flt(((taken.get((doctype, name)) or {}).get(ledger) or {}).get("total"))
		amounts.append(flt(whole - already, 2))
	return amounts


def excess(transaction, vouchers: list[dict]) -> float:
	"""By how much the vouchers exceed what the line still has to match (0 when they do not)."""
	over = flt(sum(open_amounts(transaction, vouchers)) - flt(transaction.unallocated_amount), 2)
	return over if over > CENT else 0.0


def _money(amount, transaction) -> str:
	return fmt_money(amount, currency=transaction.currency)


def booking_problem(transaction, doctype: str, name: str, still_open: float) -> str:
	"""Why the difference cannot be booked by making the payment again, or an empty string."""
	if doctype != "Payment Entry":
		return _("Only the difference of a payment can be booked here. Correct this entry itself, then match it.")
	pe = frappe.db.get_value(
		"Payment Entry",
		name,
		["payment_type", "paid_amount", "paid_from_account_currency", "paid_to_account_currency", "company", "docstatus"],
		as_dict=True,
	)
	company_currency = frappe.get_cached_value("Company", pe.company, "default_currency")
	if pe.docstatus != 1:
		return _("This payment is not validated.")
	if pe.payment_type not in ("Receive", "Pay"):
		return _("The difference of a transfer between two accounts is not booked here.")
	if {pe.paid_from_account_currency, pe.paid_to_account_currency, transaction.currency} != {company_currency}:
		return _("The difference of a payment in a foreign currency is not booked here.")
	if abs(flt(pe.paid_amount, 2) - still_open) > CENT:
		return _("A part of this payment is already matched with another bank line: undo that match first.")
	for right in ("cancel", "create", "submit"):
		if not frappe.has_permission("Payment Entry", right, name if right == "cancel" else None):
			return _("You may not correct a validated payment.")
	return ""


def _deduction_rows(pe, difference: float, account: str) -> list[dict]:
	"""The difference as the deductions of the payment. ERPNext wants a shortfall positive on what is received and negative on
	what is paid (see payment_gap.book). VAT is cut only when what the payment settles carries some."""
	from mint.apis.bank_reconciliation import calculate_deductions_with_vat

	invoices = [r for r in pe.references if r.reference_doctype in payment_gap.INVOICE_TYPES]
	with_vat = any(
		flt(frappe.db.get_value(r.reference_doctype, r.reference_name, "total_taxes_and_charges")) for r in invoices
	)
	row = {
		"account": account,
		"cost_center": frappe.get_cached_value("Company", pe.company, "cost_center"),
		"amount": difference if pe.payment_type == "Receive" else -difference,
		"description": _("Difference with the bank line"),
	}
	return calculate_deductions_with_vat([row], pe.company, False, not with_vat)["deductions"]


def _default_account(pe) -> str | None:
	invoice_type = "Sales Invoice" if pe.payment_type == "Receive" else "Purchase Invoice"
	return payment_gap.gap_account(payment_gap.get_settings(pe.company), invoice_type)


@frappe.whitelist()
def get_voucher_difference(
	bank_transaction: str, voucher_type: str, voucher_name: str, account: str | None = None
) -> dict:
	"""What a person is shown before a line is matched with a voucher that says more: the two sums, whose they are, and what
	booking the difference would write (nothing is written)."""
	from mint.apis import statement_follow_up as follow_up

	frappe.has_permission("Bank Transaction", "read", bank_transaction, throw=True)
	frappe.has_permission(voucher_type, "read", voucher_name, throw=True)
	transaction = frappe.get_doc("Bank Transaction", bank_transaction)
	voucher = {"payment_doctype": voucher_type, "payment_name": voucher_name}
	still_open = open_amounts(transaction, [voucher])[0]
	difference = excess(transaction, [voucher])
	line = follow_up._import_line_of(bank_transaction)
	doc = frappe.get_doc(voucher_type, voucher_name)
	problem = booking_problem(transaction, voucher_type, voucher_name, still_open)
	rows = []
	if not problem:
		account = account or _default_account(doc)
		if account and difference:
			payment_gap.check_account(doc.company, account)
			rows = [{"account": r["account"], "amount": abs(flt(r["amount"], 2))} for r in _deduction_rows(doc, difference, account)]
	return {
		"difference": difference,
		"currency": transaction.currency,
		"receiving": flt(transaction.deposit) > 0,
		"line_amount": flt(transaction.unallocated_amount, 2),
		"line_date": transaction.date,
		"line_party": (line and line.party_name) or transaction.get("bank_party_name") or transaction.party,
		"voucher_amount": still_open,
		"voucher_date": doc.get("posting_date") or doc.get("date"),
		"voucher_party": doc.get("party_name") or doc.get("party") or doc.get("pay_to_recd_from"),
		"can_book": not problem,
		"book_problem": problem,
		"account": account,
		"rows": rows,
		"bank_account": _ledger_of(transaction),
	}


def settle(transaction, vouchers: list[dict], over: float, difference: str | None, account: str | None) -> list[dict]:
	"""Called before a line is matched with a voucher that says `over` more than it: refuses until the person said what
	becomes of the difference, and does what they said. The vouchers to match."""
	if difference not in (AWAITING, BOOKED):
		frappe.throw(
			_("{0} is {1} more than the bank line: say what becomes of the difference before matching them.").format(
				", ".join(v["payment_name"] for v in vouchers), _money(over, transaction)
			),
			title=_("The amounts differ"),
		)
	if len(vouchers) != 1:
		frappe.throw(_("Match the payments one by one: together they are more than the bank line."))
	transaction.check_permission("write")
	return [_make_again(transaction, vouchers[0], over, account)] if difference == BOOKED else vouchers


def note_awaiting(transaction, voucher: dict, matched: float, over: float):
	"""Who left the rest open, on the line and on the payment that keeps it."""
	text = _("Matched for {0}. The rest of {1}, {2}, is expected through another transfer.").format(
		_money(matched, transaction), voucher["payment_name"], _money(over, transaction)
	)
	for doctype, name in (
		("Bank Transaction", transaction.name),
		(voucher["payment_doctype"], voucher["payment_name"]),
	):
		frappe.get_doc(doctype, name).add_comment("Info", text)


def _make_again(transaction, voucher: dict, over: float, account: str | None) -> dict:
	"""The payment cancelled and made again for what the bank moved, the difference as a deduction. The new voucher."""
	doctype, name = voucher["payment_doctype"], voucher["payment_name"]
	still_open = open_amounts(transaction, [voucher])[0]
	if problem := booking_problem(transaction, doctype, name, still_open):
		frappe.throw(problem)
	old = frappe.get_doc(doctype, name)
	account = account or _default_account(old)
	if not account:
		frappe.throw(_("Choose the account of the difference."))
	payment_gap.check_account(old.company, account)
	rows = _deduction_rows(old, over, account)

	# without the fields that are the old entry's own: its clearance date, its payment order, the bank movement it was prepared for
	new = frappe.copy_doc(old, ignore_no_copy=False)
	new.docstatus = 0
	if new.meta.has_field("neo_bank_transaction"):
		new.neo_bank_transaction = None
	new.amended_from = old.name
	new.paid_amount = new.received_amount = flt(old.paid_amount - over, 2)
	for row in rows:
		new.append("deductions", {k: v for k, v in row.items() if not k.startswith("_")})
	if old.custom_remarks:
		new.remarks = old.remarks
	old.cancel()
	new.insert()
	new.submit()
	new.add_comment(
		"Info",
		_("Made again from {0} for what the bank moved: the difference of {1} is booked on {2}.").format(
			old.name, _money(over, transaction), account
		),
	)
	return {"payment_doctype": doctype, "payment_name": new.name, "amount": new.paid_amount}
