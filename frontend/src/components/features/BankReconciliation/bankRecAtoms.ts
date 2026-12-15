import { BankAccount } from "@/types/Accounts/BankAccount";
import { getDatesForTimePeriod } from "@/lib/date";
import { atom } from "jotai";
import { atomFamily, atomWithStorage, createJSONStorage } from "jotai/utils";
import { UnreconciledTransaction } from "./utils";
import { BankTransaction } from "@/types/Accounts/BankTransaction";
import { PaymentEntry } from "@/types/Accounts/PaymentEntry";
import { JournalEntry } from "@/types/Accounts/JournalEntry";

export interface SelectedBank extends Pick<BankAccount, 'name' | 'bank' | 'is_credit_card' | 'company' | 'account_name' | 'bank_account_no' | 'account' | 'account_type' | 'integration_id' | 'is_default' | 'last_integration_date'> {
    logo?: string,
    //// Neoffice — added (01.10): the bank's symbol when no full logo exists (BCGE), and the
    //// BIC and IBAN's IID findBankLogo reads.
    logo_mark?: string,
    bic?: string | null,
    bank_iid?: string | null,
    account_currency?: string
}
export const selectedBankAccountAtom = atom<SelectedBank | null>(null)

export const bankRecDateAtom = atomWithStorage<{ fromDate: string, toDate: string }>("mint-bank-rec-date", {
    fromDate: getDatesForTimePeriod('This Month').fromDate,
    toDate: getDatesForTimePeriod('This Month').toDate
})

// eslint-disable-next-line @typescript-eslint/no-unused-vars
export const bankRecClosingBalanceAtom = atomFamily((_id: string) => {
    return atom<{ value: number, stringValue: string | number | undefined }>({
        value: 0,
        stringValue: '0.00'
    })
})

// eslint-disable-next-line @typescript-eslint/no-unused-vars
export const bankRecSelectedTransactionAtom = atomFamily((_id: string) => {
    return atom<UnreconciledTransaction[]>([])
})

/** Action Modals */
//// Neoffice — added: the tab of the reconciliation page that is shown. It is an atom, not the state of the page, so that a
//// card of the bank files (« Process the lines that wait ») can take the person to the reconciliation tab.
export const bankRecTabAtom = atom<string>("Match and Reconcile")
//// Neoffice — added: the lines of ONE bank file that still wait, when the person comes from « Process the N that wait » of the bank
//// files tab. The list of unreconciled lines then shows those lines only, under a chip that names the file; the chip's cross (or
//// « Clear filters ») brings the whole list back. `label` is the file's date as the person reads it, `lines` the bank transactions.
export const bankRecImportFilterAtom = atom<{ label: string, lines: string[] } | null>(null)
//// Neoffice — added: the party the payment form opens on when a card that knows it asks for the form (« Record another way » of the gap
//// decision: the customer or supplier of the invoice). The form reads it once, when it opens, and clears it when it closes.
//// Neoffice — it also carries the invoice the line settles and the deductions the gap card was about to book (« See the detail »):
//// the form opens with the invoice allocated and the same rows, to be changed before one validation.
export interface RecordPaymentPrefill {
    party_type: string
    party: string
    invoice?: { doctype: string, name: string }
    deductions?: { account: string, amount: number, description?: string | null, cost_center?: string | null, _is_vat_line?: boolean, _is_base_for_vat?: boolean, _source_account?: string | null }[]
}
export const bankRecRecordPaymentPrefillAtom = atom<RecordPaymentPrefill | null>(null)
export const bankRecTransferModalAtom = atom(false)
export const bankRecRecordPaymentModalAtom = atom(false)
export const bankRecRecordJournalEntryModalAtom = atom(false)

export const bankRecUnreconcileModalAtom = atom<string>('')

export const bankRecMatchFilters = atomWithStorage<string[]>('mint-bank-rec-match-filters', ['payment_entry', 'journal_entry'])

//// Neoffice — added (88a7d8b, 9bfe719). Upstream matches against submitted vouchers only;
//// these atoms carry the draft Journal Entry feature: the include-drafts toggle (persisted
//// per user) and the state of the draft JE edit modal. No upstream equivalent.
/** Include draft Journal Entries in matching - default true */
export const bankRecIncludeDraftJE = atomWithStorage<boolean>('mint-bank-rec-include-draft-je', true)

/** Draft JE modal state - stores the voucher to edit/submit, or null if closed */
export interface DraftJEModalState {
    voucher: {
        name: string
        posting_date: string
        reference_date: string
        user_remark?: string
        paid_amount: number
    } | null
}
export const bankRecDraftJEModalAtom = atom<DraftJEModalState>({ voucher: null })

//// Neoffice — added: the draft Journal Entry (name) the table of the bank entry completes, when a bank line says
//// another sum than the entry made from a scanned ticket (get_draft_je_difference). null: a plain new bank entry.
export const bankRecDraftCompletionAtom = atom<string | null>(null)

export const bankRecSearchText = atom<string>('')
export const bankRecAmountFilter = atom<{ value: number, stringValue?: string | number }>({
    value: 0,
    stringValue: '0.00'
})
export const bankRecTransactionTypeFilter = atom<string>('All')

export interface ActionLog {
    type: 'match' | 'payment' | 'transfer' | 'bank_entry'
    isBulk: boolean
    timestamp: number,
    items: ActionLogItem[],
    bulkCommonData?: {
        party_type?: string,
        party?: string,
        account?: string,
        bank_account?: string,
    }
}

export interface ActionLogItem {
    bankTransaction: BankTransaction,
    voucher: {
        reference_doctype: string,
        reference_name: string,
        reference_no?: string,
        reference_date?: string,
        posting_date: string,
        doc?: PaymentEntry | JournalEntry
    },
}

const actionLogStorage = createJSONStorage<ActionLog[]>(() => sessionStorage)

export const bankRecActionLog = atomWithStorage<ActionLog[]>('mint-bank-rec-action-log', [], actionLogStorage, {
    getOnInit: true,
//// Neoffice — same line as upstream; only the missing newline at end of file was added.
})
