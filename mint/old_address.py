# //// Neoffice — added file (no upstream equivalent).
# ////
# //// WHAT A SITE KEEPS OF THE BANK'S OLD ADDRESS.
# ////
# //// On Frappe 16 the bank is at /banking (hooks.py, website_redirects). The redirection opens the right screen, but what
# //// COMPARES an address does not follow it: a page put among one's favourites had its star out on the new page, a tutorial
# //// was no longer offered on the tab it teaches. The rows a site brings from Frappe 15 are moved once
# //// (patches/v16_0/move_the_old_address.py), and one that arrives later is moved as it is saved: the hub serves Frappe 15
# //// too, and goes on sending /mint.
# //// Neither the theme nor NORA is asked for: a site without them has none of their documents.

import re

import frappe

OLD = re.compile(r"^/mint(?=[/?#]|$)")

# document: (the table that holds the address, its field). None: the document itself.
HELD = {
	"App Customization": (None, "app_route"),
	"Cockpit Favorite": (None, "route"),
	"Nora Learn": (None, "entry_route"),
	"Workspace": ("shortcuts", "url"),
}


def new_address(address):
	"""The same screen at its new address; anything else as it is (/mint-condition, another site's page)."""
	return OLD.sub("/banking", address) if isinstance(address, str) else address


def before_validate(doc, method=None):
	"""Before the controller's own checks, and also when they are skipped: the hub's rows are saved that way."""
	table, field = HELD[doc.doctype]
	for row in (doc.get(table) or []) if table else [doc]:
		if row.get(field):
			row.set(field, new_address(row.get(field)))
