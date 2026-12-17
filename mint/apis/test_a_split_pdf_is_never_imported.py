# //// Neoffice — added file (no upstream equivalent): a PDF split into its documents is never imported whole
# //// (neoffice-maintenance#3768, mint's part of its test 7).
"""
A bank statement is never imported from a PDF split into its documents.

A scanned PDF that holds several documents is split into one scan per document: the PDF stays as their origin, and
nothing is ever made from it. mint makes two things from a scan: the import (``create_import_from_document_scan``),
and, when a PDF import is submitted, its Bank Transactions and the scan marked « Processed »
(``_submit_pdf_transactions``). Both refuse an origin before anything is made, with the split's key on and off (the
key turned off after a split). An ordinary scan goes on as before. The act is played by an accountant; the scenery is
Administrator's, and it is removed after each test. Without neoffice_theme's split, there is nothing to test.

Run (on the clone of production, never on a live site):
    bench --site prodclone.local run-tests --app mint --module mint.apis.test_a_split_pdf_is_never_imported
"""

import json
import unittest
from unittest.mock import patch

import frappe
from frappe.tests.roles import as_role
from frappe.tests.utils import FrappeTestCase

from mint.apis.nora_ocr import create_import_from_document_scan

SCAN = "Document Scan"
IMPORT = "Mint Bank Statement Import"
SPLITTER = "neoffice_theme.neoffice_theme.doctype.document_scan.document_scan"
KEY = "nora_scan_bundle"  # the split's key
PREFIX = "_TestSplitPdfMint_"
SPLIT = json.dumps({"state": "split", "documents": [{"pages": "1"}, {"pages": "2"}]})
LINE = {
    "date": "2026-11-30",
    "amount": 120.0,
    "type": "Deposit",
    "description": f"{PREFIX}an invented line",
}
SEEN = ["status", "ocr_status", "document_type", "bundle_reading", "modified"]


def _purge():
    names = frappe.get_all(
        SCAN, filters={"generated_document_name": ["like", f"{PREFIX}%"]}, pluck="name"
    )
    if names:
        for name in frappe.get_all(
            IMPORT, filters={"document_scan_name": ["in", names]}, pluck="name"
        ):
            frappe.delete_doc(IMPORT, name, force=True, ignore_permissions=True)
        frappe.db.delete(
            SCAN, {"name": ["in", names]}
        )  # by the database: an invented scan has no file to keep
    frappe.db.delete("Bank Transaction", {"description": LINE["description"]})


def _scan(label, extension, split=False):
    doc = frappe.get_doc(
        {
            "doctype": SCAN,
            "generated_document_name": f"{PREFIX}{label}",
            "source_file": f"/private/files/{PREFIX}{label}.{extension}",
            "document_type": "Bank Statement",
        }
    )
    doc.insert(ignore_permissions=True)
    if split:
        # a split PDF as a site that split it still keeps it: the theme no longer writes « Split » (15.12.2026) and
        # refuses it from anyone, so the scenery is written by the database
        frappe.db.set_value(
            SCAN,
            doc.name,
            {"bundle_reading": SPLIT, "status": "Split", "ocr_status": "Split"},
            update_modified=False,
        )
    return doc.name


def _seen(name):
    return frappe.db.get_value(SCAN, name, SEEN, as_dict=True)


class TestASplitPdfIsNeverImported(FrappeTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not frappe.db.exists("DocType", SCAN) or not frappe.get_meta(SCAN).has_field(
            "bundle_reading"
        ):
            raise unittest.SkipTest(
                "the split of a PDF (neoffice_theme) is not on this site"
            )
        cls.refused = frappe.get_attr(f"{SPLITTER}.SplitPDFError")

    def setUp(self):
        frappe.set_user("Administrator")
        _purge()
        queued = patch("frappe.enqueue")  # no reading ever starts
        queued.start()
        self.addCleanup(queued.stop)
        self.addCleanup(self._purge_after)
        self.origin = _scan("origin", "pdf", split=True)
        self.ordinary = _scan("ordinary", "xml")
        frappe.db.commit()  # nosemgrep — the import commits; the scenery is removed after
        self.before = _seen(self.origin)
        self.assertEqual(
            (self.before.status, self.before.ocr_status),
            ("Split", "Split"),
            "the scenery is a split PDF",
        )

    def _purge_after(self):
        frappe.set_user("Administrator")
        _purge()
        frappe.db.commit()  # nosemgrep

    def imports_of(self, scan):
        return frappe.db.count(IMPORT, {"document_scan_name": scan})

    def test_no_import_is_made_from_a_split_pdf(self):
        for key in (0, 1):
            with self.subTest(key=key), patch.dict(frappe.conf, {KEY: key}):
                with as_role("accountant"), self.assertRaises(self.refused):
                    create_import_from_document_scan(self.origin)
                # refused before the import is inserted, not later by the scan's own validation
                self.assertEqual(self.imports_of(self.origin), 0)
        self.assertEqual(_seen(self.origin), self.before)

    def test_an_import_from_an_ordinary_scan_is_made_as_before(self):
        with as_role("accountant"):
            made = create_import_from_document_scan(self.ordinary)
        self.assertTrue(made["success"], made)
        self.assertEqual(made["file_type"], "XML")
        self.assertEqual(self.imports_of(self.ordinary), 1)

    def submit(self, scan, lines=()):
        """The PDF branch of the submit, as for an accountant; the rule engine it then runs on every transaction of
        the site is a stand-in (the clone holds real ones)."""
        statement = frappe.new_doc(IMPORT)
        statement.update({"file_type": "PDF", "document_scan_name": scan})
        for line in lines:
            statement.append("transactions", line)
        with (
            patch("mint.apis.rules.run_rule_evaluation") as rules,
            as_role("accountant"),
        ):
            statement._submit_pdf_transactions()
        return rules

    def test_the_submit_of_an_import_from_a_split_pdf_makes_nothing(self):
        for key in (0, 1):
            with self.subTest(key=key), patch.dict(frappe.conf, {KEY: key}):
                with self.assertRaises(self.refused):
                    self.submit(self.origin, [LINE])
                # refused before its first Bank Transaction, and the PDF is not marked « Processed »
                self.assertEqual(
                    frappe.db.count(
                        "Bank Transaction", {"description": LINE["description"]}
                    ),
                    0,
                )
        self.assertEqual(_seen(self.origin), self.before)

    def test_the_submit_of_an_import_from_an_ordinary_scan_marks_it_processed_as_before(
        self,
    ):
        for key in (0, 1):
            with self.subTest(key=key), patch.dict(frappe.conf, {KEY: key}):
                rules = self.submit(self.ordinary)
                self.assertEqual(
                    frappe.db.get_value(SCAN, self.ordinary, "status"), "Processed"
                )
                rules.assert_called_once()
