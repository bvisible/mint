# //// Neoffice — added file (no upstream equivalent): the bank-statement OCR bridge to NORA.
# //// Upstream's importer parses CSV/Excel only, and its PDF path went to Google Document AI
# //// (a Google account and client data leaving Switzerland). This routes the same extraction
# //// through our own ocr_process and records every run as a Document Scan for traceability.
"""
Nora OCR Integration for Mint
Replaces Google Document AI for bank statement parsing

This module provides a bridge between Mint's bank statement import
functionality and Nora's unified OCR API (ocr_process).

All bank statement extractions create Document Scan records for
complete traceability.

Usage:
    from mint.apis.nora_ocr import extract_bank_transactions
    transactions = extract_bank_transactions("/files/bank_statement.pdf")
"""
import frappe
from frappe import _
from redis.exceptions import LockError


# Bank statement extraction prompt optimized for structured output.
# Returns an ARRAY (one object per transaction) — required for the paged merge.
BANK_STATEMENT_PROMPT = """
Extract ALL transactions from this bank statement.

For EACH transaction visible in the document, extract:
- date: Transaction date in YYYY-MM-DD format (convert from any format)
- amount: The transaction amount as a positive number string (no currency symbol, no thousands separator)
- type: Either "Deposit" for credits/incoming money OR "Withdrawal" for debits/outgoing money
- description: The transaction description/narration/reference text

RULES:
- Extract ALL transactions from ALL pages
- Convert ALL dates to YYYY-MM-DD format (e.g., "15/03/2024" becomes "2024-03-15")
- Amount must be a positive number as a STRING (e.g., "1234.56" not 1234.56)
- Remove currency symbols and thousands separators from amounts
- Type is "Deposit" for money coming IN (credits, deposits, incoming transfers)
- Type is "Withdrawal" for money going OUT (debits, withdrawals, payments, charges)
- Description should capture the transaction text/narration/reference
- If a field is unclear or missing, use empty string ""

Return a JSON array of transaction objects.
"""

# JSON schema for bank statement transactions.
# IMPORTANT: this MUST stay an ARRAY at the root. NORA's paged OCR merge
# (use_page_splitting=True, pages_per_batch=1) concatenates array results
# across pages; an object root is NOT merged (only one page survives → most
# transactions lost). Account metadata (bank, IBAN, period) is read with a
# separate single-page pass — see _ocr_statement_header.
BANK_STATEMENT_SCHEMA = {
    "type": "array",
    "items": {
        "type": "object",
        "required": ["date", "amount", "type", "description"],
        "properties": {
            "date": {
                "type": "string",
                "description": "Transaction date in YYYY-MM-DD format"
            },
            "amount": {
                "type": "string",
                "description": "Positive amount as string without currency symbol"
            },
            "type": {
                "type": "string",
                "enum": ["Deposit", "Withdrawal"],
                "description": "Transaction type"
            },
            "description": {
                "type": "string",
                "description": "Transaction description/narration"
            }
        }
    }
}

# Lightweight schema for the separate single-page header pass (account metadata).
# //// Neoffice — the first page and the last one, with the two balances printed on them (neoffice-maintenance#3467): the
# //// lines are read page by page, and only these two figures say whether one is missing, doubled or turned round.
STATEMENT_HEADER_PROMPT = """
These are the first and the last page of a bank statement (one page when it has only one). Extract ONLY the account
header metadata and the two balances (do NOT list the transactions):
- bank_name: the bank / financial institution name (e.g. "Revolut", "PostFinance", "UBS")
- account_iban: the IBAN of the account this statement belongs to (the owner's IBAN)
- period_start: statement period start date in YYYY-MM-DD format
- period_end: statement period end date in YYYY-MM-DD format
- opening_balance: the balance of the account BEFORE the first transaction of the statement, as printed, digits and
  decimal point only (e.g. "1234.56"), with a leading minus when the account is overdrawn or the balance is a debit
- closing_balance: the balance AFTER the last transaction of the whole statement, written the same way
A balance that is not printed is an empty string: never compute one, and never take a running balance, a balance
carried from one page to the next or a total of movements for it.
When several balances are printed side by side (the account, savings pockets or sub-accounts, and a total of them), take
the two of the account itself, never those of the total.
If a field is missing, use an empty string "".
Return a JSON object with exactly these six keys.
"""

STATEMENT_HEADER_SCHEMA = {
    "type": "object",
    "properties": {
        "bank_name": {"type": "string"},
        "account_iban": {"type": "string"},
        "period_start": {"type": "string"},
        "period_end": {"type": "string"},
        "opening_balance": {"type": "string"},
        "closing_balance": {"type": "string"},
    },
}


def extract_bank_transactions(file_url: str) -> list:
    """
    Extract bank transactions from a PDF statement using Nora OCR.

    This function calls Nora's unified ocr_process() API with a specialized
    prompt for bank statement parsing. It replaces the Google Document AI
    integration for a free, self-hosted alternative.

    All extractions create a Document Scan record for complete traceability.

    Args:
        file_url (str): Frappe file URL to the bank statement PDF
            (e.g., "/files/statement.pdf" or "/private/files/statement.pdf")

    Returns:
        list: List of transaction dicts with keys:
            - date: str (YYYY-MM-DD format)
            - amount: str (positive number as string)
            - type: str ("Deposit" or "Withdrawal")
            - description: str

    Raises:
        frappe.ValidationError: If extraction fails or returns invalid data

    Example:
        transactions = extract_bank_transactions("/files/bank_statement.pdf")
        for tx in transactions:
            print(f"{tx['date']}: {tx['type']} {tx['amount']} - {tx['description']}")
    """
    frappe.logger().info(f"[Mint Nora OCR] Starting bank statement extraction: {file_url}")

    try:
        # Call Nora's unified OCR API with Document Scan creation
        # CRITICAL: Use document_type="bank_statement" to DISABLE two-pass mode
        # Bank statements must process ALL pages - no page can be skipped!
        result = frappe.call(
            "nora.api.ocr.ocr_process",
            file_url=file_url,
            prompt=BANK_STATEMENT_PROMPT,
            output_schema=BANK_STATEMENT_SCHEMA,
            create_document_scan=True,  # Create Document Scan for traceability
            add_to_rag=False,
            validate_hallucination=False,  # Bank statements don't need hallucination check
            max_retries=1,
            document_type="bank_statement",  # CRITICAL: Forces page-by-page, never skips pages
            use_page_splitting=True,  # Enable page-by-page processing for multi-page PDFs
            pages_per_batch=1,  # Process 1 page at a time (~25s/page with delay)
            page_delay=2.0  # 2s delay between pages to avoid Cloudflare rate limiting
        )

        frappe.logger().info(f"[Mint Nora OCR] Extraction result: success={result.get('success')}, "
                            f"processing_time={result.get('processing_time')}s, "
                            f"model={result.get('model_used')}, "
                            f"retry_count={result.get('retry_count')}, "
                            f"json_repair_applied={result.get('json_repair_applied')}, "
                            f"document_scan={result.get('document_scan_name')}")

        if not result.get("success"):
            errors = result.get("validation_errors", [])
            raw = result.get("raw_response", "")
            error_msg = result.get("error", "Unknown error")

            frappe.log_error(
                "Nora OCR Bank Statement Extraction Failed",
                f"Error: {error_msg}\n\n"
                f"Validation errors: {errors}\n\n"
                f"Raw response (first 1000 chars): {raw[:1000] if raw else 'N/A'}"
            )

            frappe.throw(
                _("Failed to extract transactions from bank statement. "
                  "Please check the file format or try again. Error: {0}").format(error_msg)
            )

        data = result.get("data", [])

        # Handle both direct list and dict with transactions/items key
        if isinstance(data, dict):
            # Extract transactions from dict structure (from paged OCR merge)
            data = data.get("transactions") or data.get("items") or []

        # Validate we got a list
        if not isinstance(data, list):
            frappe.log_error(
                "Nora OCR Unexpected Data Type",
                f"Expected list, got {type(data).__name__}: {data}"
            )
            frappe.throw(_("Invalid extraction result: expected a list of transactions"))

        # Validate and normalize each transaction
        normalized_transactions = []
        for i, tx in enumerate(data):
            if not isinstance(tx, dict):
                frappe.logger().warning(f"[Mint Nora OCR] Skipping non-dict item at index {i}: {tx}")
                continue

            # Normalize transaction
            normalized = {
                "date": _normalize_date(tx.get("date", "")),
                "amount": _normalize_amount(tx.get("amount", "0")),
                "type": _normalize_type(tx.get("type", "")),
                "description": str(tx.get("description", "") or "").strip()
            }

            # Skip invalid transactions
            if not normalized["amount"] or normalized["amount"] == "0":
                frappe.logger().warning(f"[Mint Nora OCR] Skipping transaction with zero/missing amount: {tx}")
                continue

            normalized_transactions.append(normalized)

        frappe.logger().info(f"[Mint Nora OCR] Extracted {len(normalized_transactions)} valid transactions")

        return normalized_transactions

    except frappe.ValidationError:
        # Re-raise validation errors as-is
        raise
    except Exception as e:
        frappe.log_error("Nora OCR Integration Error", f"{str(e)}\n\n{frappe.get_traceback()}")
        frappe.throw(
            _("Bank statement OCR processing failed: {0}").format(str(e))
        )


def _normalize_date(date_str: str) -> str:
    """
    Normalize date string to YYYY-MM-DD format.

    Args:
        date_str: Date string in various formats

    Returns:
        str: Date in YYYY-MM-DD format or original string if parsing fails
    """
    if not date_str:
        return ""

    date_str = str(date_str).strip()

    # Already in ISO format
    if len(date_str) == 10 and date_str[4] == '-' and date_str[7] == '-':
        return date_str

    # Try common formats
    import re
    from datetime import datetime

    # DD/MM/YYYY or DD-MM-YYYY or DD.MM.YYYY
    match = re.match(r'(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})$', date_str)
    if match:
        day, month, year = map(int, match.groups())
        # Handle 2-digit year
        if year < 100:
            year += 2000

        # Swap day/month if day > 12 (likely DD/MM format)
        if day > 12 and month <= 12:
            pass  # Already correct
        elif month > 12 and day <= 12:
            day, month = month, day  # Swap

        try:
            return datetime(year, month, day).strftime('%Y-%m-%d')
        except ValueError:
            pass

    return date_str


def _normalize_amount(amount_str: str) -> str:
    """
    Normalize amount to a positive number string.

    Args:
        amount_str: Amount string possibly with currency symbols

    Returns:
        str: Clean positive number string
    """
    if not amount_str:
        return "0"

    amount_str = str(amount_str).strip()

    # Remove currency symbols and whitespace
    import re
    # Remove common currency symbols and words
    clean = re.sub(r'[CHF€$£¥₹\s]', '', amount_str, flags=re.IGNORECASE)

    # Remove thousands separators (but keep decimal point)
    # Handle both comma and dot as decimal separators
    if ',' in clean and '.' in clean:
        # Both present: assume last one is decimal separator
        if clean.rfind(',') > clean.rfind('.'):
            # Comma is decimal separator (European format: 1.234,56)
            clean = clean.replace('.', '').replace(',', '.')
        else:
            # Dot is decimal separator (US format: 1,234.56)
            clean = clean.replace(',', '')
    elif ',' in clean:
        # Only comma: check if it's decimal or thousands
        parts = clean.split(',')
        if len(parts) == 2 and len(parts[1]) <= 2:
            # Likely decimal separator
            clean = clean.replace(',', '.')
        else:
            # Likely thousands separator
            clean = clean.replace(',', '')

    # Remove any remaining non-numeric characters except dot and minus
    clean = re.sub(r'[^\d.\-]', '', clean)

    # Remove minus sign (we want absolute value)
    clean = clean.lstrip('-')

    # Ensure valid number format
    if not clean or clean == '.':
        return "0"

    try:
        # Parse and re-format to ensure valid number
        value = float(clean)
        return str(abs(value))
    except ValueError:
        return "0"


def _normalize_type(type_str: str) -> str:
    """
    Normalize transaction type to "Deposit" or "Withdrawal".

    Args:
        type_str: Transaction type string

    Returns:
        str: "Deposit" or "Withdrawal"
    """
    if not type_str:
        return "Deposit"  # Default

    type_lower = str(type_str).strip().lower()

    # Check for withdrawal indicators
    withdrawal_keywords = ['withdrawal', 'debit', 'dr', 'out', 'payment', 'charge', 'expense']
    if any(kw in type_lower for kw in withdrawal_keywords):
        return "Withdrawal"

    # Check for deposit indicators
    deposit_keywords = ['deposit', 'credit', 'cr', 'in', 'income', 'receipt', 'transfer in']
    if any(kw in type_lower for kw in deposit_keywords):
        return "Deposit"

    # If exact match after title case
    if type_str.strip() in ["Deposit", "Withdrawal"]:
        return type_str.strip()

    # Default to Deposit
    return "Deposit"


# //// Neoffice — POST only (it creates a scan), as ERPNext v16 and v15-hotfix do for what writes.
@frappe.whitelist(methods=["POST"])
def create_document_scan_for_bank_statement(file_url: str, force_create: bool = False) -> dict:
    """
    Create a Document Scan for bank statement extraction.
    OCR runs in background via frappe.enqueue.
    Returns immediately with document_scan_name.

    Args:
        file_url: Frappe file URL to the bank statement PDF
        force_create: If True, create with suffix if duplicate exists

    Returns:
        dict: {
            "success": bool,
            "document_scan_name": str,
            "message": str,
            "duplicate": bool (if a duplicate exists),
            "existing_name": str (name of existing document if duplicate)
        }
    """
    import json
    from datetime import date

    # //// Neoffice — the right start_ocr_processing asks for the import this scan is made for, and the one to make a scan. Asked
    # //// before the try below, whose handler turns every error into a reply and a line of the error log.
    frappe.has_permission("Mint Bank Statement Import", ptype="write", throw=True)
    frappe.has_permission("Document Scan", ptype="create", throw=True)

    if not file_url:
        return {
            "success": False,
            "message": _("Please provide a file_url parameter")
        }

    frappe.logger().info(f"[Mint Nora OCR] Creating Document Scan for bank statement: {file_url}")

    try:
        # Generate base document name
        today = date.today().isoformat()
        file_name = file_url.split("/")[-1].replace(".pdf", "").replace(".PDF", "")
        base_name = f"{today}_BankStatement_{file_name}"
        generated_name = base_name

        # Check if document with this name already exists
        if frappe.db.exists("Document Scan", base_name):
            if not force_create:
                # Return duplicate info so frontend can ask user
                return {
                    "success": False,
                    "duplicate": True,
                    "existing_name": base_name,
                    "message": _("A Document Scan with this name already exists")
                }
            else:
                # Find next available suffix
                suffix = 2
                while frappe.db.exists("Document Scan", f"{base_name}-{suffix}"):
                    suffix += 1
                generated_name = f"{base_name}-{suffix}"

        # Create Document Scan with bank statement prompt via neoffice_theme API
        # CRITICAL: ocr_params forces page-by-page processing — bank statements
        # must process ALL pages, never use two-pass/hybrid which skip pages
        result = frappe.call(
            "neoffice_theme.neoffice_theme.doctype.document_scan.document_scan.create_document_scan_from_json",
            json_data=json.dumps({
                "generated_document_name": generated_name,
                "source_file": file_url,
                "document_type": "Other",  # Bank Statement
                "custom_prompt": BANK_STATEMENT_PROMPT,
                "custom_schema": BANK_STATEMENT_SCHEMA,
                "ocr_params": {
                    "document_type": "bank_statement",
                    "use_page_splitting": True,
                    "pages_per_batch": 1,
                    "page_delay": 2.0,
                }
            })
        )

        if result.get("success"):
            frappe.logger().info(f"[Mint Nora OCR] Document Scan created: {result.get('name')}")
            return {
                "success": True,
                "document_scan_name": result.get("name"),
                "message": _("Bank statement processing started")
            }
        else:
            return {
                "success": False,
                "message": result.get("message", _("Failed to create Document Scan"))
            }

    except Exception as e:
        frappe.log_error("Bank Statement Document Scan Creation Failed", frappe.get_traceback())
        return {
            "success": False,
            "message": str(e)
        }


@frappe.whitelist()
def check_document_scan_status(document_scan_name: str) -> dict:
    """
    Check the OCR status of a Document Scan.

    Args:
        document_scan_name: Name of the Document Scan

    Returns:
        dict: {
            "status": "Pending" | "Processing" | "Completed" | "Failed",
            "ocr_status": str,
            "transactions": list (if completed),
            "error": str (if failed)
        }
    """
    if not document_scan_name:
        return {"status": "Error", "error": _("Missing document_scan_name")}

    try:
        doc = frappe.get_doc("Document Scan", document_scan_name)
        # //// Neoffice — the lines of a statement are told to whoever may read the scan they come from.
        doc.check_permission("read")

        if doc.ocr_status == "Completed":
            # Extract transactions from ocr_results
            transactions = extract_transactions_from_document_scan(doc)
            return {
                "status": "Completed",
                "ocr_status": doc.ocr_status,
                "transactions": transactions,
                "count": len(transactions)
            }

        elif doc.ocr_status == "Failed":
            return {
                "status": "Failed",
                "ocr_status": doc.ocr_status,
                "error": doc.ocr_error or _("OCR processing failed")
            }

        else:
            # Still processing
            return {
                "status": "Processing",
                "ocr_status": doc.ocr_status
            }

    # //// Neoffice — a refusal stays a refusal: the last handler would answer it as a status.
    except frappe.PermissionError:
        raise
    except frappe.DoesNotExistError:
        return {"status": "Error", "error": _("Document Scan not found")}
    except Exception as e:
        return {"status": "Error", "error": str(e)}


def extract_transactions_from_document_scan(doc) -> list:
    """
    Extract and normalize transactions from a completed Document Scan.

    Args:
        doc: Document Scan document with ocr_results

    Returns:
        list: Normalized transactions
    """
    import json

    if not doc.ocr_results:
        return []

    try:
        data = json.loads(doc.ocr_results)
    except json.JSONDecodeError:
        frappe.logger().warning(f"[Mint Nora OCR] Invalid JSON in ocr_results for {doc.name}")
        return []

    # Handle both array and dict formats
    if isinstance(data, dict):
        # If it's a dict, it might have a 'transactions' key or be an invoice format
        data = data.get("transactions", [])

    if not isinstance(data, list):
        return []

    # Normalize transactions
    normalized_transactions = []
    for tx in data:
        if not isinstance(tx, dict):
            continue

        normalized = {
            "date": _normalize_date(tx.get("date", "")),
            "amount": _normalize_amount(tx.get("amount", "0")),
            "type": _normalize_type(tx.get("type", "")),
            "description": str(tx.get("description", "") or "").strip()
        }

        if normalized["amount"] and normalized["amount"] != "0":
            normalized_transactions.append(normalized)

    return normalized_transactions


# //// Neoffice — #3467: a balance as a number, None when the statement prints none (`_normalize_amount` drops the sign).
def _printed_balance(value) -> float | None:
    """The balance Nora read, signed; None for an empty answer, a text, or an amount that is not one."""
    import re

    text = str(value or "").strip()
    if not re.search(r"\d", text):
        return None
    amount = float(_normalize_amount(text))
    return -amount if text.startswith(("-", "\u2212", "\u2013")) or text.endswith("-") else amount


def _ocr_statement_header(file_url: str) -> dict:
    """Read the account header (bank_name, account_iban, period) and the two
    balances printed on the statement with a SEPARATE OCR pass.

    The transaction pass must return an ARRAY (required for NORA's paged merge),
    so it cannot also carry object-level header fields. We therefore OCR page 1
    — where the account header lives — and the last one — where the closing
    balance often is — with page-splitting disabled (one response, no merge).
    Best-effort: returns {} on any failure.
    """
    import os

    if not file_url or not file_url.lower().endswith(".pdf"):
        return {}

    if file_url.startswith("/private/files/"):
        path = frappe.get_site_path("private", "files", file_url.replace("/private/files/", ""))
    elif file_url.startswith("/files/"):
        path = frappe.get_site_path("public", "files", file_url.replace("/files/", ""))
    else:
        path = frappe.get_site_path(file_url.lstrip("/"))
    if not os.path.exists(path):
        return {}

    tmp_file = None
    try:
        import fitz

        # Extract page 1, and the last one, into a temporary PDF.
        src = fitz.open(path)
        first = fitz.open()
        first.insert_pdf(src, from_page=0, to_page=0)
        if len(src) > 1:
            first.insert_pdf(src, from_page=len(src) - 1, to_page=len(src) - 1)
        pdf_bytes = first.tobytes()
        src.close()
        first.close()

        tmp_file = frappe.get_doc({
            "doctype": "File",
            "file_name": f"stmt_header_{frappe.generate_hash(length=8)}.pdf",
            "content": pdf_bytes,
            "is_private": 1,
        }).insert(ignore_permissions=True)

        result = frappe.call(
            "nora.api.ocr.ocr_process",
            file_url=tmp_file.file_url,
            prompt=STATEMENT_HEADER_PROMPT,
            output_schema=STATEMENT_HEADER_SCHEMA,
            create_document_scan=False,
            add_to_rag=False,
            validate_hallucination=False,
            use_page_splitting=False,
            max_retries=1,
        )
        data = result.get("data") if isinstance(result, dict) else None
        if not isinstance(data, dict):
            return {}
        return {
            "bank_name": (data.get("bank_name") or "").strip(),
            "account_iban": (data.get("account_iban") or "").strip().replace(" ", ""),
            "period_start": (data.get("period_start") or "").strip(),
            "period_end": (data.get("period_end") or "").strip(),
            "opening_balance": _printed_balance(data.get("opening_balance")),
            "closing_balance": _printed_balance(data.get("closing_balance")),
        }
    except Exception as e:
        frappe.logger().warning(f"[Mint] statement header OCR failed: {e}")
        return {}
    finally:
        if tmp_file:
            try:
                frappe.delete_doc("File", tmp_file.name, ignore_permissions=True, force=True)
            except Exception:
                pass


# //// Neoffice — added (#3467), no upstream equivalent.
def _period_holds_the_lines(transactions, period_start: str, period_end: str) -> bool:
    """Whether every line is of the period the first page prints. A PDF made of several statements put end to end holds
    lines of months the period does not name, and the balances read are not those these lines lead from and to. A week of
    grace: a line can carry the date of its value. A side of the period that was not read as a whole date is not asked."""
    from datetime import date

    from frappe.utils import add_days, getdate

    def day(text):
        try:
            return date.fromisoformat(text)
        except ValueError:
            return None  # empty, or a month alone: Frappe would complete it with today's day

    start, end = day(period_start), day(period_end)
    start, end = start and add_days(start, -7), end and add_days(end, 7)
    dates = [getdate(line.date) for line in transactions]
    return not any((start and line < start) or (end and line > end) for line in dates)


def _apply_statement_metadata(mbsi, scan_name: str, meta: dict) -> None:
    """Apply OCR-extracted statement metadata to the import and its scan:
    - auto-fill the import's bank_account by matching the account IBAN
    - store the IBAN on the Document Scan (bank reference)
    - rename the Document Scan to a readable "Relevé <bank> <period>"
    - hold the lines against the two printed balances (#3467)
    Best-effort: any missing field is skipped; the caller saves the MBSI.
    """
    bank_name = meta.get("bank_name") or ""
    account_iban = meta.get("account_iban") or ""
    period_start = meta.get("period_start") or ""
    period_end = meta.get("period_end") or ""

    # //// Neoffice — #3467: both balances or none, one alone proves nothing; and only over the lines of their period.
    balances = (meta.get("opening_balance"), meta.get("closing_balance"))
    if None not in balances and _period_holds_the_lines(mbsi.transactions, period_start, period_end):
        mbsi.hold_against_the_balances(*balances)

    # 1. Auto-match the company bank account from the IBAN (only if unset).
    if account_iban and not mbsi.bank_account:
        from mint.mint.doctype.mint_bank_statement_import.mint_bank_statement_import import (
            _find_bank_account_by_iban,
        )

        matched = _find_bank_account_by_iban(account_iban)
        if matched:
            mbsi.bank_account = matched

    if not scan_name:
        return

    # 2. Store the IBAN on the Document Scan as the bank reference.
    if account_iban:
        try:
            frappe.db.set_value("Document Scan", scan_name, "iban", account_iban)
        except Exception:
            pass

    # 3. Rename the Document Scan to "Relevé <bank> <period>" for readability.
    if bank_name:
        if period_start and period_end:
            period = f"{period_start} - {period_end}"
        else:
            period = period_end or period_start
        new_name = " ".join(p for p in ["Relevé", bank_name, period] if p)
        new_name = new_name.replace("/", "-").strip()[:140]
        if new_name and new_name != scan_name and not frappe.db.exists("Document Scan", new_name):
            try:
                frappe.rename_doc(
                    "Document Scan", scan_name, new_name, force=True, show_alert=False
                )
                mbsi.document_scan_name = new_name
            except Exception as e:
                frappe.logger().warning(f"[Mint] Could not rename Document Scan: {e}")


# //// Neoffice — POST only (it writes), as ERPNext v16 and v15-hotfix do; the desk form calls it with frappe.call (POST).
@frappe.whitelist(methods=["POST"])
def start_ocr_processing(docname: str, force_create: bool = False) -> dict:
    """
    Start async OCR processing via Document Scan for a Mint Bank Statement Import.
    Returns immediately with status.

    Args:
        docname: Name of the Mint Bank Statement Import document
        force_create: If True, create new scan even if duplicate exists (with suffix)

    Returns:
        dict with status, document_scan_name, and message
        If duplicate exists and force_create=False, returns duplicate info
    """
    doc = frappe.get_doc("Mint Bank Statement Import", docname)
    # //// Neoffice — the code below inserts and saves with ignore_permissions, so the right is tested here.
    doc.check_permission("write")

    if not doc.file:
        frappe.throw(_("Please upload a file"))

    # Create Document Scan for bank statement (OCR runs in background)
    result = create_document_scan_for_bank_statement(doc.file, force_create=force_create)

    # Handle duplicate case
    if result.get("duplicate"):
        return {
            "status": "Duplicate",
            "existing_name": result.get("existing_name"),
            "message": result.get("message")
        }

    if result.get("success"):
        doc.document_scan_name = result.get("document_scan_name")
        doc.ocr_status = "Processing"
        doc.save()
        return {
            "status": "Processing",
            "document_scan_name": result.get("document_scan_name"),
            "message": _("OCR processing started")
        }
    else:
        doc.ocr_status = "Failed"
        doc.error = result.get("message")
        doc.save()
        frappe.throw(result.get("message"))


# //// Neoffice — #3467: the answer the form waits for. It counts the lines that are in the table: the rows read without a date
# //// are not, and they were counted here: « 380 transactions found » over a table of 367. The import names them.
def _the_reading_is_finished(count: int) -> dict:
    return {"status": "Completed", "count": count, "message": _("{0} transactions extracted").format(count)}


def _finish_the_reading(doc, transactions: list) -> dict:
    """Fill the import from its scan: the lines, then what the statement prints of itself (bank, IBAN, period, balances)."""
    # Bank, IBAN and period: best-effort, a statement without them is imported all the same.
    meta = {}
    try:
        meta = _ocr_statement_header(frappe.get_doc("Document Scan", doc.document_scan_name).source_file) or {}
    except Exception as e:
        frappe.logger().warning(f"[Mint] statement header not read: {e}")

    # //// Neoffice — #3467: read with a lock, so what another request wrote is seen by one that began before it ended.
    if frappe.db.get_value(doc.doctype, doc.name, "ocr_status", for_update=True) == "Completed":
        return _the_reading_is_finished(len([line for line in transactions if line.get("date")]))

    doc._populate_transactions(transactions)
    if any(value not in (None, "") for value in meta.values()):
        try:
            # Match the company bank account from the IBAN, store the IBAN on the scan, name the scan after its period.
            _apply_statement_metadata(doc, doc.document_scan_name, meta)
        except Exception as e:
            frappe.logger().warning(f"[Mint] statement metadata apply failed: {e}")

    doc.ocr_status = "Completed"
    doc.status = "Completed"
    doc.save()
    return _the_reading_is_finished(len(doc.transactions))


# //// Neoffice — POST only (it writes the transactions once the scan is done); the desk form polls it with frappe.call (POST).
@frappe.whitelist(methods=["POST"])
def check_ocr_processing_status(docname: str) -> dict:
    """
    Check OCR processing status and populate transactions if completed.
    Called by frontend polling.

    Args:
        docname: Name of the Mint Bank Statement Import document

    Returns:
        dict with status, count (if completed), or error (if failed)
    """
    doc = frappe.get_doc("Mint Bank Statement Import", docname)
    # //// Neoffice — it saves with ignore_permissions further down, so the right is tested here.
    doc.check_permission("write")

    if not doc.document_scan_name:
        return {"status": "Not Started"}

    # //// Neoffice — #3467: finished already. Asked once more (a second tab), it filled the table again, over the lines a
    # //// person had corrected since.
    if doc.ocr_status == "Completed":
        return _the_reading_is_finished(len(doc.transactions))

    result = check_document_scan_status(doc.document_scan_name)

    if result.get("status") == "Completed":
        # //// Neoffice — #3467: one request finishes a reading. The form asks every two seconds and reading the header takes
        # //// longer: the next requests did the same work, and the accountant was shown « has been modified after you have
        # //// opened it » over a statement read without a fault. The others are told that it is still being read.
        finishing = frappe.cache().lock(frappe.cache().make_key(f"mint_pdf_reading|{doc.name}"), timeout=600)
        if not finishing.acquire(blocking=False):
            return {"status": "Processing"}
        try:
            return _finish_the_reading(doc, result.get("transactions", []))
        finally:
            try:
                finishing.release()
            except LockError:  # held longer than its ten minutes: already given back
                pass

    elif result.get("status") == "Failed":
        doc.ocr_status = "Failed"
        doc.error = result.get("error")
        doc.status = "Error"
        doc.save()
        return {
            "status": "Failed",
            "error": result.get("error")
        }

    else:
        # Still processing
        return {"status": "Processing"}


# //// Neoffice — POST only (it creates an import), as ERPNext v16 and v15-hotfix do for what writes.
@frappe.whitelist(methods=["POST"])
def create_import_from_document_scan(document_scan_name: str, bank_account: str = None) -> dict:
    """Create a Mint Bank Statement Import from an EXISTING Document Scan.

    Entry point for the Neoffice "Document Scan" flow: when a user scans or
    imports a document and marks it as a bank statement, the Document Scan
    routes it here. Unlike start_ocr_processing (which creates a brand new
    Document Scan via create_document_scan_for_bank_statement), this REUSES the
    existing scan so we never end up with two Document Scans for one file.

    For PDF scans, OCR is (re)started in bank-statement mode on the existing
    Document Scan and the import is returned with ocr_status="Processing" — the
    Mint form's onload_post_render then resumes polling automatically. For XML
    files, no OCR is needed (the Mint form offers XML parsing on open).

    Args:
        document_scan_name: name of the source Document Scan
        bank_account: company Bank Account to import into (optional here; the
            Mint form still requires it before the transactions are submitted)

    Returns:
        dict: {"success", "name" (MBSI), "file_type", "message"}
    """
    import json

    scan = frappe.get_doc("Document Scan", document_scan_name)
    # //// Neoffice — the scan is named by the request and everything below ignores permissions (the import is
    # //// inserted and the scan reconfigured and restarted with ignore_permissions): without these three
    # //// rights any signed-in account, a portal customer included, could import the file of another user's scan.
    scan.check_permission("write")
    frappe.has_permission("Mint Bank Statement Import", ptype="create", throw=True)
    if bank_account:
        frappe.has_permission("Bank Account", ptype="read", doc=bank_account, throw=True)
    # //// Neoffice — a PDF split into its documents (neoffice_theme's Document Scan, `bundle_reading`,
    # //// neoffice-maintenance#3768) is never imported whole: its documents are its children, each read and
    # //// imported on its own. Refused before anything is made; the refusal is the theme's, which with its key on
    # //// reads the scan again `for update`, behind the job that splits the PDF.
    refuse_split_origin = frappe.get_attr(  # //// Neoffice — the theme's refusal, see above
        "neoffice_theme.neoffice_theme.doctype.document_scan.document_scan.refuse_split_origin"
    )
    refuse_split_origin(scan)  # //// Neoffice — before the import is made and the scan reconfigured

    if not scan.source_file:
        frappe.throw(_("This Document Scan has no source file to import."))

    # Detect file type from the source file extension.
    lower = scan.source_file.lower()
    is_xml = (
        lower.endswith(".xml")
        or lower.endswith(".camt")
        or lower.endswith(".camt053")
    )
    file_type = "XML" if is_xml else "PDF"

    # Reuse an existing draft import for this scan instead of creating duplicates.
    existing = frappe.db.get_value(
        "Mint Bank Statement Import",
        {"document_scan_name": scan.name, "docstatus": 0},
        ["name", "file_type"],
        as_dict=True,
    )
    if existing:
        return {
            "success": True,
            "name": existing.name,
            "file_type": existing.file_type or file_type,
            "message": _("An import already exists for this scan"),
        }

    # Create the Mint Bank Statement Import linked back to this scan.
    mbsi = frappe.get_doc({
        "doctype": "Mint Bank Statement Import",
        "bank_account": bank_account or None,
        "file": scan.source_file,
        "file_type": file_type,
        "document_scan_name": scan.name,
    })
    # bank_account is enforced by the form before submit, not at creation.
    mbsi.flags.ignore_mandatory = True
    mbsi.insert(ignore_permissions=True)

    if file_type == "PDF":
        # Reconfigure the existing scan for bank-statement OCR and restart it,
        # mirroring neoffice_theme document_scan.retry_ocr but with the
        # bank-statement prompt/schema/params instead of the invoice ones.
        scan.document_type = "Bank Statement"
        scan.custom_prompt = BANK_STATEMENT_PROMPT
        scan.custom_schema = json.dumps(BANK_STATEMENT_SCHEMA)
        scan.ocr_params = json.dumps({
            "document_type": "bank_statement",
            "use_page_splitting": True,
            "pages_per_batch": 1,
            "page_delay": 2.0,
        })
        scan.ocr_status = "Pending"
        scan.status = "Processing"
        if hasattr(scan, "ocr_error"):
            scan.ocr_error = None
        if hasattr(scan, "ocr_processing_time"):
            scan.ocr_processing_time = 0.0
        scan.save(ignore_permissions=True)

        mbsi.ocr_status = "Processing"
        mbsi.save(ignore_permissions=True)
        frappe.db.commit()

        # Run OCR in the background (same enqueue path as document_scan).
        frappe.enqueue(
            "neoffice_theme.neoffice_theme.doctype.document_scan.document_scan.process_ocr",
            doc_name=scan.name,
            queue="short",
            timeout=600,
        )

        return {
            "success": True,
            "name": mbsi.name,
            "file_type": file_type,
            "message": _("Bank statement analysis started"),
        }

    # XML: mark the scan as a bank statement; the Mint form handles parsing.
    scan.document_type = "Bank Statement"
    scan.save(ignore_permissions=True)
    frappe.db.commit()

    return {
        "success": True,
        "name": mbsi.name,
        "file_type": file_type,
        "message": _("Bank statement import created"),
    }
