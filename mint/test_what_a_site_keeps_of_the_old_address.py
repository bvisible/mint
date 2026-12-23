# //// Neoffice — added file (no upstream equivalent).
# ////
# //// WHAT A SITE KEEPS OF THE BANK'S OLD ADDRESS FOLLOWS THE BANK (old_address.py).

import frappe
from frappe.tests.utils import FrappeTestCase

from mint import old_address
from mint.patches.v16_0 import move_the_old_address as patch


class TestWhatASiteKeepsOfTheOldAddress(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")

	def shortcuts_of(self, *urls):
		title = f"Bank addresses {frappe.generate_hash(length=6)}"
		space = frappe.new_doc("Workspace")
		space.update({"title": title, "label": title, "public": 1, "module": "Accounts", "content": "[]"})
		for number, url in enumerate(urls):
			space.append("shortcuts", {"type": "URL", "label": f"Address {number}", "url": url})
		space.flags.ignore_validate = True  # as the hub's rows are saved: the address is moved all the same
		return space.insert()

	def test_only_the_banks_own_addresses_move(self):
		for old, new in (
			("/mint", "/banking"),
			("/mint/statement-importer?embed=1", "/banking/statement-importer?embed=1"),
			("/mint?embed=1", "/banking?embed=1"),
			("/mint-condition", "/mint-condition"),
			("/app/mint-bank-statement-import", "/app/mint-bank-statement-import"),
			("https://example.com/mint", "https://example.com/mint"),
			("/banking", "/banking"),
			("", ""),
			(None, None),
		):
			with self.subTest(old=old):
				self.assertEqual(old_address.new_address(old), new)

	def test_a_row_the_hub_sends_later_is_moved_as_it_is_saved(self):
		space = self.shortcuts_of("/mint/party-reconciliation", "/mint-condition")
		self.assertEqual([row.url for row in space.shortcuts], ["/banking/party-reconciliation", "/mint-condition"])
		self.assertEqual(frappe.db.get_value("Workspace Shortcut", space.shortcuts[0].name, "url"), "/banking/party-reconciliation")

	def test_every_document_that_holds_an_address_is_watched(self):
		watched = frappe.get_hooks("doc_events", app_name="mint")
		for doctype, (table, field) in old_address.HELD.items():
			with self.subTest(doctype=doctype):
				self.assertIn("mint.old_address.before_validate", watched[doctype]["before_validate"])
				if frappe.db.exists("DocType", doctype):
					meta = frappe.get_meta(doctype)
					self.assertTrue(frappe.get_meta(meta.get_field(table).options if table else doctype).has_field(field))

	def test_the_rows_of_frappe_15_are_moved_once_and_keep_their_date(self):
		space = self.shortcuts_of("/drive")
		row = space.shortcuts[0].name
		frappe.db.set_value("Workspace Shortcut", row, {"url": "/mint/statement-importer", "modified": "2026-01-05 08:00:00"}, update_modified=False)
		patch.execute()
		patch.execute()  # a second migrate changes nothing
		url, modified = frappe.db.get_value("Workspace Shortcut", row, ["url", "modified"])
		self.assertEqual((url, str(modified)[:10]), ("/banking/statement-importer", "2026-01-05"))

	def test_a_page_starred_at_both_addresses_keeps_one_star(self):
		if not frappe.db.exists("DocType", "Cockpit Favorite"):
			self.skipTest("the favourites are the theme's")
		frappe.db.delete("Cockpit Favorite", {"user": "Administrator", "route": ["like", "/banking%"]})
		stars = [
			frappe.get_doc({"doctype": "Cockpit Favorite", "user": "Administrator", "label": "Bank", "route": "/banking", "fav_type": "Page"}).insert()
			for _ in range(2)
		]
		frappe.db.set_value("Cockpit Favorite", stars[0].name, "route", "/mint", update_modified=False)
		patch.execute()
		kept = frappe.get_all("Cockpit Favorite", {"name": ["in", [star.name for star in stars]]}, pluck="route")
		self.assertEqual(kept, ["/banking"])
