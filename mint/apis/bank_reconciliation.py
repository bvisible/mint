import frappe
from frappe import _
# //// Neoffice — added (4713d8c). preview_bank_entry_with_vat below coerces every debit and
# //// credit through flt: the SPA posts amounts as strings and a bare sum() of them silently
# //// concatenated. Upstream imports no flt here.
from frappe.utils import flt
# //// Neoffice — added: fmt_money says the difference of a draft entry (get_draft_je_difference).
from frappe.utils import fmt_money
import json
import datetime
from erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool import create_payment_entry_bts, create_journal_entry_bts
from erpnext.accounts.party import get_party_account
from erpnext import get_default_cost_center
# //// Neoffice — added (10998d9). vat_utils.py is a file we added: Swiss VAT is extracted
# //// from the TTC amount the SPA posts and split into a base line plus a tax line before the
# //// Journal Entry is built. Upstream books the amounts as received, VAT never enters here.
from mint.apis.vat_utils import calculate_journal_entry_with_vat

# //// Neoffice — POST only (it writes), as ERPNext v16 and v15-hotfix do; the SPA already posts it.
@frappe.whitelist(methods=["POST"])
def clear_clearing_date(voucher_type: str, voucher_name: str):
    """
        Clear the clearing date of a voucher
    """
    # //// Neoffice — the doctype comes from the request: only a voucher that has a clearance date can be named.
    if not frappe.get_meta(voucher_type).has_field("clearance_date"):
        frappe.throw(_("{0} is not a voucher this tool can clear").format(_(voucher_type)), title=_("Invalid Voucher"))

    # using db_set to trigger notification
    payment_entry = frappe.get_doc(voucher_type, voucher_name)

    if payment_entry.has_permission("write"):
        payment_entry.db_set("clearance_date", None)


# //// Neoffice — POST only (it writes), as ERPNext v16 and v15-hotfix do; the SPA already posts it.
@frappe.whitelist(methods=["POST"])
# //// Neoffice — `difference` and `difference_account` added: a voucher that says MORE than the line is matched only once the
# //// person said what becomes of the rest (voucher_difference.py). Upstream allocates the smaller of the two sums, so a line
# //// of 160 matched with a payment of 6,900 was closed without a word and the payment stayed open for the rest.
# //// `is_new_voucher` is gone from the web method: a request could say of any payment that it was just made for the line, which
# //// skipped the question and had the payment cancelled at the undo. Only our own code says it, to match_vouchers below.
def reconcile_vouchers(bank_transaction_name: str | int, vouchers: str,
                       difference: str = None, difference_account: str = None):
    from mint.apis import voucher_difference

    asked = json.loads(vouchers)
    transaction = frappe.get_doc("Bank Transaction", bank_transaction_name)
    # the refusal below says a sum, and an answer may cancel the payment: both are for who may match this line and read that voucher
    transaction.check_permission("write")
    for voucher in asked:
        frappe.has_permission(voucher.get("payment_doctype"), "read", doc=str(voucher.get("payment_name")), throw=True)
    matched = transaction.unallocated_amount
    # a line with nothing left to match is refused by match_vouchers
    over = voucher_difference.excess(transaction, asked) if flt(matched) > 0 else 0.0
    if over:
        asked = voucher_difference.settle(transaction, asked, over, difference, difference_account)

    transaction = match_vouchers(bank_transaction_name, json.dumps(asked))

    # the rest left open on the voucher says who left it, and why
    if over and difference == voucher_difference.AWAITING:
        voucher_difference.note_awaiting(transaction, asked[0], matched, over)
    return transaction


# //// Neoffice — upstream's reconcile_vouchers, under the name it has on version-16 and no longer a web method (see the marker above).
def match_vouchers(bank_transaction_name: str | int, vouchers: str, is_new_voucher: bool = False):
	 
    # updated clear date of all the vouchers based on the bank transaction
    vouchers = json.loads(vouchers)
    transaction = frappe.get_doc("Bank Transaction", bank_transaction_name)
    
    # Add the vouchers with zero allocation. Save() will perform the allocations and clearance
    # We are overriding the default behavior of the method to set the reconciliation type
    if 0.0 >= transaction.unallocated_amount:
        frappe.throw(_("Bank Transaction {0} is already fully reconciled").format(transaction.name))

    # //// Neoffice — a voucher larger than the line is asked about by reconcile_vouchers above, before this.
    for voucher in vouchers:
        transaction.append(
            "payment_entries",
            {
                "payment_document": voucher["payment_doctype"],
                "payment_entry": voucher["payment_name"],
                "allocated_amount": 0.0,  # Temporary
                "reconciliation_type": "Voucher Created" if is_new_voucher else "Matched",
            },
        )
    transaction.validate_duplicate_references()
    transaction.allocate_payment_entries()
    transaction.update_allocated_amount()
    transaction.set_status()
    transaction.save()
    # //// Neoffice — the note of what stays open on the voucher is written by reconcile_vouchers above.
    
    return transaction

# //// Neoffice — POST only (it writes), as ERPNext v16 and v15-hotfix do; the SPA already posts it.
@frappe.whitelist(methods=["POST"])
def unreconcile_transaction(transaction_name: str | int):
    """
        Unreconcile an entire bank transaction - so this does not handle individual entries

        If the individual entries in the bank transaction are matched, just remove the payment entries
        Else, cancel the individual entries
    """
    transaction = frappe.get_doc("Bank Transaction", transaction_name)

    vouchers_to_cancel = []

    for entry in transaction.payment_entries:
        if entry.reconciliation_type == "Voucher Created":
            vouchers_to_cancel.append({
                "doctype": entry.payment_document,
                "name": entry.payment_entry,
            })
            
    transaction.remove_payment_entries()

    for voucher in vouchers_to_cancel:
        frappe.get_doc(voucher["doctype"], voucher["name"]).cancel()

# //// Neoffice — POST only (it writes), as ERPNext v16 and v15-hotfix do; the SPA already posts it.
@frappe.whitelist(methods=["POST"])
def undo_reconciliation_action(bank_transaction_id: str | int, voucher_type: str, voucher_id: str | int):
    """
     API to remove a single reconciliation action - for example only undoing one voucher instead of undoing the entire transaction
    """

    bank_transaction = frappe.get_doc("Bank Transaction", bank_transaction_id)

    # Find the voucher in the bank transaction and depending on the action, either remove it or cancel the voucher
    for entry in bank_transaction.payment_entries:
        if entry.payment_document == voucher_type and entry.payment_entry == voucher_id:
            if entry.reconciliation_type  == "Voucher Created":
                frappe.get_doc(voucher_type, voucher_id).cancel()
            else:
                bank_transaction.remove_payment_entry(entry)
                bank_transaction.save()

    return {
        "success": True,
    }


@frappe.whitelist(methods=["POST"])
def create_bulk_internal_transfer(bank_transaction_names: list[str|int], 
                                  bank_account: str):
    """
        Create an internal transfer for multiple bank transactions
    """
    output = []

    for bank_transaction_name in bank_transaction_names:

        bank_transaction = frappe.db.get_value("Bank Transaction", bank_transaction_name, ["name", "withdrawal", "bank_account", "date", "reference_number", "description"], as_dict=True)

        transaction_account = frappe.get_cached_value("Bank Account", bank_transaction.bank_account, "account")

        is_withdrawal = bank_transaction.withdrawal > 0.0

        if is_withdrawal:
            paid_from = transaction_account
            paid_to = bank_account
        else:
            paid_from = bank_account
            paid_to = transaction_account
        
        reference_no = (bank_transaction.reference_number or bank_transaction.description or '')[:140]
        
        final_transaction = create_internal_transfer(bank_transaction_name=bank_transaction.name,
                                 posting_date=bank_transaction.date,
                                 reference_date=bank_transaction.date,
                                 reference_no=reference_no,
                                 paid_from=paid_from,
                                 paid_to=paid_to,)
        
        output.append(final_transaction)
    
    return output

# //// Neoffice — POST only (it writes), as ERPNext v16 and v15-hotfix do; the SPA already posts it.
@frappe.whitelist(methods=["POST"])
def create_internal_transfer(bank_transaction_name: str|int, 
                             posting_date: str | datetime.date, 
                             reference_date: str | datetime.date, 
                             reference_no: str, 
                             paid_from: str, 
                             paid_to: str,
                             custom_remarks: bool = False,
                             remarks: str = None,
                             mirror_transaction_name: str | int = None,
                             dimensions: dict = None):
    """
    Create an internal transfer payment entry
    """

    bank_transaction = frappe.get_doc("Bank Transaction", bank_transaction_name)

    bank_account = frappe.get_cached_value("Bank Account", bank_transaction.bank_account, "account")
    company = frappe.get_cached_value("Account", bank_account, "company")

    is_withdrawal = bank_transaction.withdrawal > 0.0

    pe = frappe.new_doc("Payment Entry")

    pe.company = company
    pe.payment_type = "Internal Transfer"
    pe.posting_date = posting_date
    pe.reference_date = reference_date
    pe.reference_no = reference_no
    pe.custom_remarks = custom_remarks
    pe.paid_amount = bank_transaction.unallocated_amount
    pe.received_amount = bank_transaction.unallocated_amount

    # TODO: Support multi-currency transactions
    pe.target_exchange_rate = 1.0

    if custom_remarks:
        pe.remarks = remarks
    
    if dimensions:
        pe.update(dimensions)

    if is_withdrawal:
         pe.paid_to = paid_to
         pe.paid_from = bank_account
    else:
         pe.paid_from = paid_from
         pe.paid_to = bank_account
    
    pe.insert()
    pe.submit()

    vouchers = json.dumps(
		[
			{
				"payment_doctype": "Payment Entry",
				"payment_name": pe.name,
				"amount": bank_transaction.unallocated_amount,
			}
		]
	)

    # //// Neoffice — match_vouchers: upstream's reconcile_vouchers, whose question is for a person's choice (see its marker).
    transaction_id = match_vouchers(bank_transaction_name, vouchers, is_new_voucher=True)

    if mirror_transaction_name:
        # Reconcile the mirror transaction
        # //// Neoffice — is_new_voucher is no longer an argument of reconcile_vouchers (see its marker).
        reconcile_vouchers(mirror_transaction_name, vouchers)

    return {
        "transaction": transaction_id,
        "payment_entry": pe,
    }

@frappe.whitelist(methods=['POST'])
def create_bulk_bank_entry_and_reconcile(bank_transactions: list[str|int], 
                                         account: str):
    """
     Create bank entries for all transactions and reconcile them
    """

    output = []

    for bank_transaction in bank_transactions:
        transactions_details = frappe.db.get_value("Bank Transaction", bank_transaction, ["name", "deposit", "withdrawal", "bank_account", "currency", "unallocated_amount", "date", "reference_number", "description"], as_dict=True)

        is_credit_card = frappe.get_cached_value("Bank Account", transactions_details.bank_account, "is_credit_card")

        # Check Number will be limited to 140 characters
        cheque_no = (transactions_details.reference_number or transactions_details.description or '')[:140]

        is_withdrawal = transactions_details.withdrawal > 0.0

        entries = []

        gl_account = frappe.get_cached_value("Bank Account", transactions_details.bank_account, "account")

        if is_withdrawal:
            entries.append({
                "account": gl_account,
                "bank_account": transactions_details.bank_account,
                "credit_in_account_currency": transactions_details.unallocated_amount,
                "credit": transactions_details.unallocated_amount,
                "debit_in_account_currency": 0,
                "debit": 0,
            })

            entries.append({
                "account": account,
                "credit": 0,
                "debit": transactions_details.unallocated_amount,
            })
        else:
            entries.append({
                "account": gl_account,
                "bank_account": transactions_details.bank_account,
                "debit_in_account_currency": transactions_details.unallocated_amount,
                "debit": transactions_details.unallocated_amount,
                "credit_in_account_currency": 0,
                "credit": 0,
            })

            entries.append({
                "account": account,
                "debit": 0,
                "credit": transactions_details.unallocated_amount,
            })

        final_transaction = create_bank_entry_and_reconcile(bank_transaction_name=bank_transaction,
                                        cheque_date=transactions_details.date,
                                        posting_date=transactions_details.date,
                                        cheque_no=cheque_no,
                                        user_remark=transactions_details.description,
                                        entries=entries,
                                        voucher_type=("Credit Card Entry" if is_credit_card else "Bank Entry"))
        
        output.append(final_transaction)
    
    return output



@frappe.whitelist(methods=['POST'])
def create_bank_entry_and_reconcile(bank_transaction_name: str | int, 
                                    cheque_date: str | datetime.date,
                                    posting_date: str | datetime.date,
                                    cheque_no: str,
                                    entries: list,
                                    user_remark: str = None,
                                    voucher_type: str = "Bank Entry",
                                    # //// Neoffice — the two parameters below are ours (10998d9). is_vat_excluded says whether the
                                    # //// SPA sent HT or TTC amounts; disable_vat_calculation is the escape hatch for companies on
                                    # //// the Swiss flat-rate method, where no VAT is extracted. Upstream's signature ends at
                                    # //// dimensions, so this whole parameter block conflicts at the merge: keep both sides.
                                    dimensions: dict = None,
                                    is_vat_excluded: bool = False,
                                    disable_vat_calculation: bool = False):
    # //// Neoffice — the Args: block inside the docstring below is ours, added with the two VAT
    # //// parameters (10998d9). The marker sits outside the docstring on purpose: a comment put
    # //// inside it would become part of the documented text.
    """
        Create a bank entry and reconcile it with the bank transaction

        Args:
            bank_transaction_name: Name of the bank transaction
            cheque_date: Reference date
            posting_date: Posting date
            cheque_no: Reference number
            entries: List of entry dictionaries
            user_remark: Remarks
            voucher_type: Voucher type (Bank Entry or Credit Card Entry)
            dimensions: Additional dimensions
            is_vat_excluded: If True, amounts are HT. If False, amounts are TTC (default)
            disable_vat_calculation: If True, disable automatic VAT calculation
    """
    # Create a new journal entry based on the bank transaction
    bank_transaction = frappe.db.get_values(
        "Bank Transaction",
        bank_transaction_name,
        fieldname=["name", "deposit", "withdrawal", "bank_account", "currency", "unallocated_amount"],
        as_dict=True,
    )[0]

    bank_account = frappe.get_cached_value("Bank Account", bank_transaction.bank_account, "account")
    company = frappe.get_cached_value("Account", bank_account, "company")

    default_cost_center = get_default_cost_center(company)

    # //// Neoffice — added (52f898c). is_withdrawal drives the VAT direction (input tax on a
    # //// withdrawal, output tax on a deposit) for calculate_journal_entry_with_vat below.
    is_withdrawal = bank_transaction.withdrawal > 0.0

    bank_entry = frappe.get_doc({
        "doctype": "Journal Entry",
        "voucher_type": voucher_type,
        "company": company,
        "cheque_date": cheque_date,
        "posting_date": posting_date,
        "cheque_no": cheque_no,
        "user_remark": user_remark,
    })
    
    if not dimensions:
        dimensions = {}
    # //// Neoffice — added (10998d9). Upstream loops straight over `entries`; we first run them
    # //// through calculate_journal_entry_with_vat, which turns each TTC line into a base line
    # //// plus a VAT line, and the loop below iterates the result instead of the raw input.

    # Calculate entries with VAT if applicable
    processed_entries = calculate_journal_entry_with_vat(
        entries=entries,
        is_withdrawal=is_withdrawal,
        is_vat_excluded=is_vat_excluded,
        disable_vat_calculation=disable_vat_calculation,
        company=company
    )

    for entry in processed_entries:
        # Check if this account is a Income or Expense Account
        # If it is, and no cost center is added, select the company default cost center
        # //// Neoffice — changed (10998d9). Upstream reads cost_center from the entry only. Our SPA
        # //// sends one cost center for the whole voucher, in `dimensions`; without this fallback
        # //// every P&L line silently took the company default instead of the chosen one.
        cost_center = entry.get("cost_center") or dimensions.get("cost_center")

        if not cost_center:
            report_type = frappe.get_cached_value("Account", entry["account"], "report_type")
            if report_type == "Profit and Loss":
                # Cost center is required
                cost_center = default_cost_center

        bank_entry.append("accounts", {
            "account": entry["account"],
            # TODO: Multi currency support
            "debit_in_account_currency": entry.get("debit"),
            "credit_in_account_currency": entry.get("credit"),
            "debit": entry.get("debit"),
            "credit": entry.get("credit"),
            "party_type": entry.get("party_type") if entry.get("party") else None,
            "party": entry.get("party"),
            "user_remark": entry.get("user_remark"),
            **entry,
            "cost_center": cost_center
        })

    # //// Neoffice — a bank account in euros could not record its own fees: see _book_rows_in_their_currency
    _book_rows_in_their_currency(bank_entry, bank_transaction.currency)
    bank_entry.insert()
    bank_entry.submit()

    if bank_transaction.deposit > 0.0:
        paid_amount = bank_transaction.deposit
    else:
        paid_amount = bank_transaction.withdrawal

    # //// Neoffice — match_vouchers: upstream's reconcile_vouchers, whose question is for a person's choice (see its marker).
    transaction = match_vouchers(bank_transaction_name, json.dumps([{
        "payment_doctype": "Journal Entry",
        "payment_name": bank_entry.name,
        "amount": paid_amount,
    }]), is_new_voucher=True)

    # Return transaction, journal entry name and bank_transaction for file attachments
    return {
        "transaction": transaction,
        # //// Neoffice — changed here, and everything from this return down to
        # //// create_bulk_payment_entry_and_reconcile is ours. Upstream returns the whole bank_entry
        # //// document; we return its name plus the bank transaction so the SPA can attach the
        # //// uploaded justificatif afterwards (bc1a48f). preview_bank_entry_with_vat (e08aff5,
        # //// 4713d8c, 52f898c) renders the VAT split before anything is saved, and
        # //// calculate_deductions_with_vat (4aa971b) does the same for Payment Entry deductions.
        # //// Neither exists upstream.
        "journal_entry": bank_entry.name,
        # //// Neoffice — the entry itself, for the history of the bank screen: it shows the accounts the line was booked on.
        "journal_entry_doc": bank_entry,
        "bank_transaction": bank_transaction_name
    }


@frappe.whitelist(methods=['POST'])
def preview_bank_entry_with_vat(bank_transaction_name: str,
                                cheque_date: str | datetime.date,
                                posting_date: str | datetime.date,
                                cheque_no: str,
                                entries: list,
                                user_remark: str = None,
                                voucher_type: str = "Bank Entry",
                                dimensions: dict = None,
                                is_vat_excluded: bool = False,
                                disable_vat_calculation: bool = False,
                                # //// Neoffice — the rest of the bank line pays another document (see complete_draft_je_and_reconcile)
                                keep_open: bool = False):
    """
        Preview a bank entry with VAT calculations without saving

        Returns:
            Dictionary with journal entry structure including all lines (base + VAT)
    """
    # //// Neoffice — a preview is told to whoever may read the bank line and record the entry it shows, as the recording itself is.
    frappe.has_permission("Bank Transaction", ptype="read", doc=bank_transaction_name, throw=True)
    frappe.has_permission("Journal Entry", ptype="create", throw=True)

    # Get bank transaction details
    bank_transaction = frappe.db.get_values(
        "Bank Transaction",
        bank_transaction_name,
        fieldname=["name", "deposit", "withdrawal", "bank_account", "currency", "unallocated_amount"],
        as_dict=True,
    )[0]

    bank_account = frappe.get_cached_value("Bank Account", bank_transaction.bank_account, "account")
    company = frappe.get_cached_value("Account", bank_account, "company")

    default_cost_center = get_default_cost_center(company)

    is_withdrawal = bank_transaction.withdrawal > 0.0

    if not dimensions:
        dimensions = {}

    # Calculate entries with VAT if applicable (same logic as create_bank_entry_and_reconcile)
    processed_entries = calculate_journal_entry_with_vat(
        entries=entries,
        is_withdrawal=is_withdrawal,
        is_vat_excluded=is_vat_excluded,
        disable_vat_calculation=disable_vat_calculation,
        company=company
    )

    # //// Neoffice — the preview must also show the bank row following the rest when keep_open, same as
    # //// complete_draft_je_and_reconcile (59ee9f8 "feat(bank-rec): a ticket's difference with the bank is completed in the bank entry table, with its VAT").
    if keep_open:
        _bank_row_follows_the_rest(processed_entries, is_withdrawal)

    # Build the journal entry structure (same logic as create_bank_entry_and_reconcile)
    journal_entry_lines = []

    for entry in processed_entries:
        account = entry.get("account")
        # Skip entries without account
        if not account:
            continue

        cost_center = entry.get("cost_center") or dimensions.get("cost_center")

        if not cost_center:
            report_type = frappe.get_cached_value("Account", account, "report_type")
            if report_type == "Profit and Loss":
                cost_center = default_cost_center

        # Check if this is the bank account line
        is_bank_line = entry.get("bank_account") is not None

        journal_entry_lines.append({
            "account": account,
            "bank_account": entry.get("bank_account"),
            "debit": flt(entry.get("debit", 0)),
            "credit": flt(entry.get("credit", 0)),
            "cost_center": cost_center,
            "party_type": entry.get("party_type") if entry.get("party") else None,
            "party": entry.get("party"),
            "user_remark": entry.get("user_remark"),
            "_is_bank_account": is_bank_line,
            "_is_vat_line": entry.get("_is_vat_line", False),
            "_is_base_for_vat": entry.get("_is_base_for_vat", False),
            "_source_account": entry.get("_source_account")
        })

    # Calculate totals
    total_debit = sum(line["debit"] for line in journal_entry_lines)
    total_credit = sum(line["credit"] for line in journal_entry_lines)

    return {
        "voucher_type": voucher_type,
        "company": company,
        "posting_date": posting_date,
        "cheque_date": cheque_date,
        "cheque_no": cheque_no,
        "user_remark": user_remark,
        "accounts": journal_entry_lines,
        "total_debit": total_debit,
        "total_credit": total_credit,
        "is_balanced": abs(total_debit - total_credit) < 0.01,
        "currency": bank_transaction.currency,
        "is_vat_excluded": is_vat_excluded,
        "disable_vat_calculation": disable_vat_calculation
    }


@frappe.whitelist(methods=['POST'])
def calculate_deductions_with_vat(
    deductions: list,
    company: str,
    is_vat_excluded: bool = False,
    disable_vat_calculation: bool = False
) -> dict:
    # //// Neoffice — RULE #00: the docstring and the inline comments of this function
    # //// are English. A first pass claimed this and left half the docstring in French;
    # //// finished 2026-09-06 (tracker #229).
    """
    Compute the deductions, extracting the VAT automatically.

    For each deduction:
    - account has a taxable_account: split into a net line + a VAT line
    - otherwise: returned as is

    Reuses get_account_tax_info() and excluding_vat_price() from vat_utils.py

    Args:
        deductions: List of deduction dictionaries with 'account', 'amount', 'cost_center', 'description'
        company: Company name
        is_vat_excluded: If True, amounts are HT. If False, amounts are TTC (default)
        disable_vat_calculation: If True, skip VAT calculation

    Returns:
        Dictionary with:
        - deductions: Processed deductions list (including VAT lines)
        - total_deductions: Total amount of all deductions
        - has_vat: Boolean indicating if VAT lines were added
    """
    # //// Neoffice — the rates and the tax accounts of the company are for whoever may record the payment they are deducted from:
    # //// without this line any signed-in account read them, a customer of the portal included.
    frappe.has_permission("Payment Entry", ptype="create", throw=True)

    from mint.apis.vat_utils import (
        get_company_vat_method,
        get_account_tax_info,
        excluding_vat_price,
        calculate_vat_amount
    )

    # Flat-rate method: no VAT to extract
    if company:
        vat_method = get_company_vat_method(company)
        if vat_method and "Flat" in vat_method:
            disable_vat_calculation = True

    result_deductions = []
    has_vat = False

    for deduction in deductions:
        account = deduction.get("account")
        amount = flt(deduction.get("amount", 0))

        if not account or amount == 0 or disable_vat_calculation:
            result_deductions.append(deduction)
            continue

        # VAT information of the account
        tax_info = get_account_tax_info(account)

        if not tax_info:
            result_deductions.append(deduction)
            continue

        has_vat = True

        # VAT extraction
        if is_vat_excluded:
            # Net mode: the amount IS the base, compute the VAT on top
            base_amount = amount
            vat_amount = calculate_vat_amount(base_amount, tax_info["tax_rate"], True)
        else:
            # Gross mode: the amount includes VAT, extract the base
            base_amount = excluding_vat_price(amount, tax_info["tax_rate"])
            vat_amount = amount - base_amount

        # The base deduction, net of VAT
        base_deduction = deduction.copy()
        base_deduction["amount"] = base_amount
        base_deduction["_is_base_for_vat"] = True
        result_deductions.append(base_deduction)

        # The VAT line
        vat_deduction = {
            "account": tax_info["tax_account"],
            "amount": vat_amount,
            "cost_center": deduction.get("cost_center"),
            "description": f"TVA - {deduction.get('description', account)}",
            "_is_vat_line": True,
            "_source_account": account
        }
        result_deductions.append(vat_deduction)

    total_deductions = sum(flt(d.get("amount", 0)) for d in result_deductions)

    return {
        "deductions": result_deductions,
        "total_deductions": total_deductions,
        "has_vat": has_vat
    }


@frappe.whitelist(methods=['POST'])
def create_bulk_payment_entry_and_reconcile(bank_transaction_names: list[str | int], 
                                            party_type: str, 
                                            party: str | int, 
                                            account: str,
                                            mode_of_payment: str | None = None):
    """
        Create a payment entry and reconcile it with the bank transaction
    """

    output = []

    for bank_transaction_name in bank_transaction_names:
        # //// Neoffice — "company" was missing from this list while the entry below reads bank_transaction.company:
        # //// the Payment Entry was built without the company of the bank line (ERPNext v16 added it too, #59144).
        bank_transaction = frappe.db.get_value("Bank Transaction", bank_transaction_name, ["name", "deposit", "withdrawal", "bank_account", "company", "currency", "unallocated_amount", "date", "reference_number", "description"], as_dict=True)

        transaction_account = frappe.get_cached_value("Bank Account", bank_transaction.bank_account, "account")

        is_withdrawal = bank_transaction.withdrawal > 0.0

        if is_withdrawal:
            paid_from = transaction_account
            paid_to = account
        else:
            paid_from = account
            paid_to = transaction_account

        payment_entry_doc = frappe.get_doc({
            "doctype": "Payment Entry",
            "payment_type": "Pay" if is_withdrawal else "Receive",
            "bank_account": bank_transaction.bank_account,
            "company": bank_transaction.company,
            "mode_of_payment": mode_of_payment,
            "party_type": party_type,
            "party": party,
            "paid_from": paid_from,
            "paid_to": paid_to,
            # //// Neoffice — the base amounts and both exchange rates were forced to the amount of the line and
            # //// to 1 here: wrong as soon as an account is not in the currency of the company. They come from
            # //// set_multi_currency_amounts below (ERPNext v16, frappe/erpnext#59144, not in v15-hotfix).
            "paid_amount": bank_transaction.unallocated_amount,
            "received_amount": bank_transaction.unallocated_amount,
            "reference_date": bank_transaction.date,
            "posting_date": bank_transaction.date,
            "reference_no": (bank_transaction.reference_number or bank_transaction.description or '')[:140],
        })

        # //// Neoffice — real rates and party-side amount when an account is in a foreign currency.
        set_multi_currency_amounts(payment_entry_doc)
        payment_entry_doc.insert()
        payment_entry_doc.submit()

        # //// Neoffice — match_vouchers: upstream's reconcile_vouchers, whose question is for a person's choice (see its marker).
        final_transaction = match_vouchers(bank_transaction_name, json.dumps([{
            "payment_doctype": "Payment Entry",
            "payment_name": payment_entry_doc.name,
            "amount": payment_entry_doc.paid_amount,
        }]), is_new_voucher=True)

        output.append({
            "transaction": final_transaction,
            "payment_entry": payment_entry_doc,
        })

    return output

    
@frappe.whitelist(methods=['POST'])
def create_payment_entry_and_reconcile(bank_transaction_name: str | int, 
                                       payment_entry_doc: dict):
    """
        Create a payment entry and reconcile it with the bank transaction
    """
    payment_entry = frappe.get_doc({
        **payment_entry_doc,
        "doctype": "Payment Entry",
    })
    # //// Neoffice — the SPA's own defaults post both exchange rates as 1 (RecordPaymentModal): the real
    # //// rates are set here, the server being the one place that knows the currency of both accounts.
    set_multi_currency_amounts(payment_entry)
    payment_entry.insert()
    payment_entry.submit()
    # //// Neoffice — match_vouchers: upstream's reconcile_vouchers, whose question is for a person's choice (see its marker).
    transaction = match_vouchers(bank_transaction_name, json.dumps([{
        "payment_doctype": "Payment Entry",
        "payment_name": payment_entry.name,
        "amount": payment_entry.paid_amount,
    }]), is_new_voucher=True)

    return {
        "transaction": transaction,
        "payment_entry": payment_entry,
    }


# //// Neoffice — added: ERPNext v16's set_multi_currency_amounts (frappe/erpnext#59144), which v15-hotfix did
# //// not receive, with one difference: when both accounts are in the currency of the company nothing is
# //// touched, so the plain CHF case keeps exactly what the SPA posts (deductions included). The party-side
# //// amount is derived from the bank-side one, which is the amount the bank statement states; Payment Entry
# //// books any rounding residual to the exchange gain/loss account when it validates.
def set_multi_currency_amounts(pe):
    """Set the real exchange rates when an account of the payment is not in the currency of the company."""
    from erpnext.setup.utils import get_exchange_rate

    if not (pe.company and pe.paid_from and pe.paid_to):
        return

    company_currency = frappe.get_cached_value("Company", pe.company, "default_currency")
    paid_from_currency = frappe.get_cached_value("Account", pe.paid_from, "account_currency")
    paid_to_currency = frappe.get_cached_value("Account", pe.paid_to, "account_currency")

    if paid_from_currency == paid_to_currency == company_currency:
        return

    pe.paid_from_account_currency = paid_from_currency
    pe.paid_to_account_currency = paid_to_currency
    pe.source_exchange_rate = (
        1.0 if paid_from_currency == company_currency
        else get_exchange_rate(paid_from_currency, company_currency, pe.posting_date)
    )
    pe.target_exchange_rate = (
        1.0 if paid_to_currency == company_currency
        else get_exchange_rate(paid_to_currency, company_currency, pe.posting_date)
    )

    if paid_from_currency == paid_to_currency:
        return

    if pe.payment_type == "Receive" and pe.source_exchange_rate:
        pe.paid_amount = flt(flt(pe.received_amount) * pe.target_exchange_rate / pe.source_exchange_rate, pe.precision("paid_amount"))
    elif pe.payment_type == "Pay" and pe.target_exchange_rate:
        pe.received_amount = flt(flt(pe.paid_amount) * pe.source_exchange_rate / pe.target_exchange_rate, pe.precision("received_amount"))


@frappe.whitelist(methods=['GET'])
def get_account_defaults(account: str):
    """
        Get the default cost center and write off account for an account
    """
    # //// Neoffice — guarded (10998d9). Upstream unpacks frappe.db.get_value(...) straight into
    # //// two names. Our SPA calls this endpoint on every keystroke of the account field, so it
    # //// arrives with an empty or not-yet-existing account and the unpack raised TypeError on
    # //// None. Same return value in the normal case.
    if not account:
        return ""

    result = frappe.db.get_value("Account", account, ["company", "report_type"], as_dict=False)

    if not result:
        return ""

    # //// Neoffice — after the existence test above on purpose (the SPA asks on every keystroke): the account
    # //// of a company the user may not read does not tell its cost center.
    frappe.has_permission("Account", ptype="read", doc=account, throw=True)

    company, report_type = result

    return get_default_cost_center(company) if report_type == "Profit and Loss" else  ""


@frappe.whitelist(methods=["GET"])
def get_party_details(company: str, party_type: str, party: str | int):

    # //// Neoffice — the answer fills a payment, or a rule that makes one: the right to make a payment, as calculate_deductions_with_vat asks.
    # //// Only the account was refused further down, and only when one is found. Not the right on the party, which ERPNext's payment form asks:
    # //// our access rules keep the file of an employee from an accountant, who still pays that employee.
    frappe.has_permission("Payment Entry", "create", throw=True)

    if not frappe.db.exists(party_type, party):
        # //// Neoffice — upstream injected the raw DocType name ("Customer") into a translated template,
        # //// so the message read half French, half English. We translate the DocType name too.
        frappe.throw(_("{0} {1} does not exist").format(_(party_type), party))

    party_account = get_party_account(party_type, party, company)
    _party_name = "title" if party_type == "Shareholder" else party_type.lower() + "_name"
    party_name = frappe.db.get_value(party_type, party, _party_name)

    return {
        "party_account": party_account,
        "party_name": party_name,
    }

@frappe.whitelist(methods=["GET"])
def search_for_transfer_transaction(transaction_id: str | int):
    """
    When users try to create a transfer, we could help them by searching for the mirror transaction.

    So for a withdrawal of 1000, we could search for a deposit of 1000 on the same date.

    If the mirror transaction is found, we return the bank account and account details.
    """
    company, withdrawal, deposit, date, bank_account = frappe.db.get_value("Bank Transaction", transaction_id, ["company", "withdrawal", "deposit", "date", "bank_account"])

    
    days = frappe.db.get_single_value("Mint Settings", "transfer_match_days")

    # //// Neoffice — 0 is a value (match the same day only), not "not set": `if not days` gave four days either
    # //// side to whoever had set 0. The field defaults to 4. ERPNext v16 fixed the same line (erpnext#58766).
    if days is None:
        days = 4

    min_date = frappe.utils.add_days(date, -days)
    max_date = frappe.utils.add_days(date, days)
    mirror_tx = frappe.db.get_list("Bank Transaction", filters={
        "company": company,
        "date": ["between", [min_date, max_date]],
        "withdrawal": deposit,
        "bank_account": ["!=", bank_account],
        "deposit": withdrawal,
        "docstatus": 1,
        "status": "Unreconciled",
    }, fields=["name", "bank_account", "reference_number", "date", "description", "withdrawal", "deposit", "currency"])

    if len(mirror_tx) == 1:
        return {
            "name": mirror_tx[0].name,
            "reference_number": mirror_tx[0].reference_number,
            "description": mirror_tx[0].description,
            "currency": mirror_tx[0].currency,
            "withdrawal": mirror_tx[0].withdrawal,
            "deposit": mirror_tx[0].deposit,
            "date": mirror_tx[0].date,
            "bank_account": mirror_tx[0].bank_account,
            "account": frappe.get_cached_value("Bank Account", mirror_tx[0].bank_account, "account"),
        }

    return None

# //// Neoffice — added: everything from here to the end of the file is ours (88a7d8b, 9bfe719,
# //// a401621, 23db5d9). ERPNext's get_linked_payments only returns SUBMITTED vouchers, so a
# //// draft Journal Entry could never be matched against a bank line. get_linked_payments
# //// wraps it and merges get_draft_journal_entries; submit_draft_je_and_reconcile then
# //// submits the draft and reconciles in one call. Upstream calls ERPNext's endpoint direct.

@frappe.whitelist(methods=['GET'])
def get_linked_payments(
    bank_transaction_name: str,
    document_types=None,
    from_date: str = None,
    to_date: str = None,
    filter_by_reference_date: int = 0,
    from_reference_date: str = None,
    to_reference_date: str = None,
    include_draft_je: int = 1,
):
    """
    Get linked payments for a bank transaction, with optional support for draft Journal Entries.

    This extends ERPNext's get_linked_payments to include draft Journal Entries,
    allowing users to reconcile with JEs before submitting them.

    Args:
        bank_transaction_name: Name of the bank transaction
        document_types: List of document types to search for
        from_date: Start date for search
        to_date: End date for search
        filter_by_reference_date: Whether to filter by reference date
        from_reference_date: Start reference date
        to_reference_date: End reference date
        include_draft_je: If True, include draft Journal Entries (default: True)
    """
    from erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool import (
        get_linked_payments as erpnext_get_linked_payments,
    )

    # Parse document_types if it's a string (from frontend)
    if isinstance(document_types, str):
        document_types = json.loads(document_types)

    # Get submitted vouchers from ERPNext
    submitted_vouchers = erpnext_get_linked_payments(
        bank_transaction_name=bank_transaction_name,
        document_types=document_types,
        from_date=from_date,
        to_date=to_date,
        filter_by_reference_date=filter_by_reference_date,
        from_reference_date=from_reference_date,
        to_reference_date=to_reference_date,
    )

    # If include_draft_je is True and journal_entry is in document_types, get draft JEs
    if int(include_draft_je) and document_types and 'journal_entry' in document_types:
        draft_jes = get_draft_journal_entries(
            bank_transaction_name=bank_transaction_name,
            from_date=from_date,
            to_date=to_date,
            filter_by_reference_date=filter_by_reference_date,
            from_reference_date=from_reference_date,
            to_reference_date=to_reference_date,
        )
        # Combine and sort by posting_date, then by rank (for same-date entries)
        all_vouchers = submitted_vouchers + draft_jes
        return sorted(all_vouchers, key=lambda x: (x.get("posting_date", ""), -x.get("rank", 0)))

    return submitted_vouchers


def get_draft_journal_entries(
    bank_transaction_name: str,
    from_date: str = None,
    to_date: str = None,
    filter_by_reference_date: int = 0,
    from_reference_date: str = None,
    to_reference_date: str = None,
):
    """
    Get draft Journal Entries that could match the bank transaction.

    Returns a list of draft JEs with the same structure as get_linked_payments.
    """
    from frappe.query_builder.functions import Sum
    from pypika.terms import ValueWrapper
    from frappe.utils import cint

    transaction = frappe.get_doc("Bank Transaction", bank_transaction_name)
    # //// Neoffice — the draft entries are read below with a raw query, which knows nothing of the user's rights:
    # //// the line they are offered for must be one the user may read (ERPNext v16: "hide linked payments the
    # //// user cannot read", v15-hotfix backport of #61140, covers only the submitted vouchers).
    transaction.check_permission("read")
    bank_account_details = frappe.db.get_values(
        "Bank Account", transaction.bank_account, ["account", "company"], as_dict=True
    )[0]
    gl_account = bank_account_details.account

    # Determine credit or debit based on transaction type
    cr_or_dr = "credit" if transaction.withdrawal > 0.0 else "debit"

    je = frappe.qb.DocType("Journal Entry")
    jea = frappe.qb.DocType("Journal Entry Account")

    amount_field = f"{cr_or_dr}_in_account_currency"

    # Build date filter
    if cint(filter_by_reference_date):
        filter_by_date = je.cheque_date.between(from_reference_date, to_reference_date)
    else:
        filter_by_date = je.posting_date.between(from_date, to_date)

    # Query for draft Journal Entries (docstatus = 0)
    subquery = (
        frappe.qb.from_(jea)
        .join(je)
        .on(jea.parent == je.name)
        .select(
            Sum(getattr(jea, amount_field)).as_("paid_amount"),
            ValueWrapper("Journal Entry").as_("doctype"),
            je.name,
            je.cheque_no.as_("reference_no"),
            je.cheque_date.as_("reference_date"),
            je.pay_to_recd_from.as_("party"),
            jea.party_type,
            je.posting_date,
            jea.account_currency.as_("currency"),
            je.user_remark,  # Include user_remark for display
            ValueWrapper(1).as_("is_draft"),  # Flag to identify drafts
        )
        .where(je.docstatus == 0)  # Draft status
        .where(je.voucher_type != "Opening Entry")
        .where(jea.account == gl_account)
        .where(filter_by_date)
        .groupby(je.name)
        .orderby(je.cheque_date if cint(filter_by_reference_date) else je.posting_date)
    )

    # Calculate ranking
    ref_rank = frappe.qb.terms.Case().when(subquery.reference_no == transaction.reference_number, 1).else_(0)
    amount_equality = subquery.paid_amount == transaction.unallocated_amount
    amount_rank = frappe.qb.terms.Case().when(amount_equality, 1).else_(0)

    query = (
        frappe.qb.from_(subquery)
        .select(
            "*",
            (ref_rank + amount_rank).as_("rank"),  # Slightly lower rank than submitted (no +1)
        )
        .where(subquery.paid_amount > 0.0)
    )

    # //// Neoffice — only the drafts the user may read (the query above ignores User Permissions).
    draft_jes = [
        draft
        for draft in query.run(as_dict=True)
        if frappe.has_permission("Journal Entry", ptype="read", doc=draft["name"])
    ]

    # Subtract any existing allocations (same logic as ERPNext)
    return subtract_allocations_for_drafts(gl_account, draft_jes)


def subtract_allocations_for_drafts(gl_account, vouchers):
    """
    Subtract any existing Bank Transaction allocations from draft vouchers.
    """
    from erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool import (
        get_total_allocated_amount,
        get_allocated_amount,
    )

    copied = []
    voucher_docs = [(voucher.get("doctype"), voucher.get("name")) for voucher in vouchers]
    voucher_allocated_amounts = get_total_allocated_amount(voucher_docs)

    for voucher in vouchers:
        if amount := get_allocated_amount(voucher_allocated_amounts, voucher, gl_account):
            voucher["paid_amount"] -= amount

        if voucher["paid_amount"] > 0:
            copied.append(voucher)

    return copied


# //// Neoffice — the difference between a bank line and the draft entry made from a scanned ticket.
# //// ERPNext and upstream Mint match a draft entry to a bank line only to the cent. A ticket says 975.60 and the card
# //// paid 990.00 (the tip added on the terminal): the entry used to be submitted for its own sum and reconciled against
# //// the bank's, and the bank line did not close. The person now sees the difference, picks the account it goes to (the
# //// account of the entry's own expense line by default: a tip is the same expense), and the entry is completed with
# //// the lines of the difference (its base and its VAT, cut as the rule of the account says), and its bank line brought
# //// to what the bank says, before it is submitted. A
# //// difference never goes through by itself: it needs the account the person chose. Without any difference this
# //// is exactly the old path. To drop when upstream reconciles a draft entry for a different amount.
DIFFERENCE_STEP = 0.005


def _draft_je_difference(bank_transaction, je) -> frappe._dict:
    """What the bank line and the draft entry disagree on, as plain facts (nothing is guessed from a word).

    `bank_rows` are the entry's lines on the bank account; `difference` is the bank's sum less the entry's, in the
    direction of the line (a withdrawal paid more than the entry says: positive)."""
    bank = frappe.db.get_value("Bank Account", bank_transaction.bank_account, ["account", "company"], as_dict=True)
    withdrawal = flt(bank_transaction.withdrawal) > 0
    side = "credit_in_account_currency" if withdrawal else "debit_in_account_currency"
    bank_rows = [row for row in je.accounts if row.account == bank.account]
    entry_amount = flt(sum(flt(row.get(side)) for row in bank_rows), 2)
    bank_amount = flt(bank_transaction.unallocated_amount, 2)
    return frappe._dict(
        withdrawal=withdrawal,
        side=side,
        bank_account=bank.account,
        company=bank.company,
        bank_rows=bank_rows,
        bank_amount=bank_amount,
        entry_amount=entry_amount,
        difference=flt(bank_amount - entry_amount, 2),
    )


# //// Neoffice — scan parameter and the (account, source) tuple return added: when the entry itself has no usable
# //// line, the difference now falls back to the account Nora proposed for the scanned ticket before the company's
# //// gap account, and the caller needs to know which of the three it got (59ee9f8).
def _difference_default_account(je, facts, scan=None) -> tuple[str | None, str]:
    """The account a difference goes to by default, and where it comes from. A ticket is one expense: the difference
    is booked where the ticket was, so the account of the entry's biggest line on the other side of the bank (the expense
    of a payment, the income of a deposit), unless it is a tax account, comes first ("entry": a person validated it,
    often on Nora's proposal). Without such a line, the account Nora proposed for the scan ("nora"); else the company's
    gap account ("settings"). Facts only: no word is read."""
    counter = "debit_in_account_currency" if facts.withdrawal else "credit_in_account_currency"
    best, best_amount = None, 0.0
    for row in je.accounts:
        if row.account == facts.bank_account or flt(row.get(counter)) <= best_amount:
            continue
        if frappe.db.get_value("Account", row.account, "account_type") == "Tax":
            continue
        best, best_amount = row.account, flt(row.get(counter))
    # //// Neoffice — see the block marker above: entry line, then Nora's proposal, then the gap account
    if best:
        return best, "entry"
    if scan and scan.get("nora_account"):
        return scan["nora_account"], "nora"
    from mint.apis.payment_gap import get_settings

    settings = get_settings(facts.company)
    # //// Neoffice — wrapped with its source tag "settings" (59ee9f8), and _scan_of_entry added below: the scanned
    # //// document a draft entry comes from, with what Nora proposed for it, so get_draft_je_difference can offer its
    # //// account before falling back to the company's gap account.
    return (settings.account_purchases if facts.withdrawal else settings.account), "settings"


def _scan_of_entry(je) -> dict | None:
    """The scanned document a draft entry was made from, with what Nora proposed for it: shown beside the difference."""
    if not frappe.db.exists("DocType", "Document Scan"):
        return None
    name = frappe.db.get_value("Document Scan", {"linked_doctype": "Journal Entry", "linked_document": je.name})
    if not name:
        return None
    scan = frappe.db.get_value(
        "Document Scan",
        name,
        ["supplier_name", "document_reference_number", "date", "total_amount", "currency", "description"],
        as_dict=True,
    )
    scan["name"] = name
    proposal = frappe.get_all(
        "NORA Suggestion",
        filters={"parent": name, "parenttype": "Document Scan"},
        fields=["suggested_account", "account_label", "confidence", "source"],
        order_by="confidence desc, idx asc",
        limit=1,
    )
    if proposal:
        scan["nora_account"] = proposal[0].suggested_account
        scan["nora_label"] = proposal[0].account_label
        scan["nora_confidence"] = proposal[0].confidence
    return scan


@frappe.whitelist()
def get_draft_je_difference(bank_transaction_name: str, journal_entry_name: str):
    """The difference between a bank line and a draft entry, and what the table of the bank entry needs to be filled
    in for the person: the entry's own lines (already split into base and VAT: `skip_vat`) and one more row for the
    difference, on the account it goes to by default. {difference: 0} when the sums agree to the cent."""
    transaction = frappe.get_doc("Bank Transaction", bank_transaction_name)
    transaction.check_permission("read")
    je = frappe.get_doc("Journal Entry", journal_entry_name)
    je.check_permission("read")
    facts = _draft_je_difference(transaction, je)
    # //// Neoffice ▼▼▼ — added (59ee9f8): the table of the bank entry now comes filled with the draft's own lines
    # //// (split into base and VAT with `skip_vat`, so the preview re-cuts the VAT instead of double-counting it) and
    # //// one more row for the difference, on the scan's account when the entry itself has no line to pick it from.
    scan = _scan_of_entry(je)
    default_account, default_source = _difference_default_account(je, facts, scan)
    has_difference = abs(facts.difference) > DIFFERENCE_STEP
    can_complete = len(facts.bank_rows) == 1
    entries = [
        {
            "account": row.account,
            "debit": flt(row.debit_in_account_currency, 2),
            "credit": flt(row.credit_in_account_currency, 2),
            "cost_center": row.cost_center,
            "party_type": row.party_type,
            "party": row.party,
            "user_remark": row.user_remark,
            "skip_vat": 1,
        }
        for row in je.accounts
        if row.account != facts.bank_account
    ]
    difference_entry = None
    if has_difference and can_complete and default_account:
        # the difference goes on the other side of the bank: a debit when the bank line grew on the credit side, and the
        # other way round when it shrank (and for a deposit, the mirror)
        on_debit = (facts.difference > 0) if facts.withdrawal else (facts.difference < 0)
        amount = abs(facts.difference)
        difference_entry = {
            "account": default_account,
            "debit": amount if on_debit else 0,
            "credit": 0 if on_debit else amount,
            "cost_center": next((row.cost_center for row in je.accounts if row.cost_center), None),
        }
    # //// Neoffice ▲▲▲
    return {
        # //// Neoffice — see the block marker above: has_difference replaces the inline threshold check (59ee9f8)
        "difference": facts.difference if has_difference else 0,
        "bank_amount": facts.bank_amount,
        "entry_amount": facts.entry_amount,
        "withdrawal": facts.withdrawal,
        "currency": frappe.get_cached_value("Company", facts.company, "default_currency"),
        # //// Neoffice — scan, entries, difference_entry and the draft's own cheque_no/voucher_type/user_remark are
        # //// returned so the bank entry table can be prefilled when completing a draft (59ee9f8).
        # where the default account comes from: "entry" (the account the ticket was booked on), "nora", "settings"
        "default_source": default_source,
        "scan": scan,
        "entries": entries,
        "difference_entry": difference_entry,
        "cheque_no": je.cheque_no,
        "voucher_type": je.voucher_type,
        "user_remark": je.user_remark,
        # //// Neoffice — the dates of the ticket's own entry: the window compares them with the date of the bank line
        # //// (a card is debited one or two days after the ticket: the entry must take the date of the bank).
        "posting_date": str(je.posting_date or ""),
        # //// Neoffice — the documents already attached to the entry (the scanned ticket): the window shows them in its
        # //// attachment zone, so the person sees the ticket while settling the entry.
        "attachments": frappe.get_all(
            "File",
            filters={"attached_to_doctype": "Journal Entry", "attached_to_name": je.name},
            fields=["file_name", "file_url"],
            order_by="creation asc",
        ),
        "cheque_date": str(je.cheque_date or je.posting_date or ""),
        # the entry can only be completed when it has exactly one line on the bank account
        # //// Neoffice — can_complete now comes from the has_difference/can_complete facts computed above (59ee9f8)
        "can_complete": can_complete,
    }


# //// Neoffice — added: upstream (« TODO: Multi currency support », still there in ERPNext v16) writes the amount of the
# //// bank line on every row as it is. On a bank account in euros ERPNext refused the entry (« Please check Multi Currency
# //// option to allow accounts with other currency »): the fees of such an account could not be recorded from the bank
# //// screen at all. The rows arrive in the currency of the bank line, which is what the person reads and types; each one is
# //// booked in the currency of its account, at the rate of the day. Nothing is touched when everything is in the currency
# //// of the company. To be dropped the day upstream does it.
def _book_rows_in_their_currency(entry, currency: str):
    """Book the rows of a journal entry, given in the currency of the bank line, in the currency of each account."""
    from erpnext.setup.utils import get_exchange_rate

    own = frappe.get_cached_value("Company", entry.company, "default_currency")
    currencies = {row.account: frappe.get_cached_value("Account", row.account, "account_currency") or own for row in entry.accounts}
    currency = currency or own
    if {currency, *currencies.values()} == {own}:
        return

    def rate_of(foreign):
        rate = 1.0 if foreign == own else flt(get_exchange_rate(foreign, own, entry.posting_date))
        if not rate:
            frappe.throw(
                _(
                    "Unable to find exchange rate for {0} to {1} for key date {2}. Please create a Currency Exchange record manually"
                ).format(foreign, own, entry.posting_date)
            )
        return rate

    def left():
        return flt(sum(flt(row.debit) for row in entry.accounts) - sum(flt(row.credit) for row in entry.accounts), 2)

    # an entry that does not balance as it was typed is ERPNext's to refuse, never ours to round away
    balanced = not flt(
        sum(flt(row.debit_in_account_currency) - flt(row.credit_in_account_currency) for row in entry.accounts), 2
    )
    line_rate = rate_of(currency)
    entry.multi_currency = 1
    for row in entry.accounts:
        row.account_currency = currencies[row.account]
        row.exchange_rate = line_rate if row.account_currency == currency else rate_of(row.account_currency)
        for side in ("debit", "credit"):
            amount = flt(row.get(f"{side}_in_account_currency"))
            booked = flt(amount * line_rate, 2)
            row.set(side, booked)
            row.set(f"{side}_in_account_currency", amount if row.account_currency == currency else flt(booked / row.exchange_rate, 2))

    # each row is rounded to the cent by itself: a base and its VAT can make one cent more, or less, than the bank row
    gap = left()
    rows = [row for row in entry.accounts if row.account_currency == own]
    if balanced and gap and rows:
        row = max(rows, key=lambda r: max(flt(r.debit), flt(r.credit)))
        side, gap = ("debit", -gap) if flt(row.debit) else ("credit", gap)
        row.set(side, flt(row.get(side) + gap, 2))
        row.set(f"{side}_in_account_currency", row.get(side))


def _bank_row_follows_the_rest(entries: list, withdrawal: bool):
    """The rest of the bank line pays another document: the bank row of the entry is brought to what the other lines
    make, so the entry is balanced for its own sum and the bank line keeps the rest open (see keep_open)."""
    bank_rows = [row for row in entries if row.get("bank_account") is not None]
    if len(bank_rows) != 1:
        return
    others = [row for row in entries if row.get("bank_account") is None]
    debit = flt(sum(flt(row.get("debit")) for row in others), 2)
    credit = flt(sum(flt(row.get("credit")) for row in others), 2)
    bank = bank_rows[0]
    bank["debit"], bank["credit"] = (0, flt(debit - credit, 2)) if withdrawal else (flt(credit - debit, 2), 0)
    bank["amount"] = max(bank["debit"], bank["credit"])


# //// Neoffice — added: a draft entry made from a scanned ticket is completed in the table of the bank entry. The table
# //// comes filled with the entry's own lines and one row for what the bank line says more (or less); the person
# //// changes the rows, sees the VAT cut as the rule of each account says (the preview), and the SAME entry is rewritten,
# //// submitted and reconciled, so it stays linked to its scanned document. `keep_open`: the bank line also pays
# //// another ticket: the entry is submitted for its own sum and the rest of the bank line stays to be matched.
@frappe.whitelist(methods=['POST'])
def complete_draft_je_and_reconcile(bank_transaction_name: str,
                                    journal_entry_name: str,
                                    cheque_date: str | datetime.date,
                                    posting_date: str | datetime.date,
                                    cheque_no: str,
                                    entries: list,
                                    user_remark: str = None,
                                    voucher_type: str = None,
                                    dimensions: dict = None,
                                    is_vat_excluded: bool = False,
                                    disable_vat_calculation: bool = False,
                                    keep_open: bool = False):
    bank_transaction = frappe.get_doc("Bank Transaction", bank_transaction_name)
    je = frappe.get_doc("Journal Entry", journal_entry_name)
    je.check_permission("write")
    if je.docstatus != 0:
        frappe.throw(_("Journal Entry {0} is not a draft").format(journal_entry_name))

    is_withdrawal = flt(bank_transaction.withdrawal) > 0.0
    dimensions = dimensions or {}
    default_cost_center = get_default_cost_center(je.company)

    # //// Neoffice — see the block marker above: the table's rows are re-cut for VAT, same as the preview (59ee9f8)
    processed_entries = calculate_journal_entry_with_vat(
        entries=entries,
        is_withdrawal=is_withdrawal,
        is_vat_excluded=is_vat_excluded,
        disable_vat_calculation=disable_vat_calculation,
        company=je.company,
    )
    # //// Neoffice — see the block marker above: keep_open leaves the rest of the bank line for another ticket, the
    # //// SAME draft entry's rows replace its old ones, and it is rewritten/submitted/commented before reconciling (59ee9f8)
    if keep_open:
        _bank_row_follows_the_rest(processed_entries, is_withdrawal)
        side = "credit" if is_withdrawal else "debit"
        if flt(sum(flt(row.get(side)) for row in processed_entries if row.get("bank_account") is not None), 2) > flt(
            bank_transaction.unallocated_amount, 2
        ):
            frappe.throw(_("The entry is more than the bank line: the rest cannot be left open."))

    je.set("accounts", [])
    for entry in processed_entries:
        if not entry.get("account"):
            continue
        cost_center = entry.get("cost_center") or dimensions.get("cost_center")
        if not cost_center and frappe.get_cached_value("Account", entry["account"], "report_type") == "Profit and Loss":
            cost_center = default_cost_center
        je.append("accounts", {
            "account": entry["account"],
            "debit_in_account_currency": flt(entry.get("debit")),
            "credit_in_account_currency": flt(entry.get("credit")),
            "party_type": entry.get("party_type") if entry.get("party") else None,
            "party": entry.get("party"),
            "user_remark": entry.get("user_remark"),
            "bank_account": entry.get("bank_account"),
            "cost_center": cost_center,
        })
    if voucher_type:
        je.voucher_type = voucher_type
    je.posting_date = posting_date
    je.cheque_date = cheque_date
    je.cheque_no = cheque_no
    if user_remark is not None:
        je.user_remark = user_remark
    je.save()
    je.add_comment(
        "Info",
        _("Completed from the bank line {0}: {1} against {2} on the scanned document.").format(
            bank_transaction_name,
            fmt_money(flt(bank_transaction.unallocated_amount, 2), currency=bank_transaction.currency),
            fmt_money(flt(je.total_debit, 2), currency=bank_transaction.currency),
        ),
    )
    # //// Neoffice — see the block marker above: the draft is submitted and reconciled, staying linked to its scan (59ee9f8)
    je.submit()

    paid_amount = bank_transaction.deposit if flt(bank_transaction.deposit) > 0.0 else bank_transaction.withdrawal
    transaction = reconcile_vouchers(bank_transaction_name, json.dumps([{
        "payment_doctype": "Journal Entry",
        "payment_name": je.name,
        "amount": paid_amount,
        # //// Neoffice — is_new_voucher is no longer an argument (see reconcile_vouchers).
    }]))
    return {
        "transaction": transaction,
        "journal_entry": je.name,
        # //// Neoffice — the entry itself, as create_bank_entry_and_reconcile answers it
        "journal_entry_doc": je,
        "bank_transaction": bank_transaction_name,
    }


@frappe.whitelist(methods=['POST'])
def submit_draft_je_and_reconcile(
    bank_transaction_name: str,
    journal_entry_name: str,
    posting_date: str | datetime.date = None,
    cheque_date: str | datetime.date = None,
    user_remark: str = None,
):
    """
    Submit a draft Journal Entry and reconcile it with the bank transaction.

    This allows users to:
    1. Update the posting_date and cheque_date to match the bank transaction date
    2. Add/update the user_remark
    3. Submit the Journal Entry
    4. Reconcile with the bank transaction

    Args:
        bank_transaction_name: Name of the bank transaction
        journal_entry_name: Name of the draft Journal Entry to submit
        posting_date: New posting date (optional, uses existing if not provided)
        cheque_date: New reference date (optional, uses existing if not provided)
        user_remark: New user remark (optional, uses existing if not provided)
    """
    # Get the bank transaction first (needed for reference_no fallback and reconciliation)
    bank_transaction = frappe.get_doc("Bank Transaction", bank_transaction_name)

    # Get the draft Journal Entry
    je = frappe.get_doc("Journal Entry", journal_entry_name)

    # Verify it's a draft
    if je.docstatus != 0:
        frappe.throw(_("Journal Entry {0} is not a draft").format(journal_entry_name))

    # Update fields if provided
    if posting_date:
        je.posting_date = posting_date
        # Also update posting_date in accounts for proper GL entries
        for account in je.accounts:
            account.posting_date = posting_date

    if cheque_date:
        je.cheque_date = cheque_date
        # If cheque_date is set but cheque_no is empty, use bank transaction reference
        if not je.cheque_no:
            je.cheque_no = (bank_transaction.reference_number or bank_transaction.description or "")[:140]

    if user_remark is not None:
        je.user_remark = user_remark

    # //// Neoffice — an entry that does not match the bank line to the cent is completed in the table of the bank
    # //// entry (complete_draft_je_and_reconcile), never submitted for another sum than the bank's.
    facts = _draft_je_difference(bank_transaction, je)
    if abs(facts.difference) > DIFFERENCE_STEP:
        frappe.throw(
            _("The bank line is {0} different from the entry: complete the entry in the bank entry table.").format(
                fmt_money(facts.difference, currency=frappe.get_cached_value("Company", je.company, "default_currency"))
            )
        )

    # Save and submit the Journal Entry
    je.save()
    je.submit()

    # Get the amount for reconciliation
    if bank_transaction.deposit > 0.0:
        paid_amount = bank_transaction.deposit
    else:
        paid_amount = bank_transaction.withdrawal

    # Reconcile with the bank transaction
    return reconcile_vouchers(bank_transaction_name, json.dumps([{
        "payment_doctype": "Journal Entry",
        "payment_name": je.name,
        "amount": paid_amount,
        # //// Neoffice — is_new_voucher is no longer an argument (see reconcile_vouchers).
    }]))

