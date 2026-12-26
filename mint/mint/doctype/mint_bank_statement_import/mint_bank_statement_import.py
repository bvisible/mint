# Copyright (c) 2025, The Commit Company (Algocode Technologies Pvt. Ltd.) and contributors
# For license information, please see license.txt

# //// Neoffice — added (5bb4045). content_hash below is a SHA of the uploaded CAMT file: the
# //// bank re-sends the same statement, and without the hash every re-upload created the whole
# //// batch of Bank Transactions a second time. Upstream imports no hashlib.
import hashlib
# //// Neoffice — re: the closing tag of a statement file, and an IBAN without its spaces (_is_cut, _bare_iban below).
import re
import frappe
from frappe import _
from frappe.model.document import Document
# //// Neoffice — fmt_money: the import summary names the total of the gaps it let pass; flt and formatdate: what a PDF
# //// gave, line by line, and the day it was already imported (#3467).
from frappe.utils import flt, fmt_money, formatdate


# //// Neoffice — added (#1490): what a file's name says it is. The form drops a file by saving the import first, with
# //// file_type at its default « PDF », and only then reads the file's extension in the browser: an import whose upload
# //// failed (an empty XML) stayed typed PDF, and a save that went out before the browser re-read the name could carry
# //// « PDF » for a CAMT file. The server now sets the type from the file itself (the same suffixes as the form's
# //// detect_file_type), whoever saves the import.
XML_SUFFIXES = (".xml", ".camt", ".camt053")


def file_type_of(file_url: str | None) -> str | None:
	"""« XML » or « PDF » when the file's URL, or else the name of its File, says which; None when neither does."""
	if not file_url:
		return None
	names = [file_url]
	file_name = frappe.db.get_value("File", {"file_url": file_url}, "file_name")
	if file_name:
		names.append(file_name)
	for name in names:
		name = name.lower()
		if name.endswith(XML_SUFFIXES):
			return "XML"
		if name.endswith(".pdf"):
			return "PDF"
	return None


class MintBankStatementImport(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF
		from mint.mint.doctype.mint_bank_statement_import_transactions.mint_bank_statement_import_transactions import MintBankStatementImportTransactions

		amended_from: DF.Link | None
		bank_account: DF.Link
		# //// Neoffice — auto-generated type stubs for the fields WE added to the doctype JSON
		# //// (bank_statement_id, closing_balance, content_hash, document_scan_name, document_status;
		# //// currency is upstream's). Do not hand-merge this block: take upstream's, re-apply the JSON
		# //// fields listed in NEOFFICE_FORK_MARKERS.md, then let bench regenerate it.
		bank_statement_id: DF.Data | None
		closing_balance: DF.Currency | None
		content_hash: DF.Data | None
		currency: DF.Link | None
		# //// Neoffice — ours (see the marker above): the OCR and status fields.
		document_scan_name: DF.Link | None
		document_status: DF.Literal["Draft", "Submitted", "Cancelled"]
		error: DF.Code | None
		file: DF.Attach | None
		# //// Neoffice — same auto-generated block: file_type gained "XML" (CAMT.053 import, 5bb4045)
		# //// and import_summary / ocr_status / opening_balance are fields we added. Regenerate.
		file_type: DF.Literal["PDF", "XML"]
		import_summary: DF.SmallText | None
		ocr_status: DF.Literal["", "Pending", "Processing", "Completed", "Failed"]
		opening_balance: DF.Currency | None
		status: DF.Literal["Not Started", "Completed", "Error"]
		transactions: DF.Table[MintBankStatementImportTransactions]
	# end: auto-generated types

	# //// Neoffice — added method (6d264d7). docstatus is an integer the list view cannot show as
	# //// a label, so the Draft/Submitted/Cancelled state is mirrored into a real field the list
	# //// and the SPA can display and filter on. No upstream equivalent.
	def update_document_status(self):
		"""Update document_status field based on docstatus."""
		status_map = {0: "Draft", 1: "Submitted", 2: "Cancelled"}
		self.document_status = status_map.get(self.docstatus, "Draft")

	def before_validate(self):
		# //// Neoffice — before_validate rewritten. Upstream's body is only the string-amount loop,
		# //// which is now guarded by file_type == "PDF" because a CAMT XML carries real numbers and
		# //// the parser would have mangled them. The currency lookup is upstream's own v1.5.x fix,
		# //// hand-carried (89e7929); the status line is ours (6d264d7).
		# Update document_status based on docstatus
		self.update_document_status()
		# //// Neoffice — the type follows the file (#1490, file_type_of above), on a draft only.
		if self.docstatus == 0:
			self.file_type = file_type_of(self.file) or self.file_type
		# Set currency from bank account (upstream fix)
		if self.bank_account and not self.currency:
			account = frappe.get_cached_value("Bank Account", self.bank_account, "account")
			if account:
				self.currency = frappe.get_cached_value("Account", account, "account_currency")
		# For PDF: compute actual amount and type from string amounts
		if self.file_type == "PDF":
			for transaction in self.transactions:
				if transaction.string_amount:
					amount, tx_type = self.parse_string_amount(transaction.string_amount)
					transaction.amount = amount
					transaction.type = tx_type
			# //// Neoffice — #3467: a line corrected by a person is held against the printed balances again.
			if self.docstatus == 0:
				self._say_the_totals_again()

	# //// Neoffice — added methods (#3467), no upstream equivalent: the lines Nora read are held against the two balances she
	# //// read on the statement. She reads; the sum is the code's. Nothing is refused: a balance too can be misread.
	def hold_against_the_balances(self, opening: float, closing: float):
		"""Keep the balances printed on the PDF and say whether its lines lead from one to the other."""
		self.opening_balance, self.closing_balance = flt(opening, 2), flt(closing, 2)
		self._say_the_totals_again()

	def _say_the_totals_again(self):
		"""The first line of the summary, from the table as it is now; the rows left out for want of a date stay named under it.
		Two balances of zero are balances that were not read: the fields of an import are never empty."""
		if not self.import_summary or not (flt(self.opening_balance) or flt(self.closing_balance)):
			return
		first, *others = self.import_summary.split("\n")
		self.import_summary = "\n".join(
			[_the_totals(self.transactions, self.currency, flt(self.opening_balance), flt(self.closing_balance)), *others]
		)

	def parse_string_amount(self, string_amount: str):
		"""
		Parse the string amount and return the amount and type
		"""
		# If the string has "cr" - then it's a deposit. Else it's a withdrawal
		if "cr" in string_amount.lower():
			return string_amount.lower().replace("cr", "").replace(" ", ""), "Deposit"
		else:
			return string_amount.lower().replace("dr", "").replace(" ", ""), "Withdrawal"

	# //// Neoffice — replaces upstream's process_file()/process_pdf() (d4f7f73, f715b79). Those
	# //// called mint.apis.google_ai.run_bank_statement_processor: a Google Document AI account,
	# //// with client bank statements leaving Switzerland, and a synchronous call that timed out
	# //// on a long PDF. Extraction now runs asynchronously through NORA's OCR (mint/apis/
	# //// nora_ocr.py) and this method only fills the child table from whatever it returns.
	def _populate_transactions(self, transactions: list):
		"""
		#//// Neoffice — docstring of the replacement method above; upstream's described the Google
		#//// Document AI call. Marker placed outside the docstring on purpose.
		Populate the transactions child table from extracted data.
		"""
		# //// Neoffice — added (70b41ab). OCR returns rows with no date (page headers, carried-over
		# //// balances); date is mandatory on the child table, so the whole import threw on save.
		# //// The sort below is upstream's and unchanged.
		# Filter out transactions without a valid date (mandatory field)
		# //// Neoffice — #3467: the rows left out are named on the import, with the totals of the ones kept. They were
		# //// dropped without a word (13 lines of a 92-page statement), and nobody could tell a page header from a movement.
		undated = [tx for tx in transactions if not tx.get("date") and flt(tx.get("amount"))]
		transactions = [tx for tx in transactions if tx.get("date")]
		# Order the transactions by date
		transactions.sort(key=lambda x: frappe.utils.getdate(x.get("date")))
		self.transactions = []
		self.opening_balance = self.closing_balance = 0  # //// Neoffice — #3467: those of the reading before
		for transaction in transactions:
			self.append("transactions", {
				"date": transaction.get("date"),
				"amount": transaction.get("amount"),
				"type": transaction.get("type"),
				"description": transaction.get("description")
			})
		# //// Neoffice — #3467, see above
		self.import_summary = _what_the_pdf_gave(transactions, undated, self.currency)

	def before_submit(self):
		# //// Neoffice — an XML file that was refused (_fail_with_context: another bank account, a file cut) is not
		# //// validated: it has no line, or those of the file before, and on_submit said « Completed » of it.
		if self.file_type == "XML" and self.status == "Error":
			frappe.throw(
				"<br><br>".join(
					filter(
						None,
						(
							frappe.utils.escape_html(self.error or ""),
							_('Correct the bank account or the file, then click on "{0}".').format(_("Reprocess File")),
						),
					)
				),
				title=_("Cannot read file"),
			)

		# Validate all rows have an amount and a type
		for transaction in self.transactions:
			if not transaction.get("amount") or not transaction.get("type"):
				frappe.throw(_("All rows must have an amount and a type. Missing in row {0}").format(transaction.get("idx")))

	def on_submit(self):
		# //// Neoffice — added (6d264d7). db_set because on_submit runs after the docstatus write.
		# Update document_status to Submitted
		self.db_set("document_status", "Submitted")

		if not self.transactions:
			# //// Neoffice — on_submit rewritten. Upstream throws "No transactions found" on an empty
			# //// statement; a bank legitimately sends a statement with nothing new on it, and the throw
			# //// left the document stuck in Draft for ever (465751a, b1e7d14). The XML branch routes
			# //// CAMT.053 files to _submit_xml_transactions (5bb4045); PDF keeps upstream's flow.
			# No transactions at all — mark as completed
			self.db_set("status", "Completed")
			self.db_set("import_summary", _("No transactions to import"))
			return

		if self.file_type == "XML":
			self._submit_xml_transactions()
		else:
			self._submit_pdf_transactions()

	def _submit_pdf_transactions(self):
		"""Original PDF import flow — creates Bank Transactions directly."""
		# //// Neoffice — a PDF split into its documents (neoffice_theme's Document Scan, `bundle_reading`,
		# //// neoffice-maintenance#3768) is never imported whole nor marked « Processed » below: refused before the
		# //// first Bank Transaction is made. The refusal is the theme's, there wherever an import names a scan.
		if self.document_scan_name:  # //// Neoffice — see above
			frappe.get_attr(  # //// Neoffice — see above
				"neoffice_theme.neoffice_theme.doctype.document_scan.document_scan.refuse_split_origin"
			)(self.document_scan_name)
		# //// Neoffice — #3467: the lines of a PDF carry no reference of the bank, so nothing below can tell a line already
		# //// there: the same file dropped twice doubled every Bank Transaction. The file itself is recognised instead.
		self._refuse_a_pdf_already_imported()
		for transaction in self.transactions:
			bank_tx = frappe.get_doc({
				"doctype": "Bank Transaction",
				"date": transaction.get("date"),
				"status": "Unreconciled",
				"bank_account": self.bank_account,
				"withdrawal": transaction.get("amount") if transaction.get("type") == "Withdrawal" else 0,
				"deposit": transaction.get("amount") if transaction.get("type") == "Deposit" else 0,
				"description": transaction.get("description"),
				"reference_number": transaction.get("reference"),
				"currency": self.currency,
			})
			bank_tx.insert()
			bank_tx.submit()
			transaction.imported = 1

		# //// Neoffice — added: everything from here to the end of the file is ours. In order:
		# //// the Document Scan bookkeeping (0de6b82) and the immediate rule-engine run (ea5b757);
		# //// _submit_xml_transactions and the CAMT.053 pipeline (5bb4045, 279ef1f, 6807af9, 0371e5a,
		# //// 3c28563, 844e616, 8b4d1c9, 3fd1b32, 957a5b9, d458754) — parse the XML, match each line
		# //// against open invoices, reuse an existing Payment Entry instead of creating a duplicate,
		# //// de-duplicate on reference then on description+date+amount, and set clearance_date;
		# //// de-duplication counts repeated reference+amount keys, because a batch-booked payment
		# //// order puts one bank reference on every line (_find_existing_bank_transaction);
		# //// plus the helpers _link_payment_entry_to_bt, _fail_with_context, parse_xml_content,
		# //// _find_existing_payment_entry, _find_existing_bank_transaction*, _read_file_content,
		# //// _find_bank_account_by_iban and _build_description. Upstream has none of this: its
		# //// importer stops at creating Bank Transactions.
		# Update linked Document Scan status to Processed
		if self.document_scan_name:
			frappe.db.set_value("Document Scan", self.document_scan_name, "status", "Processed")

		# Trigger the Mint rule engine so freshly imported transactions are
		# evaluated immediately (mirrors the CSV/XLSX flow in
		# mint.apis.statement_import.import_statement). Without this, they sit
		# with is_rule_evaluated=0 until the hourly scheduler picks them up.
		from mint.apis.rules import run_rule_evaluation
		run_rule_evaluation()

	# //// Neoffice — added method (#3467), no upstream equivalent.
	def _refuse_a_pdf_already_imported(self):
		"""Refuse the PDF that another validated import already put on this bank account, while its lines are still there.

		The same file is the same bytes (content_hash, kept from now on) or, for an import made before the hash was kept,
		the same attachment. An import whose bank transactions were all taken away stops nobody: importing the file again
		is then the way to bring them back."""
		try:
			content = _read_file_content(self.file)
		except OSError:  # the file left the disk: the attachment alone is compared below
			content = None
		if content:
			content = content if isinstance(content, bytes) else content.encode("utf-8")
			self.db_set("content_hash", hashlib.md5(content).hexdigest(), update_modified=False)

		same_file = {
			key: value for key, value in (("content_hash", self.content_hash), ("file", self.file)) if value
		}
		if not same_file:
			return
		for earlier in frappe.get_all(
			"Mint Bank Statement Import",
			filters={
				"bank_account": self.bank_account,
				"docstatus": 1,
				"file_type": "PDF",
				"name": ["!=", self.name or ""],
			},
			or_filters=same_file,
			fields=["name", "creation"],
			order_by="creation desc",
		):
			if _has_lines_in_the_bank(earlier.name, self.bank_account):
				frappe.throw(
					_("This PDF was already imported on {0} for this bank account ({1}): its transactions are in the bank reconciliation. Importing it again would double them.").format(
						formatdate(earlier.creation), earlier.name
					),
					title=_("Statement already imported"),
				)

	def _submit_xml_transactions(self):
		"""XML import flow — creates Bank Transactions and Payment Entries automatically."""
		# Get company and account from bank account
		company = frappe.get_cached_value("Bank Account", self.bank_account, "company")
		account = frappe.get_cached_value("Bank Account", self.bank_account, "account")

		stats = {
			"total": 0,
			"created": 0,
			"duplicates": 0,
			"auto_matched": 0,
			"unreconciled": 0,
			"errors": 0,
			# //// Neoffice — payment gaps (see mint.apis.payment_gap): passed by themselves / left to a person
			"passed_with_gap": 0,
			"gap_total": 0.0,
			"to_decide": 0,
		}

		# //// Neoffice — count key occurrences so a batch-booked payment order (one bank
		# //// reference on every line) doesn't collapse same-amount lines into duplicates
		# //// (5f69a55 "fix(bank import): keep every line of a batch-booked payment order")
		occurrences = {}
		for transaction in self.transactions:
			stats["total"] += 1
			is_withdrawal = transaction.credit_debit == "DBIT"
			amount = float(transaction.amount or 0)
			reference = transaction.unique_reference or transaction.reference or ""

			try:
				# //// Neoffice — occurrence-keyed dedup, not key-only, so line N of a
				# //// batch-booked payment order isn't mistaken for line N-1's duplicate
				# //// (5f69a55 "fix(bank import): keep every line of a batch-booked payment order")
				# A batch-booked payment order shares ONE bank reference across all its
				# lines, so reference + amount is not unique: two payments of the same
				# amount in the same batch are two lines, not a duplicate. The n-th
				# occurrence of a key in this file is a duplicate only if n Bank
				# Transactions already carry that key (see _find_existing_bank_transaction).
				key = (str(transaction.date), reference, amount, is_withdrawal)
				occurrences[key] = occurrences.get(key, 0) + 1
				existing_bt = _find_existing_bank_transaction(
					self.bank_account,
					transaction.date,
					reference,
					amount,
					is_withdrawal,
					# //// Neoffice — see the block marker above: occurrence-aware dedup
					occurrence=occurrences[key],
				)
				if existing_bt:
					transaction.db_set("status", "Existing")
					transaction.db_set("existing_bank_transaction", existing_bt)
					stats["duplicates"] += 1
					continue

				# Create Bank Transaction
				bank_tx = frappe.get_doc({
					"doctype": "Bank Transaction",
					"date": transaction.date,
					"status": "Unreconciled",
					"bank_account": self.bank_account,
					"currency": self.currency,
					"withdrawal": amount if is_withdrawal else 0,
					"deposit": amount if not is_withdrawal else 0,
					"description": transaction.description,
					"reference_number": reference,
				})
				bank_tx.insert()
				bank_tx.submit()
				stats["created"] += 1
				# //// Neoffice — the line remembers the Bank Transaction it created: that link is how the import follows the
				# //// line afterwards (what was decided in the reconciliation, by whom, when) without copying a status that drifts.
				transaction.db_set("bank_transaction", bank_tx.name)

				# First: check if a Payment Entry already exists
				# (e.g. created by Payment Proposal before bank confirmation)
				existing_pe = _find_existing_payment_entry(
					reference, transaction, amount, is_withdrawal, company
				)

				if existing_pe:
					# PE already exists — link it (with clearance_date posting)
					bank_tx.reload()
					_link_payment_entry_to_bt(bank_tx, existing_pe, reconciliation_type="Matched")
					stats["auto_matched"] += 1
					transaction.db_set("status", "Paid")
					transaction.db_set("imported", 1)
					continue

				# //// Neoffice — #1410: a draft Payment Entry that the rules above would have matched is not
				# //// worked around by a second, validated one: the line stays to be handled by hand.
				draft_pe = _find_existing_payment_entry(
					reference, transaction, amount, is_withdrawal, company, docstatus=0
				)
				# Try to auto-create Payment Entry from invoice matches
				invoice_matches = transaction.invoice_matches
				party_match = transaction.party_match
				# //// Neoffice — see the draft_pe block marker above: #1410, skip when a draft PE already matches
				if invoice_matches and party_match and not draft_pe:
					try:
						import ast
						matches = ast.literal_eval(invoice_matches) if isinstance(invoice_matches, str) else invoice_matches
						# //// Neoffice — a debit whose QR reference matches several purchase
						# //// invoices (suppliers reusing one reference for recurring bills)
						# //// is narrowed to the one the payment run actually proposed, instead
						# //// of risking a manual pick that settles the wrong invoice
						# //// (5f69a55 "fix(bank import): keep every line of a batch-booked payment order")
						if matches and len(matches) > 1 and is_withdrawal:
							matches = _narrow_to_proposed_invoice(matches, amount)
						if matches and len(matches) == 1:
							# Single invoice match — auto-create PE only if exact amount
							invoice_name = matches[0]
							if not is_withdrawal:
								# Customer payment (CRDT)
								sinv = frappe.get_doc("Sales Invoice", invoice_name)
								# //// Neoffice — check reference+amount against this invoice, not just
								# //// frappe.db.exists(reference, amount): a batch-booked payment order
								# //// shares one reference across lines, so the old check on the first
								# //// invoice paid at that amount blocked every other one in the batch
								# //// (5f69a55 "fix(bank import): keep every line of a batch-booked payment order")
								if abs(amount - sinv.outstanding_amount) <= 0.01 and not _payment_entry_exists_for(reference, amount, "Sales Invoice", invoice_name):
									pe = frappe.get_doc({
										"doctype": "Payment Entry",
										# //// Neoffice — the company of the bank account: without it the entry takes the default company of
										# //// the site, and an exact payment of another company is refused (left « Imported », in an Error Log)
										"company": company,
										"payment_type": "Receive",
										"party_type": "Customer",
										"party": sinv.customer,
										"posting_date": transaction.date,
										"paid_to": account,
										"paid_amount": amount,
										"received_amount": amount,
										"reference_no": reference,
										"reference_date": transaction.date,
										"remarks": _("{0} - Payment for {1}").format(transaction.party_name or party_match, invoice_name),
										"references": [{
											"reference_doctype": "Sales Invoice",
											"reference_name": invoice_name,
											"allocated_amount": min(amount, sinv.outstanding_amount),
										}],
									})
									pe.insert()
									pe.submit()

									# Link PE to Bank Transaction (with clearance_date posting)
									bank_tx.reload()
									_link_payment_entry_to_bt(bank_tx, pe.name, reconciliation_type="Voucher Created")
									stats["auto_matched"] += 1
									transaction.db_set("status", "Paid")
									transaction.db_set("imported", 1)
									continue
								# //// Neoffice — a payment that does not settle the invoice to the cent is judged by the decider
								# //// shared with the reconciliation screens (rounding, early discount, accepted rebate, partial).
								elif _pass_the_gap(transaction, bank_tx, "Sales Invoice", invoice_name, account, stats):
									continue
							else:
								# Supplier payment (DBIT) — create PE if invoice has outstanding
								pinv = frappe.get_doc("Purchase Invoice", invoice_name)
								# //// Neoffice — same per-invoice check as the customer branch above:
								# //// a shared batch reference must not block other invoices in the batch
								# //// (5f69a55 "fix(bank import): keep every line of a batch-booked payment order")
								# //// Neoffice — #1410: check the amount against the invoice, as the customer branch above does.
								# //// A debit that recognised ONE purchase invoice by its reference used to create and submit a
								# //// payment at the bank's amount whatever the invoice still owed: -0.01 left 0.01 open, +0.01
								# //// settled it with an entry of 1081.01. A line that does not settle the invoice exactly stays
								# //// to be handled by hand.
								if pinv.outstanding_amount > 0 and abs(amount - pinv.outstanding_amount) <= 0.01 and not _payment_entry_exists_for(reference, amount, "Purchase Invoice", invoice_name):
									pe = frappe.get_doc({
										"doctype": "Payment Entry",
										"company": company,  # //// Neoffice — see the customer branch above
										"payment_type": "Pay",
										"party_type": "Supplier",
										"party": pinv.supplier,
										"posting_date": transaction.date,
										"paid_from": account,
										"paid_amount": amount,
										"received_amount": amount,
										"reference_no": reference,
										"reference_date": transaction.date,
										"remarks": _("{0} - Payment for {1}").format(transaction.party_name or party_match, invoice_name),
										"references": [{
											"reference_doctype": "Purchase Invoice",
											"reference_name": invoice_name,
											"allocated_amount": min(amount, pinv.outstanding_amount),
										}],
									})
									pe.insert()
									pe.submit()

									bank_tx.reload()
									_link_payment_entry_to_bt(bank_tx, pe.name, reconciliation_type="Voucher Created")
									stats["auto_matched"] += 1
									transaction.db_set("status", "Paid")
									transaction.db_set("imported", 1)
									continue
								# //// Neoffice — see the sales branch above: the decider judges what is not exact to the cent.
								elif pinv.outstanding_amount > 0 and _pass_the_gap(
									transaction, bank_tx, "Purchase Invoice", invoice_name, account, stats
								):
									continue
					except Exception as e:
						frappe.log_error("Auto Payment Entry creation failed", str(e))

				# No auto-match — mark as unreconciled for Mint
				transaction.db_set("status", "Imported")
				transaction.db_set("imported", 1)
				stats["unreconciled"] += 1

			except Exception as e:
				transaction.db_set("status", "Error")
				frappe.log_error("Bank Transaction import error", str(e))
				stats["errors"] += 1

		# Build summary
		summary_parts = [
			_("{0} transactions processed").format(stats["total"]),
			_("{0} created").format(stats["created"]),
		]
		if stats["duplicates"]:
			summary_parts.append(_("{0} duplicates skipped").format(stats["duplicates"]))
		if stats["auto_matched"]:
			summary_parts.append(_("{0} auto-matched").format(stats["auto_matched"]))
		# //// Neoffice — the gaps the company let pass by themselves, and the ones left to a person
		if stats["passed_with_gap"]:
			summary_parts.append(
				_("{0} passed with a gap (total {1})").format(
					stats["passed_with_gap"], fmt_money(stats["gap_total"], currency=self.currency)
				)
			)
		if stats["to_decide"]:
			summary_parts.append(_("{0} to decide").format(stats["to_decide"]))
		if stats["unreconciled"]:
			summary_parts.append(_("{0} to review in Mint").format(stats["unreconciled"]))
		if stats["errors"]:
			summary_parts.append(_("{0} errors").format(stats["errors"]))

		summary = " | ".join(summary_parts)
		self.db_set("import_summary", summary)
		self.db_set("status", "Completed")

		# //// Neoffice — the window after the import says what passed by itself, what waits and where to deal with it
		# //// (statement_follow_up.result_message); the one-line summary above stays on the import.
		from mint.apis.statement_follow_up import result_message

		frappe.msgprint(
			# //// Neoffice — result_message instead of the one-line summary.
			result_message(stats, self.currency),
			title=_("XML Import Complete"),
			indicator="green" if stats["errors"] == 0 else "orange",
		)

		# Trigger the Mint rule engine so freshly imported transactions are
		# evaluated immediately (mirrors the CSV/XLSX flow in
		# mint.apis.statement_import.import_statement). Without this, they sit
		# with is_rule_evaluated=0 until the hourly scheduler picks them up.
		from mint.apis.rules import run_rule_evaluation
		run_rule_evaluation()


# //// Neoffice ▼▼▼ — #3467: what a bank statement read from a PDF says of itself. Nothing upstream: its reader keeps no trace.
UNDATED_LINES_NAMED = 20


# //// Neoffice — #3467: one sentence for the two readings, with the balances and without
def _the_totals(kept: list, currency: str | None, opening: float | None = None, closing: float | None = None) -> str:
	"""How many lines, their totals, and whether they lead from the opening balance to the closing one (None: not read)."""

	def total(kind):
		return flt(sum(flt(tx.get("amount")) for tx in kept if tx.get("type") == kind), 2)

	def money(amount):
		return fmt_money(amount, currency=currency)

	deposits, withdrawals = total("Deposit"), total("Withdrawal")
	read = (len(kept), money(deposits), money(withdrawals))
	if opening is None or closing is None:
		return _("Read in the PDF: {0} transactions, deposits {1}, withdrawals {2}. The balances printed on the statement are not checked: compare these totals with it.").format(
			*read
		)
	reached = flt(opening + deposits - withdrawals, 2)
	if not flt(reached - closing, 2):
		return _("Read in the PDF: {0} transactions, deposits {1}, withdrawals {2}. They match the balances printed on the statement: from {3} to {4}.").format(
			*read, money(opening), money(closing)
		)
	return _("Read in the PDF: {0} transactions, deposits {1}, withdrawals {2}. They do not match the balances printed on the statement: from {3} they lead to {4}, and it ends on {5}. Difference: {6}. A line is missing, read twice, or a deposit read as a withdrawal: correct the table before you submit.").format(
		*read, money(opening), money(reached), money(closing), money(abs(flt(reached - closing, 2)))
	)


def _what_the_pdf_gave(kept: list, undated: list, currency: str | None) -> str:
	"""The totals of the lines read in a PDF, to hold against the ones printed on it, and the rows read without a date.

	The balances printed on the statement are held against the lines once they are read (`hold_against_the_balances`). Until
	then, and when it prints none, this text says that they are not checked, so a reading that missed a line or turned a
	direction round is compared by the person before it is validated. A row without a date is a page header or a balance
	brought forward as often as a movement: it is named, never guessed."""
	# //// Neoffice — #3467: the balances come after the lines, and say this sentence again
	lines = [_the_totals(kept, currency)]
	if undated:
		lines.append(
			_("{0} rows were read without a date and are not in the table. Add by hand the ones that are transactions:").format(
				len(undated)
			)
		)
		lines += [
			" · ".join(
				filter(
					None,
					(
						_(tx.get("type") or ""),
						fmt_money(flt(tx.get("amount")), currency=currency),
						_plain_text(tx.get("description"))[:100].strip(),
					),
				)
			)
			for tx in undated[:UNDATED_LINES_NAMED]
		]
		if len(undated) > UNDATED_LINES_NAMED:
			lines.append(_("and {0} more").format(len(undated) - UNDATED_LINES_NAMED))
	return "\n".join(lines)


def _has_lines_in_the_bank(import_name: str, bank_account: str) -> bool:
	"""Whether a line of a validated PDF import is still a Bank Transaction of the account (same day, amount and way)."""
	return any(
		frappe.db.exists(
			"Bank Transaction",
			{
				"bank_account": bank_account,
				"docstatus": 1,
				"date": line.date,
				"deposit" if line.type == "Deposit" else "withdrawal": flt(line.amount),
			},
		)
		for line in frappe.get_all(
			"Mint Bank Statement Import Transactions",
			filters={"parent": import_name, "parenttype": "Mint Bank Statement Import"},
			fields=["date", "amount", "type"],
		)
	)
# //// Neoffice ▲▲▲


# //// Neoffice — added function: what the import does with a line whose invoice is recognised but whose sum is not to the cent.
def _pass_the_gap(transaction, bank_tx, invoice_type: str, invoice_name: str, ledger_account: str, stats: dict) -> bool:
	"""Judge the line with the payment gap decider; book it when the company lets that kind of gap pass by itself.

	True when a Payment Entry was made and linked (the caller moves on to the next line). Otherwise the verdict is kept on
	the line, for the person who decides afterwards, and the line stays « Imported »."""
	from mint.apis import payment_gap

	reference = transaction.unique_reference or transaction.reference or ""
	amount = float(transaction.amount or 0)
	verdict = payment_gap.judge(invoice_type, invoice_name, amount, transaction.date, transaction.remittance_reference)
	if verdict.kind in ("", "exact"):
		# nothing to decide: an exact line is the caller's own path, a closed invoice is not a gap
		return False

	transaction.db_set({"difference_kind": verdict.kind, "difference_amount": verdict.gap})
	# //// Neoffice — the rule of the customer (Payment Gap Rule): a short payment of a sale is prepared as a draft or made by
	# //// itself when a person gave the customer that level; at any doubt the line stays for a person (mint/apis/gap_rule.py).
	if verdict.kind == "partial" and invoice_type == "Sales Invoice" and not _payment_entry_exists_for(
		reference, amount, invoice_type, invoice_name
	):
		from mint.apis import gap_rule

		if gap_rule.handle_at_import(verdict, invoice_name, transaction, bank_tx.name, ledger_account, stats):
			return True
	if verdict.automatic and not _payment_entry_exists_for(reference, amount, invoice_type, invoice_name):
		party = transaction.party_name or transaction.party_match
		entry = payment_gap.book(
			verdict,
			invoice_type,
			invoice_name,
			ledger_account,
			transaction.date,
			reference,
			_("{0} - Payment for {1}").format(party, invoice_name),
		)
		bank_tx.reload()
		_link_payment_entry_to_bt(bank_tx, entry, reconciliation_type="Voucher Created")
		transaction.db_set({"payment_entry": entry, "status": "Paid", "imported": 1})
		stats["auto_matched"] += 1
		stats["passed_with_gap"] += 1
		stats["gap_total"] += abs(verdict.gap)
		return True

	stats["to_decide"] += 1
	return False



def _link_payment_entry_to_bt(bank_tx, payment_entry_name: str, reconciliation_type: str = "Matched"):
	"""Link a Payment Entry to a (submitted) Bank Transaction with full ERPNext machinery.

	Mirrors the manual reconcile_vouchers flow: appends with allocated_amount=0
	so ERPNext's allocate_payment_entries() handles the proper allocation AND
	calls clear_linked_payment_entry() which posts the clearance_date on the PE.

	If we append with allocated_amount=amount directly, ERPNext's
	allocate_payment_entries() skips the row (its loop ignores rows where
	allocated_amount != 0) → clearance_date is never posted → the PE stays
	"Non compensé" in the Bank Clearance Summary.
	"""
	bank_tx.append("payment_entries", {
		"payment_document": "Payment Entry",
		"payment_entry": payment_entry_name,
		"allocated_amount": 0.0,
		"reconciliation_type": reconciliation_type,
	})
	bank_tx.validate_duplicate_references()
	bank_tx.allocate_payment_entries()
	bank_tx.update_allocated_amount()
	bank_tx.set_status()
	bank_tx.save()


def _fail_with_context(doc, title: str, message: str):
	"""Persist a user-visible error on the MBSI doc, add a timeline comment,
	then throw with the same message.

	Surfaces the failure reason directly on the document (error field, status,
	and Activity timeline) so users don't have to dig through the global Error
	Log to understand why an import failed.
	"""
	if doc and doc.name and doc.docstatus == 0:
		doc.db_set("error", message)
		doc.db_set("status", "Error")
		doc.add_comment(
			"Comment",
			f"<strong>{frappe.utils.escape_html(title)}</strong><br>"
			f"{frappe.utils.escape_html(message).replace(chr(10), '<br>')}"
		)
		frappe.db.commit()
	frappe.throw(message, title=title)


# //// Neoffice — POST only (it fills the transactions table), as ERPNext v16 and v15-hotfix do for what writes.
# //// The desk form calls it with frappe.call (POST) and erpnextswiss imports it as a plain function.
@frappe.whitelist(methods=["POST"])
def parse_xml_content(docname: str):  # //// Neoffice — `str`: a JSON body cannot make it a filter
	"""Parse CAMT XML file and populate transactions child table."""
	from erpnextswiss.erpnextswiss.page.bank_wizard.bank_wizard import (
		read_camt053_meta,
		read_camt053,
	)

	doc = frappe.get_doc("Mint Bank Statement Import", docname)

	if doc.docstatus != 0:
		_fail_with_context(doc, _("Document cannot be parsed"), _("Cannot parse a submitted or cancelled document"))

	if not doc.file:
		_fail_with_context(doc, _("Missing file"), _("Please attach an XML file first"))

	if doc.file_type != "XML":
		_fail_with_context(doc, _("Wrong file type"), _("File type must be XML"))

	# Read file content
	file_content = _read_file_content(doc.file)

	if not file_content:
		_fail_with_context(doc, _("Cannot read file"), _("Could not read file content"))

	# Calculate content hash for file-level dedup
	if isinstance(file_content, bytes):
		content_hash = hashlib.md5(file_content).hexdigest()
		xml_string = file_content.decode("utf-8", errors="replace")
	else:
		content_hash = hashlib.md5(file_content.encode("utf-8")).hexdigest()
		xml_string = file_content

	# //// Neoffice — a file cut on its way (a download that stopped) was read up to the cut, without a word: the lines
	# //// after it were missing from the bank and the import said « Completed ».
	if _is_cut(xml_string):
		_fail_with_context(
			doc,
			_("Incomplete file"),
			_("The end of this file is missing. Download it again from your e-banking, then import it whole."),
		)

	# //// Neoffice — a statement of another bank account was only signalled, and its lines went to the account chosen.
	_refuse_the_statement_of_another_account(doc, xml_string)

	# Parse meta information
	meta = read_camt053_meta(xml_string)

	# Auto-detect bank account from IBAN
	iban = meta.get("iban", "")
	detected_bank_account = None
	if iban and iban != "n/a":
		detected_bank_account = _find_bank_account_by_iban(iban)

	# //// Neoffice — the message « Using selected account » left: the statement of another account is refused above.
	if not doc.bank_account and detected_bank_account:
		doc.bank_account = detected_bank_account

	if not doc.bank_account:
		_fail_with_context(doc, _("Missing IBAN"), _("Please check your IBAN. It is missing: {0}").format(iban))

	# Get the linked Account for read_camt053
	account = frappe.get_cached_value("Bank Account", doc.bank_account, "account")

	# Parse transactions
	# //// Neoffice — #1409: skip_booked_entries=0. The reader used to drop, without a message, every line whose
	# //// bank reference was the reference_no of ANY Payment Entry (any status, any amount): a returning statement
	# //// of a payment proposal came back as "0 transactions", the entries were never cleared. Mint de-duplicates
	# //// on Bank Transactions itself (_find_existing_bank_transaction), so every line must reach it.
	result = read_camt053(xml_string, account, skip_booked_entries=0)
	transactions = result.get("transactions", [])

	# Update document fields
	doc.content_hash = content_hash
	doc.bank_statement_id = meta.get("msgid", "")
	doc.currency = meta.get("currency", "")
	doc.opening_balance = meta.get("opening_balance", 0)
	doc.closing_balance = meta.get("closing_balance", 0)

	# //// Neoffice — an import refused before (_fail_with_context) and read this time no longer says « Error ».
	if doc.status == "Error":
		doc.status = "Not Started"
		doc.error = None

	# Clear existing transactions and populate with parsed data
	doc.transactions = []
	stats = {"total": 0, "to_process": 0, "duplicates": 0}
	# //// Neoffice — same occurrence-count dedup as _submit_xml_transactions, needed
	# //// because a batch-booked payment order repeats one bank reference on every line
	# //// (5f69a55 "fix(bank import): keep every line of a batch-booked payment order")
	occurrences = {}
	left_aside = 0  # //// Neoffice — lines of 0.00, see below

	for txn in transactions:
		is_debit = txn.get("credit_debit") == "DBIT"
		amount = float(txn.get("amount", 0))
		# //// Neoffice — a line of 0.00 (the closing of an account, a notice) moves no money, and before_submit refuses an
		# //// import that holds one: the whole statement stayed a draft. It is left aside, and the person is told.
		if not amount:
			left_aside += 1
			continue
		reference = txn.get("unique_reference", "")
		stats["total"] += 1

		# Check for existing Bank Transaction (pre-dedup), counting repeated
		# keys the same way _submit_xml_transactions does
		existing_bt = None
		status = "To Process"
		if reference and doc.bank_account:
			# //// Neoffice — see the occurrences marker above: pass the n-th occurrence
			# //// of this key so a duplicate check matches _submit_xml_transactions
			# //// (5f69a55 "fix(bank import): keep every line of a batch-booked payment order")
			key = (str(txn.get("date")), reference, amount, is_debit)
			occurrences[key] = occurrences.get(key, 0) + 1
			# //// Neoffice — `occurrence=` added; upstream passed no occurrence at all, so
			# //// the n-th line of a batch booking matched the 1st one and was dropped
			existing_bt = _find_existing_bank_transaction(
				doc.bank_account, txn.get("date"), reference, amount, is_debit,
				occurrence=occurrences[key],
			)
			if existing_bt:
				status = "Existing"
				stats["duplicates"] += 1
			else:
				stats["to_process"] += 1

		# Invoice matching info from bank_wizard parser
		invoice_matches = txn.get("invoice_matches")
		party_match = txn.get("party_match", "")
		matched_amount = float(txn.get("matched_amount", 0))

		doc.append("transactions", {
			"date": txn.get("date"),
			"amount": amount,
			"type": "Withdrawal" if is_debit else "Deposit",
			"description": _build_description(txn),
			"reference": reference,
			"unique_reference": reference,
			"party_name": _plain_text(txn.get("party_name")),  # //// Neoffice — see _plain_text
			"party_iban": txn.get("party_iban", ""),
			"credit_debit": txn.get("credit_debit", ""),
			"status": status,
			"existing_bank_transaction": existing_bt or "",
			"invoice_matches": str(invoice_matches) if invoice_matches else "",
			"party_match": party_match or "",
			"matched_amount": matched_amount,
			# //// Neoffice — the structured reference (QR / creditor reference) the reader matched the invoice on: the
			# //// payment gap decider validates a partial payment by itself only when it equals the invoice's own.
			"remittance_reference": _plain_text(txn.get("transaction_reference"))[:140],
		})

	# //// Neoffice — see the lines of 0.00 above
	if left_aside:
		frappe.msgprint(
			_("Lines of 0.00 left aside: {0}. No money moved, there is nothing to reconcile.").format(left_aside),
			indicator="blue",
		)

	# Auto-submit when there are no new transactions to process
	if stats["to_process"] == 0:
		doc.status = "Completed"
		doc.import_summary = _("No new transactions to import")
		doc.save()
		doc.submit()
	else:
		doc.save()

	return {
		"success": True,
		"transaction_count": stats["total"],
		"new_count": stats["to_process"],
		"duplicate_count": stats["duplicates"],
		"bank_account": doc.bank_account,
		"currency": doc.currency,
		"opening_balance": doc.opening_balance,
		"closing_balance": doc.closing_balance,
	}


# //// Neoffice — #1410: the `docstatus` parameter (default 1, unchanged). 0 looks for a DRAFT entry that the
# //// same rules would have matched, so that the import leaves the line to be handled by hand instead of creating
# //// a second entry beside the draft (validating the draft afterwards is then refused).
def _find_existing_payment_entry(reference, transaction, amount, is_withdrawal, company, docstatus=1):
	"""Find existing Payment Entry that matches this bank transaction.
	Covers: Payment Proposal PEs, manually created PEs, etc."""
	from datetime import timedelta

	# //// Neoffice — see the docstatus param marker above: #1410, draft lookup uses the same query
	# 1. Match by exact reference_no + amount
	pe = frappe.db.get_value("Payment Entry",
		{"reference_no": reference, "paid_amount": amount, "docstatus": docstatus, "company": company}, "name")
	if pe:
		# Verify not already linked to another Bank Transaction
		already_linked = frappe.db.exists("Bank Transaction Payments",
			{"payment_entry": pe})
		if not already_linked:
			return pe

	# 2. Match by invoice name in reference_no
	if transaction.invoice_matches:
		try:
			import ast as _ast
			inv_list = _ast.literal_eval(transaction.invoice_matches) if isinstance(transaction.invoice_matches, str) else transaction.invoice_matches
			if inv_list:
				# //// Neoffice — see the docstatus param marker above: #1410, draft lookup uses the same query
				for inv_name in inv_list:
					# //// Neoffice — a VALIDATED payment found by the name of its invoice must be the payment of this line: of
					# //// its sum, and matched with no other line. Without it a customer who paid the same invoice twice had
					# //// the second transfer matched with the payment of the first, or with one of another sum, and the
					# //// line said « Paid ». A draft keeps the rule of #1410: whatever its sum, it is left to a person.
					filters = {"reference_no": inv_name, "docstatus": docstatus, "company": company}
					if docstatus == 1:
						filters["paid_amount"] = amount
					pe = frappe.db.get_value("Payment Entry", filters, "name")
					if pe and not (docstatus == 1 and frappe.db.exists("Bank Transaction Payments", {"payment_entry": pe})):
						return pe
		except:
			pass

	# 3. Match by party + amount + date range (±5 days)
	party_name = transaction.party_match or transaction.party_name
	if party_name and amount > 0:
		from frappe.utils import getdate, add_days
		tx_date = getdate(transaction.date)
		date_from = add_days(tx_date, -5)
		date_to = add_days(tx_date, 5)

		payment_type = "Pay" if is_withdrawal else "Receive"
		party_type = "Supplier" if is_withdrawal else "Customer"

		# Find party
		party = None
		# //// Neoffice — #1411: party_match (set by the statement analysis) is the NAME of the Supplier/Customer
		# //// document, while the counterparty read from the file is a display name. Looking only at
		# //// supplier_name/customer_name made this rule inert on a site whose parties are named by series
		# //// ("SUP-00012"): the party was recognised at analysis and never found here. Try the document
		# //// name first, then the display name.
		party_doctype = "Supplier" if is_withdrawal else "Customer"
		display_field = "supplier_name" if is_withdrawal else "customer_name"
		party = frappe.db.exists(party_doctype, party_name) or frappe.db.get_value(
			party_doctype, {display_field: party_name}, "name"
		)

		if party:
			# //// Neoffice — see the docstatus param marker above: #1410, draft lookup uses the same query
			pes = frappe.get_all("Payment Entry",
				filters={
					"docstatus": docstatus,
					"payment_type": payment_type,
					"party_type": party_type,
					"party": party,
					"paid_amount": amount,
					"posting_date": ["between", [str(date_from), str(date_to)]],
					"company": company,
				},
				fields=["name"],
			)
			# Only auto-match if exactly one PE found
			if len(pes) == 1:
				# Check it's not already linked to another Bank Transaction
				already_linked = frappe.db.exists("Bank Transaction Payments",
					{"payment_entry": pes[0].name})
				if not already_linked:
					return pes[0].name

	return None


def _find_existing_bank_transaction_by_description(bank_account, date, description, amount, is_withdrawal):
	"""Find existing Bank Transaction by description + date + amount (fallback dedup)."""
	if not description:
		return None

	filters = {
		"bank_account": bank_account,
		"date": date,
		"description": description,
		"docstatus": ["<", 2],
	}

	if is_withdrawal:
		filters["withdrawal"] = amount
	else:
		filters["deposit"] = amount

	return frappe.db.get_value("Bank Transaction", filters, "name")


# //// Neoffice — added the `occurrence` parameter and rewrote the docstring: the
# //// function used to return the FIRST Bank Transaction match for a key, which is
# //// wrong once a batch-booked payment order puts the same reference on several
# //// lines of the same amount (5f69a55 "fix(bank import): keep every line of a
# //// batch-booked payment order")
def _find_existing_bank_transaction(bank_account, date, reference_number, amount, is_withdrawal, occurrence=1):
	"""Return the Bank Transaction that already accounts for the `occurrence`-th
	line of this statement carrying (date, reference, amount), or None.

	The key is not unique: a batch-booked payment order ("Paiement groupé") puts the
	same bank reference on every line of the batch, so two payments of the same
	amount in one order share it. Returning the first match for both dropped the
	second line as a duplicate — its Bank Transaction was never created and its
	invoice stayed unpaid. Counting occurrences keeps a real re-import idempotent
	(n lines, n existing transactions) while importing every line the first time.
	"""
	if not reference_number:
		return None

	filters = {
		"bank_account": bank_account,
		"date": date,
		"reference_number": reference_number,
		"docstatus": ["<", 2],
	}

	if is_withdrawal:
		filters["withdrawal"] = amount
	else:
		filters["deposit"] = amount

	# //// Neoffice ▼▼▼ — occurrence-based lookup below, plus the two new helper functions
	# //// _payment_entry_exists_for and _narrow_to_proposed_invoice: all three exist to stop
	# //// a batch-booked payment order (one shared bank reference on every line) from being
	# //// mistaken for duplicate transactions or from blocking Payment Entry auto-creation
	# //// for other invoices in the same batch, and to settle the right invoice when one QR
	# //// reference matches several bills reused by the same supplier
	# //// (5f69a55 "fix(bank import): keep every line of a batch-booked payment order")
	existing = frappe.get_all("Bank Transaction", filters=filters, pluck="name", order_by="creation asc")
	if len(existing) >= occurrence:
		return existing[occurrence - 1]
	return None


def _payment_entry_exists_for(reference, amount, reference_doctype, invoice_name):
	"""True if a submitted Payment Entry with this bank reference and amount already
	settles this very invoice.

	Checking reference + amount alone is wrong for a batch-booked payment order: every
	line shares the batch reference, so the first payment of an amount blocked the
	automatic entry of every other invoice paid for the same amount in that batch.
	"""
	pe = frappe.qb.DocType("Payment Entry")
	per = frappe.qb.DocType("Payment Entry Reference")
	rows = (
		frappe.qb.from_(pe)
		.join(per).on(per.parent == pe.name)
		.select(pe.name)
		.where(pe.docstatus == 1)
		.where(pe.reference_no == reference)
		.where(pe.paid_amount == amount)
		.where(per.reference_doctype == reference_doctype)
		.where(per.reference_name == invoice_name)
		.limit(1)
		.run()
	)
	return bool(rows)


def _narrow_to_proposed_invoice(invoice_names, amount):
	"""Among several purchase invoices matched by one bank debit, keep the one the
	payment order actually sent: still in a payment run (is_proposed) with exactly
	this amount outstanding.

	Suppliers who reuse one QR reference for recurring bills (instalments, monthly
	tax advances) make the reference match every one of them. The line was then left
	for manual reconciliation, where picking the newest bill settled the wrong one
	and left the invoice that had really been paid open. Returns the input unchanged
	when the payment run does not single one out.
	"""
	if not frappe.db.has_column("Purchase Invoice", "is_proposed"):
		return invoice_names

	candidates = frappe.get_all(
		"Purchase Invoice",
		filters={
			"name": ["in", list(invoice_names)],
			"docstatus": 1,
			"is_proposed": 1,
			"outstanding_amount": [">", 0],
		},
		fields=["name", "outstanding_amount"],
	)
	exact = [c.name for c in candidates if abs(float(c.outstanding_amount) - amount) <= 0.01]
	return exact if len(exact) == 1 else invoice_names
# //// Neoffice ▲▲▲


def _read_file_content(file_url):
	"""Read content from an attached file."""
	if not file_url:
		return None

	# Try by exact file_url first
	file_name = frappe.db.get_value("File", {"file_url": file_url}, "name")
	if not file_name:
		# Fallback: read directly from filesystem
		import os
		site_path = frappe.get_site_path()
		file_path = os.path.join(site_path, file_url.lstrip("/"))
		if os.path.exists(file_path):
			with open(file_path, "rb") as f:
				return f.read()
		return None

	file_doc = frappe.get_doc("File", file_name)
	return file_doc.get_content()


# //// Neoffice ▼▼▼ — what is refused or cleaned in a statement file before its lines are read (23.12, the same files as the
# //// ones played on ERPNext's bank screen in version 16): cut on its way, of another bank account, text that looks like HTML.
def _is_cut(xml_string: str) -> bool:
	"""True when the first element of the file is never closed: the file stops before its end.

	The reader (BeautifulSoup) closes by itself whatever is open, so nothing downstream can tell. Only the end is looked at:
	a stray character that the reader copes with is no reason to refuse a statement."""
	root = re.search(r"<([A-Za-z_][\w.:-]*)", xml_string or "")
	return bool(root) and not re.search(rf"</{re.escape(root.group(1))}\s*>", xml_string)


def _bare_iban(iban: str | None) -> str:
	return re.sub(r"[^0-9A-Za-z]", "", iban or "").upper()


def _is_qr_iban(iban: str) -> bool:
	"""A QR-IBAN (CH or LI, IID from 30000 to 31999) is printed on the invoices; the statement names the account's IBAN."""
	return iban[:2] in ("CH", "LI") and iban[4:9].isdigit() and 30000 <= int(iban[4:9]) <= 31999


def _ibans_of_the_file(xml_string: str) -> set:
	"""The IBANs of the accounts the file is about: the <Acct> of each statement, never the IBAN of a counterparty (a bank may
	name its account by a number, and then the first IBAN of the file is the one of whoever was paid)."""
	from bs4 import BeautifulSoup

	ibans = set()
	for statement in BeautifulSoup(xml_string, "lxml-xml").find_all(["Stmt", "Rpt", "Ntfctn"]):
		account = statement.find("Acct", recursive=False)
		iban = account and account.find("IBAN")
		if iban:
			ibans.add(_bare_iban(iban.get_text()))
	return ibans - {""}


def _refuse_the_statement_of_another_account(doc, xml_string: str):
	"""Refuse a file whose account is not the bank account the person chose.

	Nothing is refused without a proof: an account without an IBAN, or with its QR-IBAN only, takes the file, unless the file
	is the one of another bank account of the company. Without a chosen account (EBICS), the file chooses it (below)."""
	in_the_file = _ibans_of_the_file(xml_string) if doc.bank_account else set()
	if not in_the_file:
		return
	account, iban = frappe.db.get_value("Bank Account", doc.bank_account, ["account", "iban"]) or (None, None)
	own = {_bare_iban(iban), _bare_iban(frappe.db.get_value("Account", account, "iban") if account else "")} - {""}
	if own & in_the_file:
		return

	stated = sorted(in_the_file)[0]
	other = next((name for name in map(_find_bank_account_by_iban, sorted(in_the_file)) if name), None)
	if other and other != doc.bank_account:
		if not frappe.has_permission("Bank Account", "read", doc=other):
			other = _("another bank account")
		message = _("This file is the statement of {0} ({1}), not of {2}. Change the bank account, or import the right file.").format(
			other, stated, doc.bank_account
		)
	else:
		known = sorted(iban for iban in own if not _is_qr_iban(iban))
		if not known:
			return
		message = _(
			"This file is the statement of the account {0}, while {1} has the IBAN {2}. Import the right file, or correct the IBAN of the bank account."
		).format(stated, doc.bank_account, known[0])
	_fail_with_context(doc, _("Statement of another bank account"), message)


def _plain_text(text) -> str:
	"""A text of the bank, kept as text. With a « < » in it Frappe takes a field for HTML and cleans it at every save: « & »
	was then shown « &amp; » on the import and « &amp;amp; » on the bank transaction, and a long text no longer fitted its field."""
	return str(text or "").replace("<", "‹").replace(">", "›")
# //// Neoffice ▲▲▲


def _find_bank_account_by_iban(iban):
	"""Find a Bank Account by IBAN."""
	clean_iban = iban.replace(" ", "")
	# Search in Account (IBAN is on Account, not Bank Account)
	accounts = frappe.db.sql("""
		SELECT ba.name
		FROM `tabBank Account` ba
		INNER JOIN `tabAccount` acc ON ba.account = acc.name
		WHERE REPLACE(acc.iban, ' ', '') = %s
		AND ba.is_company_account = 1
		LIMIT 1
	""", clean_iban, as_dict=True)

	if accounts:
		return accounts[0].name
	return None


def _build_description(txn):
	"""Build a human-readable description from CAMT transaction data.

	Priority order (joined with newlines, deduplicated):
	  1. <AddtlNtryInf> — the bank's own multi-line summary of the entry
	     (e.g. "Paiement Revolut Bank UAB\nKonstitucijos ave. 21B, ...\nDaniel Moret, CH")
	  2. <RmtInf><Ustrd> / ESR ref / end-to-end ID (via transaction_reference)
	  3. <AcctSvcrRef> as last-resort unique_reference fallback
	"""
	addtl = (txn.get("entry_addtl_info") or "").strip()
	tx_ref = (txn.get("transaction_reference") or "").strip()
	remarks = (txn.get("remarks") or "").strip()
	unique_ref = (txn.get("unique_reference") or "").strip()

	lines = []
	if addtl:
		lines.append(addtl)
	if remarks and remarks not in addtl:
		lines.append(remarks)
	if tx_ref and tx_ref not in addtl and tx_ref != remarks:
		lines.append(tx_ref)
	if not lines and unique_ref:
		lines.append(unique_ref)

	# //// Neoffice — end of the added block above (d458754): CAMT AddtlNtryInf gives a far richer
	# //// description than the bare reference. Upstream's file ended at transaction.imported = 1.
	return _plain_text("\n".join(lines))
