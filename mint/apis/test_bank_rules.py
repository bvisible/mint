# //// Neoffice — added file (no upstream equivalent).
# ////
# //// WHAT A BANK RULE MAY HOLD, HOW LONG IT MAY SEARCH, AND HOW MANY PASSES RUN AT ONCE.
# ////
# //// ERPNext 16 corrected three things in its bank rules that our copy of them never received, upstream Mint being
# //// archived: the amount of a line is read as a calculation (frappe/erpnext 2cb577b912), the search of a pattern has a
# //// time limit (90090be70e), one pass of the rules runs at a time (bbd67137e1). Each test was red before.

import json
import re
import time
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.tests.roles import as_role
from frappe.tests.utils import FrappeTestCase

from mint.apis import rules

CASES = json.loads(Path(__file__).with_name("amount_formula_cases.json").read_text())
SCREEN = Path(__file__).parents[2] / "frontend" / "src"
RULE = "Mint Bank Transaction Rule"
# A pattern that tries every way to cut a run of letters: the time doubles every other letter, without end in practice.
SLOW_PATTERN, SLOW_TEXT = r"(a|aa)+$", "a" * 34 + "!"


class TestTheAmountOfARulesLine(FrappeTestCase):
	"""Played by the head accountant: the rights of our instances leave the rules to that role and to the client's admin."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.company = frappe.db.get_value("Bank Transaction", {"docstatus": 1}, "company")
		cls.accounts = frappe.get_all(
			"Account", filters={"company": cls.company, "is_group": 0, "disabled": 0}, pluck="name", limit=2
		)

	def _rule(self, debit="", credit="", **fields):
		return frappe.get_doc(
			{
				"doctype": RULE,
				"rule_name": f"Test rule {frappe.generate_hash(length=8)}",
				"company": self.company,
				"transaction_type": "Any",
				"classify_as": "Bank Entry",
				"bank_entry_type": "Multiple Accounts",
				"account": self.accounts[0],
				"description_rules": [{"check": "Contains", "value": "never found in a line"}],
				"accounts": [
					{"account": self.accounts[0], "debit": debit, "credit": credit},
					{"account": self.accounts[1]},
				],
				**fields,
			}
		)

	def test_a_head_accountant_saves_every_calculation(self):
		with as_role("head_accountant"):
			for formula, _amount, _result in CASES["calculations"]:
				with self.subTest(formula=formula):
					self.assertTrue(self._rule(debit=formula).insert().name)
					self.assertTrue(self._rule(credit=formula).insert().name)

	def test_what_is_not_a_calculation_is_refused_at_the_save(self):
		with as_role("head_accountant"):
			for formula in CASES["refused"]:
				for side in ("debit", "credit"):
					with self.subTest(formula=formula, side=side), self.assertRaises(frappe.ValidationError):
						self._rule(**{side: formula}).insert()

	def test_the_lines_kept_by_a_rule_of_one_account_are_read_too(self):
		"""The screen still shows them, and they serve again the day the rule is given several accounts."""
		with as_role("head_accountant"), self.assertRaises(frappe.ValidationError):
			self._rule(debit="round(transaction_amount)", bank_entry_type="Single Account").insert()

	def test_a_change_of_the_line_alone_is_read_too(self):
		with as_role("head_accountant"):
			rule = self._rule(debit="transaction_amount * 0.5").insert()
			with self.assertRaises(frappe.ValidationError):
				frappe.call(
					"frappe.client.set_value",
					doctype="Mint Transaction Rule Accounts",
					name=rule.accounts[0].name,
					fieldname="debit",
					value="round(transaction_amount)",
				)

	def test_a_rule_that_splits_needs_no_account_of_its_own(self):
		with as_role("head_accountant"):
			self.assertTrue(self._rule(debit="transaction_amount * 0.5", account=None).insert().name)

	def test_an_account_of_another_company_is_refused_on_a_line(self):
		other = frappe.db.get_value("Account", {"company": ["!=", self.company], "is_group": 0}, "name")
		if not other:
			self.skipTest("one company on this site")
		rule = self._rule(debit="200")
		rule.accounts[1].account = other
		with as_role("head_accountant"), self.assertRaises(frappe.ValidationError):
			rule.insert()

	def test_no_screen_runs_a_text_as_code(self):
		run_as_code = re.compile(r"\beval\s*\(|\bnew\s+Function\b")
		found = [
			f"{path.relative_to(SCREEN)}:{number}"
			for path in sorted(SCREEN.rglob("*.ts*"))
			for number, line in enumerate(path.read_text().splitlines(), 1)
			if run_as_code.search(line)
		]
		self.assertTrue(SCREEN.is_dir())
		self.assertEqual(found, [])


class TestTheSearchOfAPattern(FrappeTestCase):
	def _matched(self, pattern, description):
		"""The rule `evaluate_transaction` writes on the line, without a line nor a rule in the database."""
		rule = frappe.get_doc(
			{
				"doctype": RULE,
				"name": "A rule",
				"company": "A company",
				"transaction_type": "Any",
				"description_rules": [{"check": "Regex", "value": pattern}],
			}
		)
		line = frappe._dict(
			name="A line", company="A company", withdrawal=0.0, deposit=10.0, description=description
		)
		with patch.object(frappe.db, "set_value") as written, patch.object(frappe, "log_error") as logged:
			for _ in range(3):
				rules.evaluate_transaction(line, [rule])
		self.logged = logged.call_count
		return written.call_args.args[2]["matched_rule"]

	def test_a_pattern_is_found_whatever_the_case(self):
		self.assertEqual(self._matched(r"inv-\d+", "Payment INV-12345"), "A rule")
		self.assertIsNone(self._matched(r"inv-\d+", "Payment of an invoice"))
		self.assertEqual(self.logged, 0)

	def test_a_class_written_in_capitals_keeps_its_meaning(self):
		"""The pattern was put in small letters before the search: \\D (no digit) was read \\d (a digit)."""
		self.assertEqual(self._matched(r"^ref \D+$", "REF ACME"), "A rule")
		self.assertIsNone(self._matched(r"^ref \D+$", "REF 12345"))

	def test_a_search_without_end_is_cut_and_counts_as_not_found(self):
		start = time.monotonic()
		self.assertIsNone(self._matched(SLOW_PATTERN, SLOW_TEXT))
		self.assertLess(time.monotonic() - start, 2)
		self.assertEqual(self.logged, 1, "said once for the rule, not once per line")
		self.assertEqual(self._matched(SLOW_PATTERN, "aaaa"), "A rule")


class TestOnePassAtATime(FrappeTestCase):
	def _queued(self, start):
		with patch.object(frappe, "enqueue") as enqueue:
			start()
		self.assertEqual(enqueue.call_count, 1)
		return enqueue.call_args.kwargs

	def test_a_pass_already_queued_is_not_queued_again(self):
		with as_role("accountant"):
			asked = self._queued(rules.run_rule_evaluation)
			forced = self._queued(lambda: rules.run_rule_evaluation(force_evaluate=True))
		self.assertTrue(asked["deduplicate"] and forced["deduplicate"])
		self.assertTrue(asked["job_id"] and forced["job_id"])
		# a pass that reads every line again is not dropped because an ordinary one waits
		self.assertNotEqual(asked["job_id"], forced["job_id"])

	def test_the_hourly_pass_takes_the_same_place_in_the_queue(self):
		with as_role("accountant"):
			asked = self._queued(rules.run_rule_evaluation)
		with patch.object(frappe.db, "get_single_value", return_value=1):
			hourly = self._queued(rules.scheduler_run_rule_evaluation)
		self.assertTrue(hourly["deduplicate"])
		self.assertEqual(hourly["job_id"], asked["job_id"])

	def test_a_line_that_arrives_during_a_pass_is_read_by_it(self):
		"""The request made for it is dropped, a pass being at work: that pass has to come back for it."""
		waiting = {"status": "Unreconciled", "docstatus": 1}
		first, late = frappe.get_all("Bank Transaction", filters=waiting, pluck="name", limit=2)
		company = frappe.db.get_value("Bank Transaction", first, "company")
		account = frappe.db.get_value("Account", {"company": company, "is_group": 0}, "name")
		frappe.get_doc(
			{
				"doctype": RULE,
				"rule_name": f"Test rule {frappe.generate_hash(length=8)}",
				"company": company,
				"transaction_type": "Any",
				"classify_as": "Bank Entry",
				"bank_entry_type": "Single Account",
				"account": account,
				"description_rules": [{"check": "Contains", "value": "never found in a line"}],
			}
		).insert()
		frappe.db.set_value("Bank Transaction", waiting, "is_rule_evaluated", 1)
		frappe.db.set_value("Bank Transaction", first, "is_rule_evaluated", 0)
		evaluate = rules.evaluate_transaction

		def the_late_line_arrives(transaction, rule_docs):
			evaluate(transaction, rule_docs)
			if transaction.name == first:
				frappe.db.set_value("Bank Transaction", late, "is_rule_evaluated", 0)

		with patch.object(rules, "evaluate_transaction", the_late_line_arrives), patch.object(frappe.db, "commit"):
			rules._run_rule_evaluation()
		self.assertEqual(frappe.db.count("Bank Transaction", {**waiting, "is_rule_evaluated": 0}), 0)
