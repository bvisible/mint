# //// Neoffice — added file (no upstream equivalent).
"""The amount of a rule's line: a number, or a calculation on `transaction_amount`, and nothing else.

The screen computes it (frontend/src/lib/amountFormula.ts); the server says at the save whether it can be computed, so that
a rule holds no other text. The two read the same things, and are tested on the same list (amount_formula_cases.json).

ERPNext 16 does the same check in its own bank rules (frappe/erpnext 2cb577b912). Ours takes in the only operators its
screen computes: theirs lets `^` in, and their reader skips it.
"""

import re

# A number or the name stops where it is written: "12abc", "0.5.5" and "transaction_amounts" are read as neither.
TOKEN = re.compile(
	r"[\s\u00a0]*((?:transaction_amount|[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?![\w.])|[-+*/%()])", re.ASCII
)


def is_amount_formula(text: str) -> bool:
	"""Whether `text` is a calculation: two operands never side by side, every parenthesis closed."""
	text = text.strip()
	position = open_parentheses = 0
	operand_expected = True
	while position < len(text):
		token = TOKEN.match(text, position)
		if not token:
			return False
		position = token.end()
		sign = token[1]
		if operand_expected:
			if sign == "(":
				open_parentheses += 1
			elif sign in ("*", "/", "%", ")"):
				return False
			elif sign not in ("+", "-"):  # a sign before an operand changes nothing to what is expected
				operand_expected = False
		elif sign == ")":
			if not open_parentheses:
				return False
			open_parentheses -= 1
		elif sign in ("+", "-", "*", "/", "%"):
			operand_expected = True
		else:
			return False
	return not operand_expected and not open_parentheses
