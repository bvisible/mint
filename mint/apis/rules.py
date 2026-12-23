import frappe
# //// Neoffice — `regex`, no longer `re`: the search of a pattern takes a time limit (see _matches_description_pattern).
import regex

# //// Neoffice — the time one pattern may take on one line, as in ERPNext 16 (frappe/erpnext 90090be70e).
DESCRIPTION_PATTERN_TIMEOUT = 0.1  # seconds

# //// Neoffice — the name of the pass in the queue. Not the one ERPNext 16 gives to the pass of its own rules: a site that
# //// has both would drop ours for theirs.
RULE_EVALUATION_JOB = "bank_reconciliation_rule_evaluation"

def scheduler_run_rule_evaluation():

    automatically_run_rules_on_unreconciled_transactions = frappe.db.get_single_value("Mint Settings", "automatically_run_rules_on_unreconciled_transactions")

    if automatically_run_rules_on_unreconciled_transactions:
        # //// Neoffice — queued like the pass someone asks for (upstream ran it here): the two never run together.
        _queue_rule_evaluation()

@frappe.whitelist(methods=["POST"])
def run_rule_evaluation(force_evaluate=False):
    # //// Neoffice — the job below writes the matched rule on every unreconciled bank transaction with raw
    # //// queries, and any logged-in account could start it. Whoever starts it may write bank transactions.
    frappe.has_permission("Bank Transaction", ptype="write", throw=True)
    # //// Neoffice — one pass at a time (see _queue_rule_evaluation); upstream queued one more at every request.
    _queue_rule_evaluation(force_evaluate)

# //// Neoffice — added function (frappe/erpnext bbd67137e1).
def _queue_rule_evaluation(force_evaluate=False):
    """
    Queue a pass of the rules, unless the same one is queued or at work already: a pass covers every transaction.

    The pass that reads again what was evaluated has its own name, so that it is not dropped because an ordinary one waits.
    """
    frappe.enqueue(
        method=_run_rule_evaluation,
        force_evaluate=force_evaluate,
        job_id=f"{RULE_EVALUATION_JOB}_forced" if force_evaluate else RULE_EVALUATION_JOB,
        deduplicate=True,
    )

# //// Neoffice — added function around upstream's pass, renamed _evaluate_transactions. ERPNext 16 reads the transactions
# //// once: a line imported while a pass is at work is not in its list, and the request made for it is dropped, so it would
# //// wait for the next pass. This one comes back until nothing is left.
def _run_rule_evaluation(force_evaluate=False):
    evaluated = _evaluate_transactions(force_evaluate)
    while evaluated:
        # the lines imported since the first read are only seen by a new transaction
        frappe.db.commit()  # nosemgrep: frappe-manual-commit -- a background job, between two whole passes
        evaluated = _evaluate_transactions()

def _evaluate_transactions(force_evaluate=False):
    """
    Run the rule evaluation for all bank transactions

    If force evaluate is set to True, then transactions that were previously evaluated will be evaluated again.

    Returns the number of transactions evaluated.
    """
    rules = frappe.get_all("Mint Bank Transaction Rule", fields=["name"], order_by="priority asc")

    if not rules:
        # //// Neoffice — 0, upstream returned nothing: _run_rule_evaluation reads the count.
        return 0

    filters = {
        "status": "Unreconciled",
        "docstatus": 1
    }

    if not force_evaluate:
        filters["is_rule_evaluated"] = 0

    unreconciled_transactions = frappe.get_all("Bank Transaction", 
                                               filters=filters, 
                                               fields=["name", "bank_account","company", "date", "withdrawal", "deposit", "description", "reference_number"])
    
    if not unreconciled_transactions:
        # //// Neoffice — 0, as above.
        return 0
    
    rule_docs = []

    for rule in rules:
        rule_doc = frappe.get_doc("Mint Bank Transaction Rule", rule.name)
        rule_docs.append(rule_doc)
    
    # Run evaluation for each transaction
    for transaction in unreconciled_transactions:
        evaluate_transaction(transaction, rule_docs)

    # //// Neoffice — the count is returned (upstream returned nothing): _run_rule_evaluation comes back until it is 0.
    return len(unreconciled_transactions)

# //// Neoffice — added function (frappe/erpnext 90090be70e). Upstream searched with `re`, which has no time limit: one slow
# //// pattern held the worker for the whole pass. It also put the pattern in small letters first, which changes what it
# //// says (\D, no digit, was read \d, a digit).
def _matches_description_pattern(rule, pattern, transaction):
    try:
        return bool(regex.search(
            pattern, transaction.description or "", flags=regex.IGNORECASE, timeout=DESCRIPTION_PATTERN_TIMEOUT
        ))
    except TimeoutError:
        # said once for the rule in a pass, not once per transaction
        if not rule.flags.pattern_timed_out:
            rule.flags.pattern_timed_out = True
            frappe.log_error(
                "Bank rule pattern timed out",
                f"Rule {rule.name}: the pattern {pattern!r} took more than {DESCRIPTION_PATTERN_TIMEOUT} s on Bank Transaction"
                f" {transaction.name}. It counts as not found, here and on every transaction where it is too slow.",
            )
        return False

def evaluate_transaction(transaction, rule_docs):

    matched_rule = None

    for rule in rule_docs:

        if rule.company != transaction.company:
            continue

        # Run the rules

        # Type rule - we continue searching for a rule if the transaction type does not match
        if rule.transaction_type == "Withdrawal":
            if transaction.withdrawal == 0.0:
                continue
        
        if rule.transaction_type == "Deposit":
            if transaction.deposit == 0.0:
                continue
        
        amount = transaction.withdrawal or transaction.deposit
        if rule.min_amount and amount < rule.min_amount:
            continue
        
        if rule.max_amount and amount > rule.max_amount:
            continue
        
        # Description rule
        for rule_desc_rule in rule.description_rules:
            desc = (transaction.description or "").lower()
            value = (rule_desc_rule.value or "").lower()
            # If we find a match - we can assign the rule to the transaction because type and amount matches
            if rule_desc_rule.check == "Contains":
                if value in desc:
                    matched_rule = rule
                    break
            
            if rule_desc_rule.check == "Starts With":
                if desc.startswith(value):
                    matched_rule = rule
                    break
            
            if rule_desc_rule.check == "Ends With":
                if desc.endswith(value):
                    matched_rule = rule
                    break
            
            if rule_desc_rule.check == "Regex":
                # //// Neoffice — the search has a time limit (see _matches_description_pattern).
                if _matches_description_pattern(rule, rule_desc_rule.value or "", transaction):
                    matched_rule = rule
                    break
        
        if matched_rule:
            break
        
    frappe.db.set_value("Bank Transaction", transaction.name, {
        "is_rule_evaluated": 1,
        "matched_rule": matched_rule.name if matched_rule else None
    })
        
