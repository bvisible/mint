# //// Neoffice — added file (no upstream equivalent).
"""The company, the invoices and the bank lines the bank tests are played on, on a site that has none.

Eleven of the bank's test classes are played on real invoices of the site: on a site with no invoice (the CI's, a new
Frappe 16) they were skipped, and the run was green without them (22.12.2026: 45 tests played out of 172). This lays
what they look for, once, before the tests: nothing is written on a site that has the company already (a copy of our
work site keeps its own data).

On Frappe 15 the whole suite is played with `--skip-test-records` (tests.yml): the runner first makes ERPNext's own test
records, link after link, and the VAT template our field puts on an account closes a loop there (a template made before the
account it names: the run stops before its first test). The tests of this app use none of those records.

Neutral names only: this repository is public.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import add_days, flt, nowdate

COMPANY = "AlpInnovate SA"
ABBR = "pri"
CUSTOMERS = ("Scene Customer One", "Scene Customer Two")
SUPPLIER = "Scene Supplier"
SERVICE = "SCENE-SERVICE"
VAT_RATE = 8.1


def make():
	"""The `before_tests` hook."""
	if frappe.db.exists("Company", COMPANY):
		return
	frappe.set_user("Administrator")
	_fields_of_the_hub()
	_company()
	accounts = _accounts()
	bank_account = _bank_account(accounts["bank"])
	taxes = _taxes(accounts)
	_company_settings()
	_people_and_article(taxes, accounts)
	invoices = [_sale(CUSTOMERS[0], rate, taxes["added"], taxes["item"]) for rate in (240, 410, 655, 980)]
	invoices += [_sale(CUSTOMERS[1], rate, taxes["included"], taxes["item"]) for rate in (320, 510)]
	for amount in (150, 275, 620):
		_purchase(amount, accounts)
	_payment(CUSTOMERS[0], 90, accounts)
	_payment(CUSTOMERS[1], 45, accounts)
	for days, amount in enumerate((118.5, 242.0, 361.25, 77.7, 905.0, 64.2)):
		_bank_line(bank_account, -days, deposit=amount)
		_bank_line(bank_account, -days, withdrawal=flt(amount / 2, 2))
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- the scene is laid before the tests, which roll back


def _fields_of_the_hub():
	"""The fields our hub gives every site and that no app ships: the tests of the dunning, of the QR reference and of the
	VAT of a gap read or write them. A field that is there already is left as it is."""
	fields = {
		"Account": [{"fieldname": "taxable_account", "fieldtype": "Link", "options": "Item Tax Template"}],
		"Sales Invoice": [
			{"fieldname": "qr_ref", "fieldtype": "Data", "read_only": 1, "no_copy": 1},
			{"fieldname": "nf_dunning_level", "fieldtype": "Int", "allow_on_submit": 1, "no_copy": 1},
			{"fieldname": "nf_dunning_blocked_until", "fieldtype": "Date", "allow_on_submit": 1, "no_copy": 1},
		],
		"Dunning": [{"fieldname": "nf_submission_state", "fieldtype": "Data", "allow_on_submit": 1, "no_copy": 1}],
		"Dunning Type": [
			{"fieldname": "nf_dunning_level", "fieldtype": "Int"},
			{"fieldname": "nf_dunning_grace_days", "fieldtype": "Int"},
			{"fieldname": "nf_dunning_fee_type", "fieldtype": "Select", "options": "Amount\nPercent"},
			{"fieldname": "nf_dunning_fee_percent", "fieldtype": "Percent"},
		],
	}
	missing = {
		doctype: [{"label": row["fieldname"], **row} for row in rows if not frappe.get_meta(doctype).has_field(row["fieldname"])]
		for doctype, rows in fields.items()
	}
	create_custom_fields({doctype: rows for doctype, rows in missing.items() if rows})


def _company():
	frappe.get_doc(
		{
			"doctype": "Company",
			"company_name": COMPANY,
			"abbr": ABBR,
			"country": "Switzerland",
			"default_currency": "CHF",
			"create_chart_of_accounts_based_on": "Standard Template",
			"chart_of_accounts": "Standard",
		}
	).insert()


def _group(root_type, account_type=None):
	"""A group of the chart to hang an account under, whatever the chart calls it."""
	filters = {"company": COMPANY, "is_group": 1, "root_type": root_type}
	if account_type:
		found = frappe.db.get_value("Account", {**filters, "account_type": account_type})
		if found:
			return found
	return frappe.db.get_value("Account", {**filters, "parent_account": ["is", "set"]}, order_by="lft desc")


def _account(number, name, root_type, account_type="", currency="CHF", under=None):
	doc = frappe.get_doc(
		{
			"doctype": "Account",
			"company": COMPANY,
			"account_number": number,
			"account_name": name,
			"account_type": account_type,
			"account_currency": currency,
			"root_type": root_type,
			"is_group": 0,
			"parent_account": _group(root_type, under or account_type),
		}
	).insert()
	return doc.name


def _accounts():
	accounts = {
		"bank": _account("1020", "Compte courant Banques CHF", "Asset", "Bank"),
		"eur": _account("1101", "Debtors EUR", "Asset", "Receivable", "EUR"),
		"gap": _account("3295", "Pertes sur clients, variation de prix", "Income"),
		"sales": _account("3200", "Sales of the scene", "Income"),
		"vat_due": _account("2200", "VAT due", "Liability", "Tax"),
	}
	accounts["expense"] = frappe.db.get_value(
		"Account", {"company": COMPANY, "root_type": "Expense", "is_group": 0, "account_type": ""}, order_by="name"
	)
	accounts["receivable"] = frappe.db.get_value("Company", COMPANY, "default_receivable_account")
	company = frappe.get_doc("Company", COMPANY)
	company.default_income_account = accounts["sales"]
	company.default_expense_account = accounts["expense"]
	company.default_bank_account = accounts["bank"]
	company.save()
	return accounts


def _bank_account(ledger):
	if not frappe.db.exists("Bank", "Scene Bank"):
		frappe.get_doc({"doctype": "Bank", "bank_name": "Scene Bank"}).insert()
	return (
		frappe.get_doc(
			{
				"doctype": "Bank Account",
				"account_name": "Scene current account",
				"bank": "Scene Bank",
				"account": ledger,
				"company": COMPANY,
				"is_company_account": 1,
				"is_default": 1,
				"iban": "CH9300762011623852957",
			}
		)
		.insert()
		.name
	)


def _company_settings():
	"""The card of the company in Neoffice: the tests set its switches with `db.set_value`, which writes nothing on a
	card that is not there."""
	if not frappe.db.exists("DocType", "Neoffice Company Settings") or frappe.db.exists("Neoffice Company Settings", COMPANY):
		return
	frappe.get_doc(
		{
			"doctype": "Neoffice Company Settings",
			"company": COMPANY,
			"company_name": COMPANY,
			"address_line1": "Scene street 1",
			"pincode": "1000",
			"city": "Lausanne",
			"email_id": "scene@example.com",
			"is_vat_company": 1,
			"vat_method": "Effective",
		}
	).insert()


def _taxes(accounts):
	item = frappe.get_doc(
		{
			"doctype": "Item Tax Template",
			"title": "Scene VAT",
			"company": COMPANY,
			"taxes": [{"tax_type": accounts["vat_due"], "tax_rate": VAT_RATE}],
		}
	).insert()
	names = {"item": item.name}
	for key, included in (("added", 0), ("included", 1)):
		template = frappe.get_doc(
			{
				"doctype": "Sales Taxes and Charges Template",
				"title": f"Scene VAT {key}",
				"company": COMPANY,
				"taxes": [
					{
						"charge_type": "On Net Total",
						"account_head": accounts["vat_due"],
						"description": "VAT",
						"rate": 0,
						"included_in_print_rate": included,
					}
				],
			}
		).insert()
		names[key] = template.name
	return names


def _leaf(doctype):
	return frappe.get_all(doctype, filters={"is_group": 0}, pluck="name", limit=1)[0]


def _people_and_article(taxes, accounts):
	for customer in CUSTOMERS:
		frappe.get_doc(
			{
				"doctype": "Customer",
				"customer_name": customer,
				"customer_group": _leaf("Customer Group"),
				"territory": _leaf("Territory"),
				"default_currency": "CHF",
			}
		).insert()
	frappe.get_doc(
		{
			"doctype": "Supplier",
			"supplier_name": SUPPLIER,
			"supplier_group": _leaf("Supplier Group"),
			"default_currency": "CHF",
		}
	).insert()
	frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": SERVICE,
			"item_name": "Scene service",
			"item_group": _leaf("Item Group"),
			"stock_uom": "Nos",
			"is_stock_item": 0,
			"is_sales_item": 1,
			"is_purchase_item": 1,
			"item_defaults": [
				{
					"company": COMPANY,
					# named: left empty, ERPNext 15 fills it with the warehouse of the site's default company, and refuses it
					"default_warehouse": frappe.db.get_value(
						"Warehouse", {"company": COMPANY, "is_group": 0}, order_by="name"
					),
					"income_account": accounts["sales"],
					"expense_account": accounts["expense"],
				}
			],
		}
	).insert()


def _sale(customer, rate, template, item_tax):
	doc = frappe.get_doc(
		{
			"doctype": "Sales Invoice",
			"company": COMPANY,
			"customer": customer,
			"currency": "CHF",
			"conversion_rate": 1,
			"set_posting_time": 1,
			"posting_date": add_days(nowdate(), -3),
			"due_date": add_days(nowdate(), 27),
			"taxes_and_charges": template,
			"items": [{"item_code": SERVICE, "qty": 1, "rate": rate, "item_tax_template": item_tax}],
		}
	)
	doc.set_missing_values()
	doc.set_taxes()
	doc.insert()
	doc.submit()
	if doc.meta.has_field("scor_reference") and not frappe.db.get_value("Sales Invoice", doc.name, "scor_reference"):
		frappe.db.set_value("Sales Invoice", doc.name, "scor_reference", scor(doc.name))
	return doc.name


def scor(text):
	"""The creditor reference (ISO 11649) of a document's name: « RF », two check digits, the letters and digits."""
	body = "".join(c for c in text.upper() if c.isalnum())[-21:]
	digits = "".join(str(int(c, 36)) for c in body + "RF00")
	return f"RF{98 - int(digits) % 97:02d}{body}"


def _purchase(amount, accounts):
	doc = frappe.get_doc(
		{
			"doctype": "Purchase Invoice",
			"company": COMPANY,
			"supplier": SUPPLIER,
			"currency": "CHF",
			"conversion_rate": 1,
			"bill_no": f"SCENE-{amount}",
			"bill_date": add_days(nowdate(), -3),
			"items": [{"item_code": SERVICE, "qty": 1, "rate": amount, "expense_account": accounts["expense"]}],
		}
	)
	doc.insert()
	doc.submit()
	return doc.name


def _payment(customer, amount, accounts):
	"""Money received from a customer and not yet given to an invoice."""
	doc = frappe.get_doc(
		{
			"doctype": "Payment Entry",
			"payment_type": "Receive",
			"company": COMPANY,
			"party_type": "Customer",
			"party": customer,
			"paid_from": accounts["receivable"],
			"paid_to": accounts["bank"],
			"paid_amount": amount,
			"received_amount": amount,
			"source_exchange_rate": 1,
			"target_exchange_rate": 1,
			"reference_no": f"SCENE-{amount}",
			"reference_date": nowdate(),
		}
	)
	doc.insert()
	doc.submit()
	return doc.name


def _bank_line(bank_account, days, deposit=0.0, withdrawal=0.0):
	doc = frappe.get_doc(
		{
			"doctype": "Bank Transaction",
			"date": add_days(nowdate(), days),
			"bank_account": bank_account,
			"company": COMPANY,
			"currency": "CHF",
			"deposit": deposit,
			"withdrawal": withdrawal,
			"description": "A line of the scene",
			"reference_number": f"SCENE-{days}-{deposit or withdrawal}",
		}
	)
	doc.insert()
	doc.submit()
	return doc.name
