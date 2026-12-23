app_name = "mint"
app_title = "Mint"
app_publisher = "The Commit Company (Algocode Technologies Pvt. Ltd.)"
app_description = "Bank reconciliation made simple for ERPNext"
app_email = "support@thecommit.company"
app_license = "agpl-3.0"

# Apps
# ------------------

# Hard dependency on neoffice_theme: provides the Lucide icon sprite at
# /assets/neoffice_theme/icons/lucide/sprite.svg + the desk shell CSS bundle
# consumed by the embedded FrappeSidebar/FrappeNavbar React components.
# Without it, the sidebar renders without icons and the navbar loses its
# theme. Same dependency as bvisible/neoconstruction.
# //// Neoffice — bvisible/neoffice_theme added after upstream's erpnext (upstream has no such dependency).
# //// org/repo form on purpose: frappe/installer.py runs parse_app_name() on every required_apps entry
# //// BEFORE the "already installed" check; a bare name is looked up under the
# //// frappe/ and erpnext/ GitHub orgs -> 404 for a private app ->
# //// InvalidRemoteException aborts every install-app. "org/repo" is split
# //// locally into the package name, no network involved.
required_apps = ["frappe/erpnext", "bvisible/neoffice_theme"]

# Each item in the list will be shown as an app in the apps page
add_to_apps_screen = [
	{
		"name": "mint",
		"logo": "/assets/mint/mint/assets/mint-logo.png",
		"title": "Mint",
		# //// Neoffice — on Frappe 16 the bank's screen is ERPNext's, with our own in it (see website_redirects)
		"route": "/banking",
		"has_permission": "erpnext.check_app_permission",
	}
]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/mint/css/mint.css"
# app_include_js = "/assets/mint/js/mint.js"

# include js, css files in header of web template
# web_include_css = "/assets/mint/css/mint.css"
# web_include_js = "/assets/mint/js/mint.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "mint/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# //// Neoffice — un-commented and filled (9885988). Upstream ships no list JS; our Mint
# //// Bank Statement Import list view carries the bank-file import action, which lives in
# //// mint_bank_statement_import_list.js (a file we added, no upstream equivalent).
doctype_list_js = {
	"Mint Bank Statement Import": "mint/doctype/mint_bank_statement_import/mint_bank_statement_import_list.js"
}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "mint/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "mint.utils.jinja_methods",
# 	"filters": "mint.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "mint.install.before_install"
# //// Neoffice — on Frappe 16 ERPNext ships the fields upstream's after_install added: none is added here, and those a site
# //// brings from Frappe 15 are taken away by patches/v16_0/move_the_rules_and_balances_to_erpnext.py (#2280).

# Uninstallation
# ------------

# before_uninstall = "mint.uninstall.before_uninstall"
# after_uninstall = "mint.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "mint.utils.before_app_install"
# after_app_install = "mint.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "mint.utils.before_app_uninstall"
# after_app_uninstall = "mint.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "mint.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events

# //// Neoffice — upstream deletes the balances typed for a bank account with the account: they are ERPNext's document on
# //// Frappe 16, and ERPNext does it (Bank Account, on_trash).

# //// Neoffice — an address of the bank that still says /mint (sent by the hub, which serves Frappe 15 too) is kept as
# //// /banking: what compares an address does not follow the redirection below (old_address.py).
doc_events = {
	**{
		doctype: {"before_validate": "mint.old_address.before_validate"}
		for doctype in ("App Customization", "Cockpit Favorite", "Nora Learn", "Workspace")
	},
	# //// Neoffice — added: a payment made again with its difference booked comes back as it was when its match is undone, from
	# //// any screen (ours, ERPNext's on Frappe 16, the bank line itself). Upstream only takes it off the line, and the booked
	# //// difference stayed in the accounts without a word.
	"Bank Transaction": {
		"on_update_after_submit": "mint.apis.voucher_difference.give_back_what_left",
		"on_cancel": "mint.apis.voucher_difference.give_back_what_left",
	},
}

# Scheduled Tasks
# ---------------

# //// Neoffice — upstream runs the rules every hour from here: ERPNext 16 does it (scheduler_run_rule_evaluation in its hooks).

# Testing
# -------

# before_tests = "mint.install.before_tests"
# //// Neoffice — added: eleven test classes play on real invoices and bank lines, and a new site has none (the CI ran
# //// green without them). The scene writes nothing on a site that has its company already.
before_tests = "mint.bank_test_scene.make"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "mint.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "mint.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["mint.utils.before_request"]
# after_request = ["mint.utils.after_request"]

# Job Events
# ----------
# before_job = ["mint.utils.before_job"]
# after_job = ["mint.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"mint.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }


# //// Neoffice — on Frappe 16 the bank's screen is ERPNext's (/banking), where our screens were merged. The old address keeps
# //// opening the same screen, with what follows it: the desk's links, bookmarks, e-mails already sent, a phone's icon. Not a
# //// permanent redirection: a browser would never ask again. The page of this app (www/mint, frontend) is served no more; it
# //// leaves with version-15, whose fixes are still carried into this branch.
website_redirects = [
	{
		"source": r"/mint(/.*)?",
		"target": r"/banking\1",
		"redirect_http_status": 302,
		"forward_query_parameters": True,
	}
]

website_route_rules = [{'from_route': '/mint/<path:app_path>', 'to_route': 'mint'}]