# //// Neoffice — on Frappe 16 the rules are ERPNext's (Bank Transaction Rule), and so is their engine: it stops a pattern that
# //// would never end, runs one evaluation at a time and refuses a formula that is not one. Upstream's own copy of it, which
# //// read Mint Bank Transaction Rule, is gone from this branch; the rules of a client are copied over by
# //// patches/v16_0/move_the_rules_and_balances_to_erpnext.py. The name stays: our imports call the engine through it.
from erpnext.accounts.doctype.bank_transaction_rule.bank_transaction_rule import run_rule_evaluation

__all__ = ["run_rule_evaluation"]
