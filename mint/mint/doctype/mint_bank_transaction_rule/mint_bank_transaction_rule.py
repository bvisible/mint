# Copyright (c) 2025, The Commit Company (Algocode Technologies Pvt. Ltd.) and contributors
# For license information, please see license.txt

import frappe
# //// Neoffice — `regex`, no longer `re`: a pattern is checked with what searches it (mint/apis/rules.py).
import regex
from frappe import _
from frappe.model.document import Document

# //// Neoffice — added imports (see validate_amount_formulas).
from frappe.utils import cstr
from mint.apis.amount_formula import is_amount_formula


class MintBankTransactionRule(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF
		from mint.mint.doctype.mint_bank_transaction_description_rules.mint_bank_transaction_description_rules import MintBankTransactionDescriptionRules
		from mint.mint.doctype.mint_transaction_rule_accounts.mint_transaction_rule_accounts import MintTransactionRuleAccounts

		account: DF.Link | None
		accounts: DF.Table[MintTransactionRuleAccounts]
		bank_entry_type: DF.Literal["Single Account", "Multiple Accounts"]
		classify_as: DF.Literal["Bank Entry", "Payment Entry", "Transfer"]
		company: DF.Link
		description_rules: DF.Table[MintBankTransactionDescriptionRules]
		max_amount: DF.Currency
		min_amount: DF.Currency
		party: DF.DynamicLink | None
		party_type: DF.Link | None
		priority: DF.Int
		rule_description: DF.SmallText | None
		rule_name: DF.Data
		transaction_type: DF.Literal["Any", "Withdrawal", "Deposit"]
	# end: auto-generated types

	
	def before_insert(self):
		"""Assign the next priority number for the new rule"""
		if not self.priority:
			# Get the highest priority for rules in the same company
			highest_priority = frappe.db.get_value(
				"Mint Bank Transaction Rule",
				filters={"company": self.company},
				fieldname="priority",
				order_by="priority DESC"
			)
			
			# Set priority to 1 if no rules exist, otherwise increment by 1
			self.priority = (highest_priority or 0) + 1
	
	def validate(self):

		if self.min_amount and self.max_amount:
			if self.min_amount > self.max_amount:
				frappe.throw(_("Min amount cannot be greater than max amount."))
		
		if self.classify_as == "Payment Entry":
			if not self.party_type:
				frappe.throw(_("Party type is required to create a payment entry."))

			if not self.party:
				frappe.throw(_("Party is required create a payment entry."))
			
			if not self.account:
				frappe.throw(_("Party account is required to create a payment entry."))
		
		if self.classify_as == "Bank Entry":
			if not self.bank_entry_type or self.bank_entry_type == "Single Account":
				if not self.account:
					frappe.throw(_("Please add an account for the Bank Entry rule."))
			elif self.bank_entry_type == "Multiple Accounts":
				if not self.accounts:
					frappe.throw(_("Please configure accounts for the Bank Entry rule."))
				
				# Last row should not have any debit or credit set, since it will be computed via formula
				for index, account in enumerate(self.accounts):
					if index == len(self.accounts) - 1:
						if account.debit or account.credit:
							frappe.throw(_("The last account row must not have any debit or credit amounts set."))
		
		# //// Neoffice — added call.
		self.validate_amount_formulas()

		# Validate regex
		for rule in self.description_rules:
			if rule.check == "Regex":
				try:
					# //// Neoffice — `regex`, no longer `re` (see the import).
					regex.compile(rule.value)
				except regex.error:
					frappe.throw(_("Invalid regex pattern."))
		
		# //// Neoffice — a rule that splits the transaction has its accounts on its lines, and none of its own. Upstream read
		# //// the account of the rule alone, and refused every such rule; the lines are read too, as in ERPNext 16.
		if self.classify_as == "Bank Entry" and self.bank_entry_type == "Multiple Accounts":
			accounts = [line.account for line in self.accounts]
		else:
			accounts = [self.account]
		for account in accounts:
			if frappe.db.get_value("Account", account, "company") != self.company:
				frappe.throw(_("Account company does not match with the rule company."))
	
	# //// Neoffice — added method (frappe/erpnext 2cb577b912): upstream kept any text as the amount of a line, and the screen
	# //// ran it. Every line is read, whatever the kind of entry: the lines of a rule set to one account are kept with it.
	def validate_amount_formulas(self):
		for account in self.accounts:
			for amount in (cstr(account.debit), cstr(account.credit)):
				if amount.strip() and not is_amount_formula(amount):
					frappe.throw(
						_(
							"Row {0}: {1} is not a calculation. Use numbers, transaction_amount, + - * / % and parentheses, for example transaction_amount * 0.25."
						).format(account.idx, frappe.bold(frappe.utils.escape_html(amount)))
					)

	def on_trash(self):
		"""
		Delete the matched rule from the bank transaction
		"""
		try:
			frappe.db.set_value("Bank Transaction", {"matched_rule": self.name}, "matched_rule", None)
		except Exception as e:
			pass
	
	def after_delete(self):
		"""
		Rearrange the priorities of the rules
		"""
		rules = frappe.get_all("Mint Bank Transaction Rule", filters={"company": self.company, "name": ["!=", self.name]}, order_by="priority asc")
		for i, rule in enumerate(rules):
			frappe.db.set_value("Mint Bank Transaction Rule", rule.name, "priority", i + 1)


