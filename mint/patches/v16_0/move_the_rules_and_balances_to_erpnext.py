# //// Neoffice — added file (no upstream equivalent).
"""What a company kept in Mint on Frappe 15 goes to the documents of ERPNext 16, which are the ones the bank screen reads.

ERPNext 16 took Mint's bank module in under other names. Without this, a company opens the bank after the move and finds no
rule, no typed balance, no past import and the settings of a new site. Moved here: the rules with their conditions and
accounts, the rule each bank line matched, the balances typed by hand, the list of the imported files, two settings, and
where the links of the company's own pages lead. Then the four fields Mint had added on ERPNext's documents leave: three
are standard fields now, and each was there twice (neoffice-maintenance#2280).

The documents of Mint left this branch, so their tables are read as tables. Frappe removes the definition of a document
whose files are gone at the end of the migration and never drops its table: what is copied here stays readable there.

The rows are written as they are, without the checks ERPNext makes when somebody types one: a rule it would refuse today (a
formula, an account of another company) is worth more on the screen, where it can be corrected, than lost. Such a rule is
named in the Error Log. It can be played again: what is there already is left alone.
"""

import re

import frappe
from frappe.utils import cint

RULE, CONDITION, ACCOUNT = (
	"Mint Bank Transaction Rule",
	"Mint Bank Transaction Description Rules",
	"Mint Transaction Rule Accounts",
)
BALANCE = "Mint Bank Statement Balance"
IMPORT_LOG = "Mint Bank Statement Import Log"
SETTINGS = "Mint Settings"

WRITTEN_BY = ("owner", "creation", "modified_by", "modified")

# setting: (what Mint did when nobody had chosen, what ERPNext ships)
SETTINGS_OF_BOTH = {
	"transfer_match_days": (4, 3),
	"automatically_run_rules_on_unreconciled_transactions": (0, 1),
}

# where a page of the desk keeps a link: (document, the field of its address)
LINKS = (
	("Workspace Shortcut", "url"),
	("Workspace Link", "url"),
	("Workspace Sidebar Item", "url"),
	("Desktop Icon", "link"),
)
NOW = {
	RULE: "Bank Transaction Rule",
	BALANCE: "Bank Account Balance",
	IMPORT_LOG: "Bank Statement Import Log",
}

OUR_FIELDS = (
	("Bank Transaction", "is_rule_evaluated"),
	("Bank Transaction", "matched_rule"),
	("Bank Account", "is_credit_card"),
	("Bank Transaction Payments", "reconciliation_type"),
)


def execute():
	copy_the_rules()
	copy_the_rule_of_each_bank_line()
	copy_the_typed_balances()
	copy_the_list_of_imports()
	copy_the_settings()
	point_the_links_of_the_desk()
	remove_our_fields()


def _rows(doctype, order_by="creation"):
	if not frappe.db.table_exists(doctype, cached=False):
		return []
	table = frappe.qb.DocType(doctype)
	return frappe.qb.from_(table).select("*").orderby(table[order_by]).run(as_dict=True)


def _copy(doctype, old, fields, **values):
	"""A document of ERPNext under the name of the old one, with its author and its dates; nothing is written yet."""
	doc = frappe.new_doc(doctype)
	doc.update({field: old.get(field) for field in fields})
	doc.update(values)
	doc.name = old.name
	for field in WRITTEN_BY:
		doc.set(field, old.get(field))
	return doc


def _fields_of(doctype):
	return [df.fieldname for df in frappe.get_meta(doctype).get("fields") if df.fieldtype not in frappe.model.no_value_fields]


def copy_the_rules():
	parts = {}
	for table, fieldname in ((CONDITION, "description_rules"), (ACCOUNT, "accounts")):
		for row in _rows(table, order_by="idx"):
			parts.setdefault((row.parent, fieldname), []).append(row)

	to_correct = []
	for old in _rows(RULE, order_by="priority"):
		if frappe.db.exists("Bank Transaction Rule", old.name):
			continue
		rule = _copy("Bank Transaction Rule", old, _fields_of("Bank Transaction Rule"))
		for fieldname in ("description_rules", "accounts"):
			fields = _fields_of(rule.meta.get_field(fieldname).options)
			for row in parts.get((old.name, fieldname), []):
				rule.append(fieldname, {field: row.get(field) for field in fields})
		rule.db_insert()
		for row in rule.get_all_children():
			row.db_insert()
		try:
			rule.validate()
		except frappe.ValidationError as refusal:
			to_correct.append(f"{rule.name}: {refusal}")
			frappe.clear_last_message()

	if to_correct:
		frappe.log_error("Bank rules to correct after the move to Frappe 16", "\n".join(to_correct))


def copy_the_rule_of_each_bank_line():
	if not frappe.db.has_column("Bank Transaction", "matched_rule"):
		return
	line, rule = frappe.qb.DocType("Bank Transaction"), frappe.qb.DocType("Bank Transaction Rule")
	(
		frappe.qb.update(line)
		.set(line.matched_transaction_rule, line.matched_rule)
		.where(line.matched_rule.isin(frappe.qb.from_(rule).select(rule.name)))
		.where(line.matched_transaction_rule.isnull() | (line.matched_transaction_rule == ""))
	).run()


def copy_the_typed_balances():
	# Mint let two figures stand for one day; ERPNext holds one: the one written last, which is the one Mint showed
	last = {}
	for old in _rows(BALANCE, order_by="modified"):
		last[(old.bank_account, old.date)] = old

	for (bank_account, date), old in last.items():
		if not frappe.db.exists("Bank Account", bank_account):
			continue
		if frappe.db.exists("Bank Account Balance", {"bank_account": bank_account, "date": date}):
			continue
		company = frappe.db.get_value("Bank Account", bank_account, "company")
		_copy("Bank Account Balance", old, ("bank_account", "date", "balance"), company=company).db_insert()


def copy_the_list_of_imports():
	fields = ("bank_account", "number_of_transactions", "closing_balance", "start_date", "end_date", "file")
	for old in _rows(IMPORT_LOG):
		if frappe.db.exists("Bank Statement Import Log", old.name):
			continue
		account = frappe.db.get_value("Bank Account", old.bank_account, "account")
		currency = frappe.db.get_value("Account", account, "account_currency") if account else None
		_copy("Bank Statement Import Log", old, fields, status="Completed", currency=currency).db_insert()
	# the files follow: one attached to a document that no longer exists can be opened by nobody
	frappe.db.set_value(
		"File",
		{"attached_to_doctype": IMPORT_LOG},
		"attached_to_doctype",
		"Bank Statement Import Log",
		update_modified=False,
	)


def copy_the_settings():
	table = frappe.qb.DocType("Singles")
	chosen = dict(frappe.qb.from_(table).select(table.field, table.value).where(table.doctype == SETTINGS).run())
	for field, (ours, theirs) in SETTINGS_OF_BOTH.items():
		# 0 is nobody's choice there: the move saves Accounts Settings, which writes 0 in every field born that day
		if cint(frappe.db.get_single_value("Accounts Settings", field)) not in (0, theirs):
			continue  # somebody chose on ERPNext's side already
		value = ours if chosen.get(field) in (None, "") else cint(chosen[field])
		frappe.db.set_single_value("Accounts Settings", field, value)


def point_the_links_of_the_desk():
	"""A link to a document that left is hidden by the desk without a word. The old address still opens the bank, but on a
	page of its own: only the new one is known as the tab of the Finance space."""
	for doctype, address in LINKS:
		if not frappe.db.table_exists(doctype, cached=False):
			continue
		for old, now in NOW.items():
			frappe.db.set_value(doctype, {"link_to": old}, "link_to", now, update_modified=False)
		for row in frappe.get_all(doctype, filters={address: ["like", "/mint%"]}, fields=["name", f"{address} as address"]):
			moved = re.sub(r"^/mint(?=[/?#]|$)", "/banking", row.address)
			if moved != row.address:
				frappe.db.set_value(doctype, row.name, address, moved, update_modified=False)


def remove_our_fields():
	for doctype, fieldname in OUR_FIELDS:
		standard = frappe.db.exists("DocField", {"parent": doctype, "fieldname": fieldname})
		if not standard and fieldname != "matched_rule":
			continue  # ERPNext does not ship it on this site: ours is the only one
		# the row alone: the column is the standard field's now, and so are the settings a person made on the field, which
		# deleting the Custom Field as a document would take away
		frappe.db.delete("Custom Field", {"dt": doctype, "fieldname": fieldname})
		frappe.clear_cache(doctype=doctype)
