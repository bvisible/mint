# //// Neoffice — added file (no upstream equivalent): no request for transactions without a bank account.
"""The bank reconciliation asks for transactions only once a bank account is chosen (neoffice-maintenance#2973).

`get_bank_transactions` requires its account. The page asked for the unreconciled transactions whatever was chosen: the
server answered a 500 each time the page opened before the account was known, and all along on a company without a bank
account (every new Neoffice Go). On Frappe 16 the page is ERPNext's (banking/). This reads the hooks of the page: each call of that method must have a key that is null
without an account (SWR then makes no request). It fails where a merge of upstream brings the old key back.
"""

import os
import re
import unittest

import erpnext

UTILS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(erpnext.__file__))),
    "banking/src/components/features/BankReconciliation/utils.ts",
)
METHOD = "erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool.get_bank_transactions"


def _calls(source):
    """The text of each hook that calls METHOD, from its name to the end of its arrow function."""
    hooks = re.findall(r"export const \w+ = \([^)]*\) => \{\n.*?\n\}\n", source, re.S)
    return [hook for hook in hooks if METHOD in hook]


class TestNoBankAccountNoCall(unittest.TestCase):
    def test_every_call_waits_for_the_account(self):
        with open(UTILS, encoding="utf-8") as handle:
            calls = _calls(handle.read())
        self.assertEqual(len(calls), 2, "the hooks that ask for the transactions of an account")
        for call in calls:
            name = re.match(r"export const (\w+)", call).group(1)
            self.assertRegex(call, r"\}, bankAccount \? `[^`]+` : null", name)


PICKERS = ("BankSelect.tsx", "BankPicker.tsx")


class TestTheAccountFollowsTheCompany(unittest.TestCase):
    """The company changed on the page: the account of the one left stayed on screen, its transactions under the other's
    name, when the new one had none. The list of the company decides, whether it was asked again or came from the cache."""

    def test_the_account_is_chosen_from_the_list_on_screen_and_dropped_when_it_has_none(self):
        with open(UTILS, encoding="utf-8") as handle:
            source = handle.read()
        hook = source[source.index("export const useBankOfTheCompany = ") :]
        effect = re.search(r"useEffect\(\(\) => \{(.*?)\}, \[banks, isLoading, error, setSelectedBank\]\)", hook, re.S)
        self.assertTrue(effect, "the effect on the list of the company")
        self.assertIn("banks.find((bank) => bank.name === current.name)", effect.group(1))
        self.assertIn("?? null", effect.group(1), "no account of this company: none is chosen")

    def test_both_places_that_show_the_account_follow_it(self):
        for name in PICKERS:
            with self.subTest(picker=name), open(UTILS.replace("utils.ts", name), encoding="utf-8") as handle:
                source = handle.read()
                self.assertIn("useGetBankAccounts()", source, "an onSuccess is not called for a list in the cache")
                self.assertIn("useBankOfTheCompany(banks, isLoading, error)", source)
