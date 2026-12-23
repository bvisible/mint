# //// Neoffice — added file (no upstream equivalent): a bank statement read as it is written (#1489).
"""
Amounts, dates and balances of a statement file are read as the bank wrote them.

A decimal comma was dropped ("12,50" was read 1250.00), a Date column in first position was replaced by a later
"Value Date" column, the date cells of an .xls (plain numbers for xlrd) made every row be skipped, and an overdrawn account
could not be imported because its closing balance is below zero.

On Frappe 16 the import is ERPNext's (Bank Statement Import Log), and our fork of it carries the corrections. They are held
here, with the bank's other tests, because this suite is played at every push.
"""

import unittest
from datetime import date, datetime
from unittest import mock

import frappe

from erpnext.accounts.doctype.bank_statement_import_log import bank_statement_import_log as statement_import
from erpnext.accounts.doctype.bank_statement_import_log.bank_statement_import_log import (
    closing_balance_of,
    compute_final_transactions,
    detect_column_mapping,
    excel_serial_to_datetime,
    extract_transaction_rows,
    get_float_amount,
)

SEPARATE = "Separate columns for withdrawal and deposit"

HEADER = ["Date", "Description", "Withdrawal", "Deposit", "Balance"]
MAPPING = {"Date": 0, "Description": 1, "Withdrawal": 2, "Deposit": 3, "Balance": 4}
# 1 October 2026 as xlrd hands a date cell over: the days since 1899-12-30
SERIAL = float((date(2026, 10, 1) - date(1899, 12, 30)).days)


class TestAmountsAreReadWithTheirDecimalMark(unittest.TestCase):
    def test_a_decimal_comma_is_a_decimal_mark(self):
        for text, expected in [
            ("12,50", 12.5),
            ("1850,50", 1850.5),
            ("1.850,50", 1850.5),
            ("1 850,50", 1850.5),
            ("-12,50", -12.5),
            ("12,5", 12.5),
            ("CHF 12,50", 12.5),
            ("12,50 CR", 12.5),
        ]:
            with self.subTest(text=text):
                self.assertEqual(get_float_amount(text), expected)

    def test_a_comma_that_separates_thousands_is_still_dropped(self):
        for text, expected in [
            ("1,250", 1250.0),
            ("1,850.50", 1850.5),
            ("1,234,567", 1234567.0),
            ("-1,250.00", -1250.0),
            ("1'850.50", 1850.5),
        ]:
            with self.subTest(text=text):
                self.assertEqual(get_float_amount(text), expected)

    def test_what_was_read_before_is_read_the_same(self):
        for text, expected in [
            ("12.50", 12.5),
            ("12.50 CR", 12.5),
            ("DR 12.50", 12.5),
            ("-12.50", -12.5),
            (1250, 1250.0),
            (12.5, 12.5),
            # an .xlsx gives the number itself: a balance of exactly 0 is a figure, as « 0.00 » is
            (0, 0.0),
            (0.0, 0.0),
            ("0.00", 0.0),
        ]:
            with self.subTest(text=text):
                self.assertEqual(get_float_amount(text), expected)

    def test_what_is_not_an_amount_is_none(self):
        for text in ("", None, "n/a", ",", "-"):
            with self.subTest(text=text):
                self.assertIsNone(get_float_amount(text))


class TestADateColumnInFirstPositionIsKept(unittest.TestCase):
    def _mapping(self, header):
        return [column["maps_to"] for column in detect_column_mapping(header)]

    def test_a_value_date_column_does_not_replace_the_date_column(self):
        self.assertEqual(
            self._mapping(["Date", "Description", "Value Date", "Amount"]),
            ["Date", "Description", "Do not import", "Amount"],
        )

    def test_the_first_column_of_a_kind_wins_wherever_it_stands(self):
        self.assertEqual(self._mapping(["Description", "Date", "Value Date", "Amount"])[1:3], ["Date", "Do not import"])


class TestAnXlsDateIsADate(unittest.TestCase):
    def test_a_serial_number_is_the_day_it_counts_from(self):
        self.assertEqual(excel_serial_to_datetime(SERIAL), datetime(2026, 10, 1))
        self.assertEqual(excel_serial_to_datetime(46296), datetime(2026, 10, 1))

    def test_what_is_not_a_date_serial_is_left_as_it_came(self):
        today = datetime(2026, 10, 1)
        for value in ("2026-10-01", today, None, True, 4.5, 995.5, 20261001, 20261001.0, ""):
            with self.subTest(value=value):
                self.assertEqual(excel_serial_to_datetime(value), value)

    def test_the_rows_of_an_xls_are_transactions(self):
        rows, start, end = extract_transaction_rows(
            [HEADER, [SERIAL, "Coffee", 4.5, "", 995.5], [SERIAL + 1, "Salary", "", 3000.0, 3995.5]],
            MAPPING,
            0,
        )

        self.assertEqual([r["description"] for r in rows], ["Coffee", "Salary"])
        self.assertEqual([r["date"] for r in rows], [datetime(2026, 10, 1), datetime(2026, 10, 2)])
        self.assertEqual((start, end), (1, 2))

        final = compute_final_transactions(rows, rows[0]["date_format"], SEPARATE)
        self.assertEqual([t["date"] for t in final], ["2026-10-01", "2026-10-02"])
        self.assertEqual([(t["withdrawal"], t["deposit"]) for t in final], [(4.5, None), (None, 3000.0)])
        self.assertEqual(closing_balance_of(final), 3995.5)

    def test_a_number_that_is_not_a_date_still_skips_the_row(self):
        rows, start, end = extract_transaction_rows([HEADER, [20261001.0, "Coffee", "4.50", "", ""]], MAPPING, 0)

        self.assertEqual((rows, start, end), ([], None, None))


class TestTheClosingBalanceOfAStatement(unittest.TestCase):
    def test_the_balance_of_the_last_day_is_read_with_its_sign(self):
        rows = [
            {"date": "2026-10-01", "balance": "-250.00"},
            {"date": "2026-10-02", "balance": "-1,250.00"},
        ]

        self.assertEqual(closing_balance_of(rows), -1250.0)
        # the statement written from the newest line to the oldest
        self.assertEqual(closing_balance_of(rows[::-1]), -1250.0)
        self.assertIsNone(closing_balance_of([]))
        self.assertIsNone(closing_balance_of([{"date": "2026-10-01"}]))

    def import_with(self, *rows, header=HEADER):
        """The act of the button « Import » on a statement read from the database, where an unset amount is 0; returns the
        call that writes the balance of the bank account."""
        columns = [frappe._dict(column) for column in detect_column_mapping(header)]
        log = statement_import.BankStatementImportLog.__new__(statement_import.BankStatementImportLog)
        log.__dict__.update(
            doctype="Bank Statement Import Log",
            name="LOG-1",
            status="Not Started",
            bank_account="BA-1",
            file="/files/statement.csv",
            detected_header_index=0,
            detected_date_format="%Y-%m-%d",
            detected_amount_format=SEPARATE,
            column_mapping=columns,
            end_date="2026-10-02",
            closing_balance=get_float_amount(rows[-1][4]) or 0.0 if len(rows[-1]) > 4 else 0.0,
        )
        with (
            mock.patch.object(statement_import.frappe, "get_value", side_effect=[("Company", "Account", 1, 0), "CHF"]),
            mock.patch.object(statement_import.frappe, "get_doc"),
            mock.patch.object(statement_import.frappe, "publish_realtime"),
            mock.patch.object(log.__class__, "is_pdf", return_value=False),
            mock.patch.object(log.__class__, "get_data", return_value=[header, *rows]),
            mock.patch.object(log.__class__, "save"),
            mock.patch.object(statement_import, "_set_closing_balance_as_per_statement") as store,
            mock.patch(
                "erpnext.accounts.doctype.bank_transaction_rule.bank_transaction_rule.run_rule_evaluation"
            ),
        ):
            log.insert_transactions()
        return store

    def ending_on(self, balance):
        return self.import_with(["2026-10-01", "Coffee", "4.50", "", "1"], ["2026-10-02", "Fee", "2", "", balance])

    def test_an_overdrawn_account_has_its_balance_stored(self):
        self.assertEqual(self.ending_on("-250.00").call_args.args[2], -250.0)

    def test_a_statement_that_ends_on_zero_has_its_balance_stored(self):
        for zero in ("0.00", 0):
            with self.subTest(zero=zero):
                self.assertEqual(self.ending_on(zero).call_args.args[2], 0.0)

    def test_a_balance_above_zero_is_stored_as_before(self):
        self.assertEqual(self.ending_on("1500.00").call_args.args[2], 1500.0)

    def test_a_statement_with_no_balance_stores_none(self):
        without_column = [["2026-10-02", "Fee", "2", ""]]
        self.assertEqual(self.import_with(*without_column, header=HEADER[:4]).call_count, 0)
        self.assertEqual(self.ending_on("").call_count, 0)

    def test_the_log_field_accepts_a_negative_balance(self):
        meta = frappe.get_meta("Bank Statement Import Log")

        self.assertFalse(meta.get_field("closing_balance").non_negative)
