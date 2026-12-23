# Copyright (c) 2025, The Commit Company (Algocode Technologies Pvt. Ltd.) and contributors
# For license information, please see license.txt

# import frappe
from frappe.model.document import Document


class MintSettings(Document):
	# //// Neoffice — on Frappe 16 the days between the two sides of a transfer and the rules run by themselves are settings of
	# //// ERPNext (Accounts Settings): the two fields left this document, their values were moved (patches/v16_0). What stays
	# //// is the reading of a statement by Google, which only the page of version-15 uses.
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		# //// Neoffice — one field left here, see above
		bank_statement_gdoc_processor: DF.Data | None
		google_processor_location: DF.Literal["us", "eu"]
		google_project_id: DF.Data | None
		google_service_account_json_key: DF.Password | None  # //// Neoffice — one field left after it, see above
	# end: auto-generated types

	pass
