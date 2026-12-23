# //// Neoffice — added file (no upstream equivalent).
# ////
# //// The addresses a site kept of the bank on Frappe 15 (/mint) become its address on Frappe 16 (/banking): see old_address.py.
# //// Written straight to the row: nothing else of the document changes, nor its date.

import frappe

from mint.old_address import HELD, new_address


def execute():
	for doctype, (table, field) in HELD.items():
		if not frappe.db.exists("DocType", doctype):
			continue
		holder = frappe.get_meta(doctype).get_field(table).options if table else doctype
		for name, address in frappe.get_all(
			holder, filters={field: ["like", "/mint%"]}, fields=["name", field], as_list=True
		):
			if new_address(address) != address:
				frappe.db.set_value(holder, name, field, new_address(address), update_modified=False)
	drop_the_favourites_said_twice()


def drop_the_favourites_said_twice():
	"""A person who had starred the page at both addresses keeps one star."""
	if not frappe.db.exists("DocType", "Cockpit Favorite"):
		return
	seen = set()
	for name, user, route in frappe.get_all(
		"Cockpit Favorite",
		filters={"route": ["like", "/banking%"]},
		fields=["name", "user", "route"],
		order_by="creation asc",
		as_list=True,
	):
		if (user, route) in seen:
			frappe.db.delete("Cockpit Favorite", {"name": name})
		seen.add((user, route))
