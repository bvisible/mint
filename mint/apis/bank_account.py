import frappe

# //// Neoffice — getdate: the file's balance is compared with the typed one by day (get_closing_balance_as_per_statement).
from frappe.utils import getdate

# //// Neoffice — on Frappe 16 the list of the accounts and the balance somebody typed are ERPNext's (Bank Account Balance); this
# //// file adds what the bank screen asks on top. Upstream's own copies, which kept the typed balance in Mint Bank Statement
# //// Balance, are gone from this branch (patches/v16_0/move_the_rules_and_balances_to_erpnext.py copies the balances over).
from erpnext.accounts.doctype.bank_account import bank_account as erpnext_bank_account


@frappe.whitelist(methods=["GET"])
@frappe.read_only()
def get_list(company: str, show_disabled: bool = False):
    # //// Neoffice — the accounts of the bank screen are for who may read a bank account. ERPNext's list lets through whoever
    # //// may only « select » one in a field (a seller, a buyer), who then read the company's accounts on /banking.
    frappe.has_permission("Bank Account", ptype="read", throw=True)

    bank_accounts = erpnext_bank_account.get_list(company, show_disabled)

    # //// Neoffice — added (01.10): what names the account's bank for its logo (logos.ts, findBankLogo), whatever the Bank
    # //// record is called: the BIC of the bank, and the IID of a Swiss or Liechtenstein IBAN (its 5th to 9th character). Not
    # //// the IBAN itself: the logo needs no more.
    ibans = dict(
        frappe.get_all(
            "Bank Account", filters={"name": ["in", [row.name for row in bank_accounts]]}, fields=["name", "iban"], as_list=True
        )
    ) if bank_accounts else {}
    for bank_account in bank_accounts:
        # //// Neoffice — the currency of the account comes with ERPNext's list, upstream read it here once more
        bank_account.bic = frappe.get_cached_value("Bank", bank_account.bank, "swift_number") if bank_account.bank else None
        # //// Neoffice — from the reading above: ERPNext's list does not carry the IBAN
        iban = (ibans.get(bank_account.name) or "").replace(" ", "").upper()
        bank_account.bank_iid = iban[4:9] if iban[:2] in ("CH", "LI") and iban[4:9].isdigit() else None

    return bank_accounts


@frappe.whitelist(methods=["GET"])
def get_closing_balance_as_per_statement(bank_account: str, date: str):
    """
        Get the closing balance as per statement for a bank account and date
    """
    # //// Neoffice — the balance document says nothing of who may read the bank account, so the list ERPNext reads let an
    # //// accountant limited to one company read the statement balance of another company's bank account.
    frappe.has_permission("Bank Account", ptype="read", doc=bank_account, throw=True)

    typed = erpnext_bank_account.get_closing_balance_as_per_statement(bank_account, date)

    # //// Neoffice — the statement file the bank sent carries its closing balance: when it is more recent than the one
    # //// somebody typed (or nobody typed any), it is the balance as per statement, and the answer says where it
    # //// comes from. Typing was the only way before, so the figure was empty until somebody did. A tie goes to the
    # //// typed one: a person's correction wins over the file of the same day.
    from mint.apis.statement_follow_up import latest_file_balance

    from_file = latest_file_balance(bank_account, date)
    # //// Neoffice — ERPNext answers « no balance » by an empty date
    if from_file and (not typed["date"] or getdate(from_file.date) > getdate(typed["date"])):
        return {
            "balance": from_file.balance,
            "date": from_file.date,
            "source": "file",
            "statement_import": from_file.name,
        }
    # //// Neoffice — ERPNext's answer, naming where the figure comes from (nothing typed, no file: the same empty answer).
    return {**typed, "source": "typed" if typed["date"] else None}
