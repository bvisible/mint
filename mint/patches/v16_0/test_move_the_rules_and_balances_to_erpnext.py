# //// Neoffice — added file (no upstream equivalent).
# ////
# //// A COMPANY THAT MOVES TO FRAPPE 16 FINDS ITS BANK AS IT LEFT IT.
# ////
# //// The tables of Frappe 15 are laid as they were (their documents left this app), with what a company really holds: rules
# //// with conditions and several accounts, one ERPNext would refuse today, a rule matched on a line, two figures typed for
# //// one day, a past import with its file, settings chosen or never chosen, the four fields we had added. Then the patch.

import contextlib

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt, getdate

from mint.patches.v16_0 import move_the_rules_and_balances_to_erpnext as patch

ROW = "`name` varchar(140) primary key, `creation` datetime(6), `modified` datetime(6), `modified_by` varchar(140), `owner` varchar(140), `docstatus` tinyint default 0, `idx` int default 0"
CHILD = "`parent` varchar(140), `parentfield` varchar(140), `parenttype` varchar(140)"
TABLES = {
	patch.RULE: "`rule_name` varchar(140), `transaction_type` varchar(140), `min_amount` decimal(21,9) default 0, `max_amount` decimal(21,9) default 0, `rule_description` text, `classify_as` varchar(140), `account` varchar(140), `party_type` varchar(140), `party` varchar(140), `priority` int default 0, `company` varchar(140), `bank_entry_type` varchar(140)",
	patch.CONDITION: f"`check` varchar(140), `value` text, {CHILD}",
	patch.ACCOUNT: f"`account` varchar(140), `party_type` varchar(140), `party` varchar(140), `debit` varchar(140), `credit` varchar(140), `user_remark` text, {CHILD}",
	patch.BALANCE: "`bank_account` varchar(140), `date` date, `balance` decimal(21,9) default 0",
	patch.IMPORT_LOG: "`bank_account` varchar(140), `number_of_transactions` int default 0, `closing_balance` decimal(21,9) default 0, `start_date` date, `end_date` date, `file` text",
}
WROTE = {"owner": "Administrator", "modified_by": "Administrator", "creation": "2026-01-05 08:00:00", "modified": "2026-01-05 08:00:00"}


class TestACompanyFindsItsBankAsItLeftIt(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		# creating a table ends the transaction: all of them first, nothing is written yet
		cls.laid = [doctype for doctype in TABLES if not frappe.db.table_exists(doctype, cached=False)]
		for doctype in cls.laid:
			frappe.db.sql_ddl(f"create table `tab{doctype}` ({ROW}, {TABLES[doctype]})")
		cls.column = not frappe.db.has_column("Bank Transaction", "matched_rule")
		if cls.column:
			frappe.db.sql_ddl("alter table `tabBank Transaction` add column `matched_rule` varchar(140)")
			frappe.client_cache.delete_value("table_columns::tabBank Transaction")

		account = frappe.get_all(
			"Bank Account", filters={"account": ["is", "set"], "company": ["is", "set"]}, fields=["name", "account", "company"], limit=1
		)[0]
		cls.bank_account, cls.bank, cls.company = account.name, account.account, account.company
		cls.expense, cls.other = frappe.get_all(
			"Account", filters={"company": cls.company, "root_type": "Expense", "is_group": 0}, pluck="name", limit=2
		)

	@classmethod
	def tearDownClass(cls):
		frappe.db.rollback()
		for doctype in cls.laid:
			frappe.db.sql_ddl(f"drop table if exists `tab{doctype}`")
		if cls.column:
			frappe.db.sql_ddl("alter table `tabBank Transaction` drop column `matched_rule`")
			frappe.client_cache.delete_value("table_columns::tabBank Transaction")
		super().tearDownClass()

	def setUp(self):
		# a site that comes from Frappe 15 (a copy of our work site) has rows of its own: these tests count only theirs
		for doctype in TABLES:
			frappe.db.sql(f"delete from `tab{doctype}`")
		for doctype in ("Bank Transaction Rule", "Bank Account Balance", "Bank Statement Import Log"):
			frappe.db.delete(doctype)

	def _lay(self, doctype, name, **values):
		row = {"name": name, **WROTE, **values}
		columns = ", ".join(f"`{column}`" for column in row)
		frappe.db.sql(f"insert into `tab{doctype}` ({columns}) values ({', '.join(['%s'] * len(row))})", tuple(row.values()))

	def _rule(self, name, conditions=(("Contains", "RENT"),), accounts=(), **values):
		values = {"transaction_type": "Withdrawal", "classify_as": "Bank Entry", "bank_entry_type": "Single Account", "company": self.company, "account": self.expense, "priority": 1, **values}
		self._lay(patch.RULE, name, rule_name=name, **values)
		for idx, (check, value) in enumerate(conditions, 1):
			self._lay(patch.CONDITION, f"{name}-c{idx}", idx=idx, check=check, value=value, parent=name, parentfield="description_rules", parenttype=patch.RULE)
		for idx, row in enumerate(accounts, 1):
			self._lay(patch.ACCOUNT, f"{name}-a{idx}", idx=idx, parent=name, parentfield="accounts", parenttype=patch.RULE, **row)

	def _bank_line(self, matched_rule=None):
		line = frappe.get_doc(
			{
				"doctype": "Bank Transaction",
				"date": "2026-01-05",
				"bank_account": self.bank_account,
				"currency": frappe.get_cached_value("Account", self.bank, "account_currency"),
				"withdrawal": 1200,
				"description": "RENT JANUARY",
			}
		).insert()
		line.submit()
		frappe.db.sql("update `tabBank Transaction` set matched_rule = %s where name = %s", (matched_rule, line.name))
		return line.name

	def test_a_rule_arrives_whole_and_works(self):
		self._rule("Rent", conditions=(("Contains", "RENT"), ("Regex", "JAN|FEB")), min_amount=100, max_amount=5000, rule_description="The office", priority=2)
		self._rule(
			"Split",
			conditions=(("Starts With", "INSURANCE"),),
			accounts=({"account": self.expense, "debit": "transaction_amount * 0.4"}, {"account": self.other, "user_remark": "the rest"}),
			bank_entry_type="Multiple Accounts",
			account=None,
			priority=1,
		)

		patch.execute()

		rent = frappe.get_doc("Bank Transaction Rule", "Rent")
		self.assertEqual(
			(rent.rule_name, rent.company, rent.transaction_type, rent.classify_as, rent.account, rent.priority, flt(rent.min_amount), flt(rent.max_amount), rent.rule_description),
			("Rent", self.company, "Withdrawal", "Bank Entry", self.expense, 2, 100.0, 5000.0, "The office"),
		)
		self.assertEqual([(row.check, row.value) for row in rent.description_rules], [("Contains", "RENT"), ("Regex", "JAN|FEB")])
		self.assertEqual((rent.owner, str(rent.creation)[:10]), ("Administrator", "2026-01-05"))
		split = frappe.get_doc("Bank Transaction Rule", "Split")
		self.assertEqual([(row.account, row.debit or None, row.user_remark) for row in split.accounts], [(self.expense, "transaction_amount * 0.4", None), (self.other, None, "the rest")])
		self.assertEqual(frappe.get_all("Bank Transaction Rule", order_by="priority", pluck="name"), ["Split", "Rent"])
		# what arrived is a document of ERPNext like another: it is saved, and its engine matches a line with it
		rent.save()
		split.save()
		self.assertTrue(rent.evaluate_rule(frappe.get_doc("Bank Transaction", self._bank_line())))

	def test_a_rule_erpnext_would_refuse_is_kept_and_named(self):
		self._rule("Old formula", accounts=({"account": self.expense, "debit": "transaction_amount ** 2"}, {"account": self.other}), bank_entry_type="Multiple Accounts")
		self._rule("Good one", priority=2)
		before = frappe.db.count("Error Log")

		patch.execute()

		self.assertEqual(set(frappe.get_all("Bank Transaction Rule", pluck="name")), {"Old formula", "Good one"})
		self.assertEqual(frappe.db.count("Error Log"), before + 1)
		said = frappe.get_last_doc("Error Log")
		self.assertIn("Old formula", said.error)
		self.assertNotIn("Good one", said.error)

	def test_the_rule_of_each_line_follows(self):
		self._rule("Rent")
		matched, plain, orphan = self._bank_line("Rent"), self._bank_line(), self._bank_line("Deleted long ago")

		patch.execute()

		rules = {name: frappe.db.get_value("Bank Transaction", name, "matched_transaction_rule") or None for name in (matched, plain, orphan)}
		self.assertEqual(rules, {matched: "Rent", plain: None, orphan: None})

	def test_two_figures_of_one_day_leave_the_last_one_written(self):
		self._lay(patch.BALANCE, "B1", bank_account=self.bank_account, date="2026-01-31", balance=100, modified="2026-02-01 08:00:00")
		self._lay(patch.BALANCE, "B2", bank_account=self.bank_account, date="2026-01-31", balance=250.55, modified="2026-02-02 08:00:00")
		self._lay(patch.BALANCE, "B3", bank_account=self.bank_account, date="2026-02-28", balance=-40, modified="2026-01-01 08:00:00")
		self._lay(patch.BALANCE, "B4", bank_account="An account that is gone", date="2026-02-28", balance=1)

		patch.execute()

		rows = frappe.get_all("Bank Account Balance", fields=["bank_account", "date", "balance", "company"], order_by="date")
		self.assertEqual(
			[(row.bank_account, row.date, flt(row.balance, 2), row.company) for row in rows],
			[
				(self.bank_account, getdate("2026-01-31"), 250.55, self.company),
				(self.bank_account, getdate("2026-02-28"), -40.0, self.company),
			],
		)

	def test_the_list_of_past_imports_and_their_files_follow(self):
		self._lay(patch.IMPORT_LOG, "LOG1", bank_account=self.bank_account, number_of_transactions=12, closing_balance=-5, start_date="2026-01-01", end_date="2026-01-31", file="/private/files/january.csv")
		attached = frappe.get_doc({"doctype": "File", "file_name": "zz-january.csv", "is_private": 1, "content": "Date,Amount\n"}).insert()
		attached.db_set({"attached_to_doctype": patch.IMPORT_LOG, "attached_to_name": "LOG1"})

		patch.execute()

		log = frappe.get_doc("Bank Statement Import Log", "LOG1")
		self.assertEqual(
			(log.status, log.number_of_transactions, flt(log.closing_balance), str(log.start_date), str(log.end_date), log.file, str(log.creation)[:10]),
			("Completed", 12, -5.0, "2026-01-01", "2026-01-31", "/private/files/january.csv", "2026-01-05"),
		)
		self.assertEqual(frappe.db.get_value("File", attached.name, "attached_to_doctype"), "Bank Statement Import Log")

	def _settings(self, days, automatic, erpnext_days=3, erpnext_automatic=1):
		frappe.db.delete("Singles", {"doctype": patch.SETTINGS})
		for field, value in (("transfer_match_days", days), ("automatically_run_rules_on_unreconciled_transactions", automatic)):
			if value is not None:
				frappe.db.sql("insert into `tabSingles` (doctype, field, value) values (%s, %s, %s)", (patch.SETTINGS, field, value))
		frappe.db.set_single_value("Accounts Settings", {"transfer_match_days": erpnext_days, "automatically_run_rules_on_unreconciled_transactions": erpnext_automatic})
		patch.execute()
		return tuple(
			frappe.db.get_single_value("Accounts Settings", field)
			for field in ("transfer_match_days", "automatically_run_rules_on_unreconciled_transactions")
		)

	def test_the_bank_behaves_as_it_did(self):
		self.assertEqual(self._settings(7, 1), (7, 1), "what the company had chosen")
		self.assertEqual(self._settings(0, 0), (0, 0), "0 is a choice: the same day only")
		self.assertEqual(self._settings(None, None), (4, 0), "nothing chosen: what Mint did then, not what ERPNext does")
		self.assertEqual(self._settings(7, 1, erpnext_days=10), (10, 1), "chosen in ERPNext's settings already")

	def test_a_zero_written_by_the_move_is_nobodys_choice(self):
		# the move from Frappe 15 saves Accounts Settings, which writes 0 in every field born that day: read as a choice, it
		# would match a transfer on its own day only, and leave the rules off at a company that had them on
		self.assertEqual(self._settings(4, 1, erpnext_days=0, erpnext_automatic=0), (4, 1))
		self.assertEqual(self._settings(None, None, erpnext_days=0, erpnext_automatic=0), (4, 0))
		self.assertEqual(self._settings(0, 0, erpnext_days=0, erpnext_automatic=0), (0, 0), "0 chosen in Mint stays 0")

	def test_the_links_of_a_companys_own_page_lead_to_the_same_place(self):
		page = frappe.get_doc(
			{
				"doctype": "Workspace",
				"label": "ZZ Our bank",
				"title": "ZZ Our bank",
				"public": 1,
				"module": "Accounts",
				"content": "[]",
				"shortcuts": [
					{"type": "URL", "label": "Bank", "url": "/banking"},
					{"type": "URL", "label": "Statement", "url": "/banking"},
					{"type": "URL", "label": "Not ours", "url": "/banking"},
				],
				"links": [{"type": "Link", "label": "Rules", "link_type": "DocType", "link_to": "Bank Transaction Rule"}],
			}
		).insert()
		for row, url in zip(page.shortcuts, ("/mint", "/mint/statement-importer?embed=1", "/mint-condition"), strict=True):
			row.db_set("url", url)
		page.links[0].db_set("link_to", patch.RULE)

		patch.execute()

		page.reload()
		self.assertEqual([row.url for row in page.shortcuts], ["/banking", "/banking/statement-importer?embed=1", "/mint-condition"])
		self.assertEqual(page.links[0].link_to, "Bank Transaction Rule")

	def test_a_field_erpnext_ships_is_there_once(self):
		with self._fields_of_version_15():
			patch.execute()
			for doctype, fieldname in patch.OUR_FIELDS:
				with self.subTest(field=fieldname):
					self.assertFalse(frappe.db.exists("Custom Field", {"dt": doctype, "fieldname": fieldname}))
					fields = [df for df in frappe.get_meta(doctype, cached=False).fields if df.fieldname == fieldname]
					self.assertEqual(len(fields), 0 if fieldname == "matched_rule" else 1)
			# a choice made on the field stays: it is about the standard one now
			self.assertTrue(frappe.db.exists("Property Setter", {"doc_type": "Bank Account", "field_name": "is_credit_card"}))

	@contextlib.contextmanager
	def _fields_of_version_15(self):
		for doctype, fieldname in patch.OUR_FIELDS:
			frappe.db.delete("Custom Field", {"dt": doctype, "fieldname": fieldname})
			field = frappe.get_doc({"doctype": "Custom Field", "dt": doctype, "fieldname": fieldname, "label": fieldname, "fieldtype": "Check"})
			field.name = f"{doctype}-{fieldname}"
			field.db_insert()
		hidden = frappe.get_doc({"doctype": "Property Setter", "doctype_or_field": "DocField", "doc_type": "Bank Account", "field_name": "is_credit_card", "property": "hidden", "value": "1", "property_type": "Check"})
		hidden.name = "Bank Account-is_credit_card-hidden"
		if not frappe.db.exists("Property Setter", hidden.name):
			hidden.db_insert()
		try:
			yield
		finally:
			for doctype in {doctype for doctype, _fieldname in patch.OUR_FIELDS}:
				frappe.clear_cache(doctype=doctype)

	def test_played_again_it_changes_nothing(self):
		self._rule("Rent")
		self._lay(patch.BALANCE, "B1", bank_account=self.bank_account, date="2026-01-31", balance=100)
		self._lay(patch.IMPORT_LOG, "LOG1", bank_account=self.bank_account, file="/files/a.csv")
		patch.execute()
		frappe.db.set_value("Bank Transaction Rule", "Rent", "rule_description", "corrected since")
		frappe.db.set_value("Bank Account Balance", {"bank_account": self.bank_account}, "balance", 777)

		patch.execute()

		self.assertEqual(frappe.db.get_value("Bank Transaction Rule", "Rent", "rule_description"), "corrected since")
		self.assertEqual(flt(frappe.db.get_value("Bank Account Balance", {"bank_account": self.bank_account}, "balance")), 777.0)
		self.assertEqual([frappe.db.count(doctype) for doctype in ("Bank Transaction Rule", "Bank Account Balance", "Bank Statement Import Log")], [1, 1, 1])

	def test_a_new_site_has_nothing_to_move(self):
		with self.subTest("no table at all"):
			real = frappe.db.table_exists
			frappe.db.table_exists = lambda doctype, cached=True: doctype not in TABLES and real(doctype, cached)
			try:
				patch.copy_the_rules()
				patch.copy_the_typed_balances()
				patch.copy_the_list_of_imports()
			finally:
				del frappe.db.table_exists
		self.assertEqual(frappe.db.count("Bank Transaction Rule"), 0)
