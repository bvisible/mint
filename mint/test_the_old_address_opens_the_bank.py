# //// Neoffice — added file (no upstream equivalent).
# ////
# //// THE OLD ADDRESS OF THE BANK OPENS THE SAME SCREEN.
# ////
# //// On Frappe 16 the bank is at /banking. Bookmarks, links in e-mails, the icon on a phone and the tabs of the desk said
# //// /mint, with the screen and its parameters behind: each must land on the same screen, whoever asks.

import frappe
from frappe.tests.roles import as_role
from frappe.tests.utils import FrappeTestCase
from frappe.utils import set_request
from frappe.website.path_resolver import PathResolver


class TestTheOldAddressOpensTheBank(FrappeTestCase):
	def setUp(self):
		self.addCleanup(setattr, frappe.local, "request", None)
		self.addCleanup(frappe.flags.pop, "redirect_location", None)

	def lands_on(self, path, query=""):
		set_request(method="GET", path=path, query_string=query)
		address, page = PathResolver(path.strip("/")).resolve()
		return address, getattr(page, "http_status_code", None)

	def test_every_screen_keeps_its_place_and_its_parameters(self):
		for old, query, new in (
			("/mint", "", "/banking"),
			("/mint", "embed=1", "/banking?embed=1"),
			("/mint/statement-importer", "", "/banking/statement-importer"),
			("/mint/party-reconciliation", "party_type=Customer&embed=1", "/banking/party-reconciliation?party_type=Customer&embed=1"),
			("/mint/statement-imports/ABC-1", "", "/banking/statement-imports/ABC-1"),
		):
			with self.subTest(old=old, query=query), as_role("accountant"):
				# never a permanent one: a browser keeps those for good
				self.assertEqual(self.lands_on(old, query), (new, 302))

	def test_a_page_that_only_begins_like_it_is_left_alone(self):
		self.assertNotEqual(self.lands_on("/mint-condition")[0], "/banking-condition")

	def test_the_application_is_listed_at_its_new_address(self):
		routes = [app["route"] for app in frappe.get_hooks("add_to_apps_screen", app_name="mint")]
		self.assertEqual(routes, ["/banking"])
