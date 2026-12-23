import { atom, useAtom, useAtomValue, useSetAtom } from "jotai"
//// Neoffice — bankRecRecordPaymentPrefillAtom added (c635ba9 "fix(bank reconciliation): ... 'Record another way' opens on the invoice's party") so the gap card can open this form pre-filled with the invoice's party.
import { bankRecRecordPaymentModalAtom, bankRecRecordPaymentPrefillAtom, bankRecSelectedTransactionAtom, bankRecUnreconcileModalAtom, SelectedBank, selectedBankAccountAtom } from "./bankRecAtoms"
import { Dialog, DialogContent, DialogTitle, DialogDescription, DialogHeader, DialogFooter, DialogClose, DialogTrigger } from "@/components/ui/dialog"
import _ from "@/lib/translate"
import { UnreconciledTransaction, useGetRuleForTransaction, useRefreshUnreconciledTransactions, useUpdateActionLog } from "./utils"
import { useFieldArray, useForm, useFormContext, useWatch } from "react-hook-form"
import { getCompanyCostCenter, getCompanyCurrency } from "@/lib/company"
import { FrappeConfig, FrappeContext, useFrappeGetCall, useFrappePostCall } from "frappe-react-sdk"
import { toast } from "sonner"
import ErrorBanner from "@/components/ui/error-banner"
import { Button } from "@/components/ui/button"
import SelectedTransactionDetails from "./SelectedTransactionDetails"
import { AccountFormField, CurrencyFormField, DataField, DateField, LinkFormField, PartyTypeFormField, SmallTextField } from "@/components/ui/form-elements"
import { Form } from "@/components/ui/form"
//// Neoffice — useEffect / useMemo / useState added (c85829f, 4aa971b) for the auto-focus and
//// the VAT calculation state below. This file is heavily ours: the Swiss VAT split on
//// deductions, the modal re-layout and the French wording. Take BOTH sides at the merge.
import { ChangeEvent, useCallback, useContext, useEffect, useRef, useMemo, useState } from "react"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Checkbox } from "@/components/ui/checkbox"
//// Neoffice — AlertCircleIcon and X added (4aa971b) for the VAT badge and the remove-VAT
//// button in the deductions table.
import { AlertCircleIcon, Plus, Trash2, X } from "lucide-react"
import { flt, formatCurrency } from "@/lib/numbers"
import { cn } from "@/lib/utils"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { PaymentEntry } from "@/types/Accounts/PaymentEntry"
import { H4 } from "@/components/ui/typography"
import { usePaymentEntryCalculations } from "@/hooks/usePaymentEntryCalculations"
import { MissingFiltersBanner } from "./MissingFiltersBanner"
import { formatDate } from "@/lib/date"
import { slug } from "@/lib/frappe"
import MarkdownRenderer from "@/components/ui/markdown"
import { Separator } from "@/components/ui/separator"
import { PaymentEntryDeduction } from "@/types/Accounts/PaymentEntryDeduction"
import { TableLoader } from "@/components/ui/loaders"
import SelectedTransactionsTable from "./SelectedTransactionsTable"
import { useCurrentCompany } from "@/hooks/useCurrentCompany"
import { Label } from "@/components/ui/label"
import { FileDropzone } from "@/components/ui/file-dropzone"
import { BankTransaction } from "@/types/Accounts/BankTransaction"
import FileUploadBanner from "@/components/common/FileUploadBanner"

//// Neoffice — added hook (4aa971b): calls our calculate_deductions_with_vat endpoint, which
//// splits a TTC deduction into a base line plus a VAT line. Upstream posts the amount as
//// typed and knows nothing about VAT.
//// (Defect: the comment on the next line is in French, unlike the rest of the codebase.)
// Hook computing the VAT on the deductions
const useDeductionsVatCalculation = () => {
    const { call } = useFrappePostCall<{
        message: {
            deductions: PaymentEntryDeduction[]
            total_deductions: number
            has_vat: boolean
        }
    }>('mint.apis.bank_reconciliation.calculate_deductions_with_vat')

    return { calculateVat: call }
}

const RecordPaymentModal = () => {

    const [isOpen, setIsOpen] = useAtom(bankRecRecordPaymentModalAtom)

    return (
        <Dialog open={isOpen} onOpenChange={setIsOpen}>
            {/* //// Neoffice — width rewritten (e582a55). Upstream's min-w-[95vw] overflows once the modal */}
            {/* //// renders inside the desk chrome; the clamp keeps it in the frame like the other modals. */}
            <DialogContent className='!max-w-[min(92vw,1300px)] w-[min(92vw,1300px)] sm:!max-w-[min(92vw,1300px)]'>
                <DialogHeader>
                    <DialogTitle>{_("Record Payment")}</DialogTitle>
                    <DialogDescription>
                        {_("Record a payment entry against a customer or supplier")}
                    </DialogDescription>
                </DialogHeader>
                <RecordPaymentModalContent />
            </DialogContent>
        </Dialog>
    )
}


const RecordPaymentModalContent = () => {

    const selectedBankAccount = useAtomValue(selectedBankAccountAtom)

    const selectedTransaction = useAtomValue(bankRecSelectedTransactionAtom(selectedBankAccount?.name ?? ''))

    if (!selectedTransaction || !selectedBankAccount) {
        return <div className='p-4'>
            {/* //// Neoffice — wrapped in _() (1f2847e); upstream ships the bare English string. */}
            <span className='text-center'>{_("No transaction selected")}</span>
        </div>
    }

    if (selectedTransaction.length === 1) {
        return <PaymentEntryForm
            selectedBankAccount={selectedBankAccount}
            selectedTransaction={selectedTransaction[0]} />
    }

    return <BulkPaymentEntryForm
        transactions={selectedTransaction} />

}

const BulkPaymentEntryForm = ({ transactions }: { transactions: UnreconciledTransaction[] }) => {


    const setIsOpen = useSetAtom(bankRecRecordPaymentModalAtom)

    const form = useForm<{
        party_type: PaymentEntry['party_type'],
        party: PaymentEntry['party'],
        party_name: PaymentEntry['party_name'],
        /** GL account that's paid from or paid to */
        account: string
        mode_of_payment: PaymentEntry['mode_of_payment']
    }>()

    const { call: createPaymentEntry, loading, error } = useFrappePostCall<{ message: { transaction: BankTransaction, payment_entry: PaymentEntry }[] }>('mint.apis.bank_reconciliation.create_bulk_payment_entry_and_reconcile')

    const onReconcile = useRefreshUnreconciledTransactions()

    const addToActionLog = useUpdateActionLog()

    const onSubmit = (data: { party_type: PaymentEntry['party_type'], party: PaymentEntry['party'], account: string, mode_of_payment: PaymentEntry['mode_of_payment'] }) => {

        createPaymentEntry({
            bank_transaction_names: transactions.map((transaction) => transaction.name),
            party_type: data.party_type,
            party: data.party,
            account: data.account
        }).then(({ message }) => {

            addToActionLog({
                type: 'payment',
                timestamp: (new Date()).getTime(),
                isBulk: true,
                items: message.map((item) => ({
                    bankTransaction: item.transaction,
                    voucher: {
                        reference_doctype: "Payment Entry",
                        reference_name: item.payment_entry.name,
                        reference_no: item.payment_entry.reference_no,
                        reference_date: item.payment_entry.reference_date,
                        posting_date: item.payment_entry.posting_date,
                        party_type: item.payment_entry.party_type,
                        party: item.payment_entry.party,
                        doc: item.payment_entry,
                    }
                })),
                bulkCommonData: {
                    party_type: data.party_type,
                    party: data.party,
                    account: data.account,
                }
            })

            toast.success(_("Payment Recorded"), {
                duration: 4000,
                closeButton: true,
            })
            onReconcile(transactions[transactions.length - 1])
            setIsOpen(false)
        })
    }

    const party_type = useWatch({ control: form.control, name: 'party_type' })

    const party_name = useWatch({ control: form.control, name: 'party_name' })

    const party = useWatch({ control: form.control, name: 'party' })

    const { call } = useContext(FrappeContext) as FrappeConfig

    const currentCompany = useCurrentCompany()

    const company = transactions && transactions.length > 0 ? transactions[0].company : (currentCompany ?? '')

    const onPartyChange = (event: ChangeEvent<HTMLInputElement>) => {
        // Fetch the party and account
        if (event.target.value) {
            call.get('mint.apis.bank_reconciliation.get_party_details', {
                company: company,
                party_type: party_type,
                party: event.target.value
            }).then((res) => {
                form.setValue('party_name', res.message.party_name)
                form.setValue('account', res.message.party_account)
            })
        } else {
            // Clear the party and account
            form.setValue('party_name', '')
            form.setValue('account', '')
        }

    }

    return <Form {...form}>
        <form onSubmit={form.handleSubmit(onSubmit)}>
            <div className='flex flex-col gap-4'>

                {error && <ErrorBanner error={error} />}

                <SelectedTransactionsTable />

                <div className='grid grid-cols-8 gap-4'>
                    <div className="col-span-1">
                        <PartyTypeFormField
                            name='party_type'
                            label={_("Party Type")}
                            isRequired
                            inputProps={{
                                triggerProps: {
                                    className: 'w-full'
                                },
                            }}
                            rules={{
                                required: "Party Type is required"
                            }}
                        />
                    </div>
                    <div className="col-span-3">
                        {party_type ? <LinkFormField
                            name={`party`}
                            label={_("Party")}
                            isRequired
                            rules={{
                                onChange: onPartyChange,
                                required: _('Party is required')
                            }}
                            // Show the party name if it's different from the party - usually the case when a naming series is used
                            formDescription={party_name !== party ? party_name : undefined}
                            doctype={party_type}

                        /> : <DataField
                            name={`party`}
                            label={_("Party")}
                            rules={{
                                required: _('Party is required')
                            }}
                            isRequired
                            inputProps={{
                                disabled: true,
                            }}
                        />
                        }


                    </div>

                    <div className="col-span-2">
                        <AccountFormField
                            name='account'
                            label={_("Account")}
                            isRequired
                            rules={{
                                required: _('Account is required')
                            }}
                            account_type={['Payable', 'Receivable']}
                            filterFunction={(acc) => {
                                if (party_type === 'Supplier' || party_type === 'Employee' || party_type === 'Shareholder') {
                                    return acc.account_type === 'Payable'
                                } else if (party_type === 'Customer') {
                                    return acc.account_type === 'Receivable'
                                }
                                return true
                            }}
                        />
                    </div>

                    <div className="col-span-2">
                        <LinkFormField
                            name='mode_of_payment'
                            label={_("Mode of Payment")}
                            doctype="Mode of Payment"
                        />
                    </div>

                </div>


                <DialogFooter>
                    <DialogClose asChild>
                        <Button variant={'outline'} disabled={loading}>{_("Cancel")}</Button>
                    </DialogClose>
                    <Button type='submit' disabled={loading}>{_("Submit")}</Button>
                </DialogFooter>
            </div>
        </form>
    </Form>

}

const PaymentEntryForm = ({ selectedTransaction, selectedBankAccount }: { selectedTransaction: UnreconciledTransaction, selectedBankAccount: SelectedBank }) => {

    const setIsOpen = useSetAtom(bankRecRecordPaymentModalAtom)

    const onClose = () => {
        setIsOpen(false)
    }

    const { data: rule } = useGetRuleForTransaction(selectedTransaction)

    //// Neoffice — the party a card asked the form to open on (« Record another way » of the gap decision), read once; it is cleared
    //// when the form goes, so that the next opening starts from the line alone.
    const [prefill, setPrefill] = useAtom(bankRecRecordPaymentPrefillAtom)
    useEffect(() => () => setPrefill(null), [setPrefill])
    const { call: getPartyDetails } = useContext(FrappeContext) as FrappeConfig

    const isWithdrawal = (selectedTransaction.withdrawal && selectedTransaction.withdrawal > 0) ? true : false

    const form = useForm<PaymentEntry>({
        defaultValues: {
            payment_type: isWithdrawal ? 'Pay' : 'Receive',
            bank_account: selectedTransaction.bank_account,
            company: selectedTransaction?.company,
            // If the money is paid, it's usually to a supplier. If it's received, it's usually from a customer
            //// Neoffice — see the block marker above: prefill opens form on the invoice's party (c635ba9).
            party_type: prefill?.party_type ?? rule?.party_type ?? (isWithdrawal ? 'Supplier' : 'Customer'),
            party: prefill?.party ?? rule?.party ?? '',
            // If the transaction is a withdrawal, set the paid from to the selected bank account
            paid_from: isWithdrawal ? selectedBankAccount.account : (rule?.account ?? ''),
            // If the transaction is a deposit, set the paid to to the selected bank account
            paid_to: !isWithdrawal ? selectedBankAccount.account : (rule?.account ?? ''),
            // Set the amount to the amount of the selected transaction
            paid_amount: selectedTransaction.unallocated_amount,
            base_paid_amount: selectedTransaction.unallocated_amount,
            received_amount: selectedTransaction.unallocated_amount,
            base_received_amount: selectedTransaction.unallocated_amount,
            reference_date: selectedTransaction.date,
            posting_date: selectedTransaction.date,
            reference_no: (selectedTransaction.reference_number || selectedTransaction.description || '').slice(0, 140),
            target_exchange_rate: 1,
            source_exchange_rate: 1,
        }
    })

    const onReconcile = useRefreshUnreconciledTransactions()

    //// Neoffice — pointed at the party of the card: its name and its account, as when the person picks it in the field.
    useEffect(() => {
        if (!prefill) return
        getPartyDetails.get('mint.apis.bank_reconciliation.get_party_details', {
            company: selectedTransaction.company,
            party_type: prefill.party_type,
            party: prefill.party,
        //// Neoffice — callback made async to await the invoice/deductions lookup below for "See the detail" (d313906 "feat(bank-rec): \"See the detail\" on the gap card opens the payment window with the invoice and the rows already filled")
        }).then(async (res) => {
            form.setValue('party_name', res.message.party_name)
            form.setValue(isWithdrawal ? 'paid_to' : 'paid_from', res.message.party_account)

            //// Neoffice — « See the detail » of the gap card: the invoice the line settles is allocated, and the rows the card was about to
            //// book are the deductions, the VAT markers kept so that the table goes on cutting the VAT of a row that is changed. A gap that is
            //// not settled (no deductions) allocates what the line pays, the invoice stays due for the rest.
            if (!prefill.invoice) return
            try {
                const outstanding = await getPartyDetails.get('erpnext.accounts.doctype.payment_entry.payment_entry.get_outstanding_reference_documents', {
                    args: {
                        company: selectedTransaction.company,
                        posting_date: form.getValues('posting_date'),
                        party_type: prefill.party_type,
                        party: prefill.party,
                        party_account: res.message.party_account,
                        get_outstanding_invoices: true,
                        allocate_payment_amount: 1,
                    },
                })
                const invoice = (outstanding.message as { voucher_type: string, voucher_no: string, due_date: string, invoice_amount: number, outstanding_amount: number, bill_no?: string, payment_term?: string, payment_term_outstanding?: string, account?: string, allocated_amount?: number }[] | undefined)
                    ?.find((row) => row.voucher_no === prefill.invoice?.name)
                if (!invoice) {
                    toast.warning(_("The invoice {0} is no longer open: choose the invoices in the form.", [prefill.invoice.name]))
                    return
                }
                const deductions = (prefill.deductions ?? []).map((row) => ({
                    ...row,
                    cost_center: row.cost_center || getCompanyCostCenter(selectedTransaction.company ?? ''),
                })) as PaymentEntryDeduction[]
                const settleInFull = deductions.length > 0
                const allocated = await getPartyDetails.post('run_doc_method', {
                    args: {
                        paid_amount: form.getValues(isWithdrawal ? 'paid_amount' : 'received_amount'),
                        allocate_payment_amount: settleInFull ? 0 : 1,
                        paid_amount_change: false,
                    },
                    method: 'allocate_amount_to_references',
                    docs: {
                        doctype: 'Payment Entry',
                        ...form.getValues(),
                        name: "new-payment-entry-1",
                        __unsaved: 1,
                        __islocal: 1,
                        deductions,
                        references: [{
                            reference_doctype: invoice.voucher_type,
                            reference_name: invoice.voucher_no,
                            due_date: invoice.due_date,
                            total_amount: invoice.invoice_amount,
                            outstanding_amount: invoice.outstanding_amount,
                            bill_no: invoice.bill_no,
                            payment_term: invoice.payment_term,
                            payment_term_outstanding: invoice.payment_term_outstanding,
                            allocated_amount: settleInFull ? invoice.outstanding_amount : invoice.allocated_amount,
                            account: invoice.account,
                            exchange_rate: 1,
                        }],
                    },
                })
                const doc = allocated.docs[0]
                // //// Neoffice — allocated_amount stayed at 0 so the window opened unbalanced; compute it from the payment
                // (+ deduction rows when settling in full) instead of trusting the server response (5dd3a58 "fix(bank-rec): the
                // payment window opened by "See the detail" allocates the invoice and opens balanced")
                // what the invoice receives: the payment and, when the gap is settled, the rows that make up the rest. The server
                // method only spreads a payment; the sum is put here so that the window opens balanced (difference 0).
                const paidAmount = flt(form.getValues(isWithdrawal ? 'paid_amount' : 'received_amount'))
                const deducted = deductions.reduce((sum, row) => sum + flt(row.amount), 0)
                //// Neoffice — Payment Entry signs a deduction the other way round for a payment made: positive when receiving,
                //// negative when paying. Added for both, a supplier's invoice paid 5.00 short kept 10.00 due: the gap was taken twice.
                const settled = flt(isWithdrawal ? paidAmount - deducted : paidAmount + deducted, 2)
                const toAllocate = Math.min(invoice.outstanding_amount, settled)
                const references = (doc.references ?? []).map((row: { allocated_amount?: number }) => ({ ...row, allocated_amount: toAllocate }))
                form.setValue('references', references)
                form.setValue('deductions', deductions)
                // //// Neoffice — see the marker above: same balanced-allocation fix, values recomputed instead of the
                // server's doc.total_allocated_amount / doc.unallocated_amount / doc.difference_amount (5dd3a58)
                form.setValue('total_allocated_amount', toAllocate)
                form.setValue('base_total_allocated_amount', toAllocate)
                form.setValue('unallocated_amount', flt(settled - toAllocate, 2))
                form.setValue('difference_amount', 0)
            } catch (err) {
                console.error('Prefill of the invoice failed', err)
            }
        })
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [])

    const setUnpaidInvoiceOpen = useSetAtom(isUnpaidInvoicesButtonOpen)

    useEffect(() => {
        if (rule && rule.party && rule.party_type && rule.account) {
            setUnpaidInvoiceOpen(true)
        }

    }, [rule, setUnpaidInvoiceOpen])

    //// Neoffice — added (c85829f). The accountant opens this modal to type a party name, so the
    //// Party combobox is focused and opened once the dialog has mounted. It is reached by DOM
    //// position because the field components take no ref. Upstream focuses nothing.
    // Auto-focus on Party field when modal opens
    useEffect(() => {
        //// Neoffice — not when the party is already chosen (the card pointed the form at it): the list would open over it.
        if (prefill) return
        const timer = setTimeout(() => {
            const dialog = document.querySelector('[role="dialog"]')
            if (dialog) {
                const comboboxButtons = dialog.querySelectorAll('button[role="combobox"]')
                // The first combobox in the form is PartyType, the second is Party
                const partyButton = comboboxButtons[1] as HTMLButtonElement
                if (partyButton) {
                    partyButton.focus()
                    partyButton.click()
                }
            }
        }, 300)
        return () => clearTimeout(timer)
    }, [])

    const { call: createPaymentEntry, loading, error, isCompleted } = useFrappePostCall<{ message: { transaction: BankTransaction, payment_entry: PaymentEntry } }>('mint.apis.bank_reconciliation.create_payment_entry_and_reconcile')

    const setBankRecUnreconcileModalAtom = useSetAtom(bankRecUnreconcileModalAtom)

    const addToActionLog = useUpdateActionLog()

    const { file: frappeFile } = useContext(FrappeContext) as FrappeConfig

    const [isUploading, setIsUploading] = useState(false)
    const [uploadProgress, setUploadProgress] = useState(0)

    const [files, setFiles] = useState<File[]>([])

    const onSubmit = (data: PaymentEntry) => {

        createPaymentEntry({
            bank_transaction_name: selectedTransaction.name,
            payment_entry_doc: {
                ...data,
                custom_remarks: data.remarks ? true : false
            }
        }).then(async ({ message }) => {
            addToActionLog({
                type: 'payment',
                timestamp: (new Date()).getTime(),
                isBulk: false,
                items: [
                    {
                        bankTransaction: message.transaction,
                        voucher: {
                            reference_doctype: "Payment Entry",
                            reference_name: message.payment_entry.name,
                            reference_no: message.payment_entry.reference_no,
                            reference_date: message.payment_entry.reference_date,
                            posting_date: message.payment_entry.posting_date,
                            doc: message.payment_entry,
                        }
                    }
                ]
            })
            toast.success(_("Payment Entry Created"), {
                duration: 4000,
                closeButton: true,
                action: {
                    label: _("Undo"),
                    onClick: () => setBankRecUnreconcileModalAtom(selectedTransaction.name)
                },
                actionButtonStyle: {
                    backgroundColor: "rgb(0, 138, 46)"
                }
            })

            if (files.length > 0) {
                setIsUploading(true)

                const uploadPromises = files.map(f => {
                    return frappeFile.uploadFile(f, {
                        isPrivate: true,
                        doctype: "Payment Entry",
                        docname: message.payment_entry.name,
                    }, (_bytesUploaded, _totalBytes, progress) => {

                        setUploadProgress((currentProgress) => {
                            //If there are multiple files, we need to add the progress to the current progress
                            return currentProgress + ((progress?.progress ?? 0) / files.length)
                        })

                    })
                })

                return Promise.all(uploadPromises).then(() => {
                    setUploadProgress(0)
                    setIsUploading(false)
                })
            } else {
                return Promise.resolve()
            }

        }).then(() => {
            setUploadProgress(0)
            setIsUploading(false)
            onReconcile(selectedTransaction)
            onClose()
        })
    }

    if (isUploading && isCompleted) {
        return <FileUploadBanner uploadProgress={uploadProgress} />
    }

    return <Form {...form}>
        <form onSubmit={form.handleSubmit(onSubmit)}>
            <div className='flex flex-col gap-4'>
                {error && <ErrorBanner error={error} />}
                <div className='grid grid-cols-2 gap-4 items-start'>
                    {/* //// Neoffice — the whole form was re-laid out (e582a55). Upstream puts the transaction card */}
                    {/* //// in one column and a four-column party block in the other; ours surfaces Reference and */}
                    {/* //// both dates first, in two columns, because that is the order the Swiss statement is read */}
                    {/* //// in. Same fields, same names: at the merge take upstream's block and re-apply the order. */}
                    <div className='flex flex-col gap-3'>
                        <SelectedTransactionDetails transaction={selectedTransaction} />
                        <DataField name='reference_no' label={_("Reference")} isRequired inputProps={{ autoFocus: false }} />
                    </div>
                    <div className='grid grid-cols-2 gap-x-4 gap-y-2'>
                        <DateField
                            name='posting_date'
                            label={_("Posting Date")}
                            isRequired
                            inputProps={{ autoFocus: false }}
                        />
                        <DateField
                            name='reference_date'
                            label={_("Reference Date")}
                            isRequired
                            inputProps={{ autoFocus: false }}
                        />
                        <PartyTypeFormField
                            name='party_type'
                            label={isWithdrawal ? _("Paid to (Party Type)") : _("Received from (Party Type)")}
                            isRequired
                            inputProps={{
                                triggerProps: {
                                    className: 'w-full'
                                },
                                type: isWithdrawal ? 'Payable' : 'Receivable'
                            }}
                            rules={{
                                required: "Party Type is required"
                            }}
                        />
                        <PartyField />
                        <AccountDropdown isWithdrawal={isWithdrawal} />
                        <LinkFormField
                            name='mode_of_payment'
                            label={_("Mode of Payment")}
                            doctype="Mode of Payment"
                        />
                    </div>
                </div>

                <Separator />

                <InvoicesSection currency={selectedTransaction.currency ?? getCompanyCurrency(selectedTransaction.company ?? '')} />

                <Separator />

                <OtherChargesSection currency={selectedTransaction.currency ?? getCompanyCurrency(selectedTransaction.company ?? '')} />

                <Separator />

                {/* //// Neoffice — a wrapper div was REMOVED here (e582a55): upstream nests the remarks and the */}
                {/* //// attachments inside an extra flex column, which added a scrollbar inside the modal. The */}
                {/* //// grid below holds the same two fields. */}
                <div className="grid grid-cols-2 gap-4">
                    <SmallTextField
                        name='remarks'
                        label={_("Custom Remarks")}
                        //// Neoffice — wrapped in _() (e582a55); upstream ships the bare English description.
                        formDescription={_("This will be auto-populated if not set.")}
                    />
                    {/* //// Neoffice — attachments block rebuilt (e582a55, from bc1a48f): the justificatif dropped */}
                    {/* //// here is attached to the Payment Entry after it is created. The hand-written form-item div */}
                    {/* //// replaces upstream's wrapper so the dropzone sits level with the remarks field. */}
                    <div
                        data-slot="form-item"
                        className="flex flex-col gap-2"
                    >
                        <Label>{_("Attachments")}</Label>
                        <FileDropzone files={files} setFiles={setFiles} />
                    </div>
                </div>
                <DialogFooter>
                    <DialogClose asChild>
                        <Button variant={'outline'} disabled={loading}>{_("Cancel")}</Button>
                    </DialogClose>
                    <Button type='submit' disabled={loading || isUploading}>{_("Submit")}</Button>
                </DialogFooter>
            </div>
        </form>
    </Form>
}

const isUnpaidInvoicesButtonOpen = atom(false)

const PartyField = () => {

    const { control, setValue } = useFormContext<PaymentEntry>()

    const party_type = useWatch({
        control,
        name: `party_type`
    })

    const { call } = useContext(FrappeContext) as FrappeConfig

    const company = useWatch({ control, name: 'company' })

    const party_name = useWatch({ control, name: 'party_name' })

    const type = useWatch({ control, name: 'payment_type' })

    const party = useWatch({ control, name: 'party' })

    const setIsOpen = useSetAtom(isUnpaidInvoicesButtonOpen)

    const onChange = (event: ChangeEvent<HTMLInputElement>) => {
        // Fetch the party and account
        if (event.target.value) {
            call.get('mint.apis.bank_reconciliation.get_party_details', {
                company: company,
                party_type: party_type,
                party: event.target.value
            }).then((res) => {
                setValue('party_name', res.message.party_name)
                if (type === 'Pay') {
                    setValue('paid_to', res.message.party_account)
                } else {
                    setValue('paid_from', res.message.party_account)
                }
                setIsOpen(true)
            })
        } else {
            // Clear the party and account
            setValue('party_name', '')
            if (type === 'Pay') {
                setValue('paid_to', '')
            } else {
                setValue('paid_from', '')
            }
        }

    }

    if (!party_type) {
        return <DataField
            name={`party`}
            label={_("Party")}
            isRequired
            inputProps={{
                disabled: true,
            }}
        />
    }

    return <LinkFormField
        name={`party`}
        label={_("Party")}
        rules={{
            onChange
        }}
        // Show the party name if it's different from the party - usually the case when a naming series is used
        formDescription={party_name !== party ? party_name : undefined}
        doctype={party_type}

    />
}


const AccountDropdown = ({ isWithdrawal }: { isWithdrawal: boolean }) => {

    // If it's a withdrawal, then we need to show the "Paid to" account
    // If it's a deposit, then we need to show the "Paid from" account

    const { control, setValue } = useFormContext<PaymentEntry>()

    const party_type = useWatch({ control, name: 'party_type' })

    const setIsOpen = useSetAtom(isUnpaidInvoicesButtonOpen)

    const accountTypes: string[] | undefined = useMemo(() => {
        if (party_type === 'Supplier' || party_type === 'Employee' || party_type === 'Shareholder') {
            return ['Payable']
        } else if (party_type === 'Customer') {
            return ['Receivable']
        }
        return undefined
    }, [party_type])

    const onAccountChange = (event: ChangeEvent<HTMLInputElement>) => {
        if (event.target.value) {
            setValue('unallocated_amount', 0)
            setValue('total_allocated_amount', 0)
            setValue('difference_amount', 0)
            setValue('references', [])
            setIsOpen(true)
        }
    }


    if (isWithdrawal) {
        return <AccountFormField
            name='paid_to'
            label={_("Paid To (GL Account)")}
            isRequired
            rules={{
                required: 'Paid To is required',
                onChange: onAccountChange
            }}
            account_type={accountTypes}
        />

    } else {
        return <AccountFormField
            name='paid_from'
            label={_("Paid From (GL Account)")}
            isRequired
            rules={{
                required: 'Paid From is required',
                onChange: onAccountChange
            }}
            account_type={accountTypes}
        />
    }

}


const InvoicesSection = ({ currency }: { currency: string }) => {

    const { setTotalAllocatedAmount } = usePaymentEntryCalculations()

    const { control } = useFormContext<PaymentEntry>()
    const { fields, remove } = useFieldArray({
        control,
        name: 'references'
    })

    const [selectedRows, setSelectedRows] = useState<number[]>([])

    const onSelectRow = useCallback((index: number) => {
        setSelectedRows(prev => {
            if (prev.includes(index)) {
                return prev.filter(i => i !== index)
            }
            return [...prev, index]
        })
    }, [])

    const onSelectAll = useCallback(() => {
        setSelectedRows(prev => {
            if (prev.length === fields.length) {
                return []
            }
            return [...fields.map((_, index) => index)]
        })
    }, [fields])

    const onRemove = useCallback(() => {
        remove(selectedRows)
        setSelectedRows([])
    }, [remove, selectedRows])

    return <div className="flex flex-col gap-2">
        <div className="flex gap-4 items-center">
            <H4 className="text-base">{_("Invoices")}</H4>
            <GetUnpaidInvoicesButton currency={currency} />{/* //// Neoffice — the currency of the bank line, for the amounts of its window */}
        </div>
        <Table>
            <TableHeader>
                <TableRow>
                    <TableHead><Checkbox
                        disabled={fields.length === 0}
                        // Make this accessible to screen readers
                        aria-label={_("Select all")}
                        checked={selectedRows.length > 0 && selectedRows.length === fields.length}
                        onCheckedChange={onSelectAll} /></TableHead>
                    <TableHead>{_("Reference Document")}</TableHead>
                    <TableHead>{_("Invoice No")}</TableHead>
                    <TableHead>{_("Due Date")}</TableHead>
                    <TableHead className="text-right">{_("Grand Total")}</TableHead>
                    <TableHead className="text-right">{_("Outstanding")}</TableHead>
                    <TableHead className="text-right">{_("Allocated")}</TableHead>
                    <TableHead className='w-14'></TableHead>
                </TableRow>
            </TableHeader>
            <TableBody>
                {fields.map((field, index) => (
                    <TableRow key={field.id}>
                        <TableCell>
                            <Checkbox
                                checked={selectedRows.includes(index)}
                                onCheckedChange={() => onSelectRow(index)}
                                // Make this accessible to screen readers
                                aria-label={_("Select row {0}", [String(index + 1)])}
                            />
                        </TableCell>

                        <TableCell>
                            <a
                                target="_blank"
                                className="underline underline-offset-2"
                                href={`/app/${slug(field.reference_doctype)}/${field.reference_name}`}>{field.reference_doctype}: {field.reference_name}</a>
                        </TableCell>
                        <TableCell>
                            {field.bill_no ?? "-"}
                        </TableCell>
                        <TableCell>
                            {formatDate(field.due_date)}
                        </TableCell>
                        <TableCell className="text-right">
                            {formatCurrency(field.total_amount, currency)}
                        </TableCell>
                        <TableCell className="text-right">
                            {formatCurrency(field.outstanding_amount, currency)}
                        </TableCell>
                        <TableCell className="text-right max-w-36">
                            <CurrencyFormField
                                name={`references.${index}.allocated_amount`}
                                label={_("Allocated")}
                                isRequired
                                rules={{
                                    onChange: () => setTotalAllocatedAmount()
                                }}
                                hideLabel
                                currency={currency}
                            />
                        </TableCell>
                        <TableCell>
                            <DifferenceButton index={index} currency={currency} />
                        </TableCell>
                    </TableRow>
                ))}
            </TableBody>
        </Table>
        <div className="flex justify-between gap-2">
            <div className="flex gap-2 justify-end">
                {selectedRows.length > 0 && <div>
                    <Button size='sm' type='button' variant={'destructive'} onClick={onRemove}><Trash2 /> {_("Remove")}</Button>
                </div>}
            </div>
            <Summary currency={currency} />
        </div>
    </div>

}

const DifferenceButton = ({ index, currency }: { index: number, currency: string }) => {

    const { setTotalAllocatedAmount } = usePaymentEntryCalculations()

    const { control, setValue } = useFormContext<PaymentEntry>()

    const outstandingAmount = useWatch({
        control,
        name: `references.${index}.outstanding_amount`
    }) ?? 0

    const allocatedAmount = useWatch({
        control,
        name: `references.${index}.allocated_amount`
    }) ?? 0

    const difference = flt(outstandingAmount - allocatedAmount, 2)

    const onPayInFull = useCallback(() => {
        setValue(`references.${index}.allocated_amount`, outstandingAmount, { shouldDirty: true })
        setTotalAllocatedAmount()
    }, [outstandingAmount, index, setValue, setTotalAllocatedAmount])

    if (difference !== 0) {

        return <Tooltip>
            <TooltipTrigger asChild>
                <Button
                    variant='ghost'
                    onClick={onPayInFull}
                    size='icon'
                    className="text-muted-foreground">
                    <AlertCircleIcon />
                </Button>
            </TooltipTrigger>
            <TooltipContent>
                {_("The invoice is not fully allocated as there is a difference of {0}.", [formatCurrency(difference, currency) ?? ''])}
                <br />
                {_("Click to pay in full.")}
            </TooltipContent>
        </Tooltip>

    }

    return null
}

const Summary = ({ currency }: { currency: string }) => {

    const { control, setValue, getValues } = useFormContext<PaymentEntry>()

    const { setUnallocatedAmount } = usePaymentEntryCalculations()

    const amount = useWatch({
        control,
        name: 'paid_amount'
    })

    const unallocatedAmount = useWatch({
        control,
        name: 'unallocated_amount'
    })

    const allocatedAmount = useWatch({
        control,
        name: 'total_allocated_amount'
    })

    const differenceAmount = useWatch({
        control,
        name: 'difference_amount'
    })

    const onAddRow = useCallback((amount?: number) => {
        if (amount) {
            const deductions = getValues('deductions') ?? []

            setValue('deductions', [...deductions, {
                amount: amount,
                account: '',
                cost_center: getCompanyCostCenter(getValues('company')),
                description: ''
            } as PaymentEntryDeduction])

            setUnallocatedAmount()
        }
    }, [setUnallocatedAmount, getValues, setValue])

    const TextComponent = ({ className, children }: { className?: string, children: React.ReactNode }) => {
        return <span className={cn("w-32 text-right font-medium text-sm font-mono", className)}>{children}</span>
    }

    return <div className="flex flex-col gap-2 items-end">
        <div className="flex gap-2 justify-between">
            <TextComponent>{_("Total Amount")}</TextComponent>
            <TextComponent>{formatCurrency(amount, currency)}</TextComponent>
        </div>
        <div className="flex gap-2 justify-between">
            <TextComponent>{_("Allocated")}</TextComponent>
            <TextComponent>{formatCurrency(allocatedAmount, currency)}</TextComponent>
        </div>

        {(unallocatedAmount && unallocatedAmount !== 0) ? <div className="flex gap-2 justify-between">
            <TextComponent>{_("Unallocated")}</TextComponent>
            <Tooltip>
                <TooltipTrigger asChild>
                    <Button type='button' variant='link' className="p-0 text-destructive underline h-fit" role='button' onClick={() => onAddRow(unallocatedAmount ?? 0)}>
                        <TextComponent className='text-destructive'>{formatCurrency(unallocatedAmount, currency)}</TextComponent>
                    </Button>
                </TooltipTrigger>
                <TooltipContent>
                    {_("Add a charge to the payment entry with the unallocated amount")}
                </TooltipContent>
            </Tooltip>


        </div> : null}

        {(differenceAmount && differenceAmount !== 0) ? <div className="flex gap-2 justify-between">
            <TextComponent>{_("Difference")}</TextComponent>
            <Tooltip>
                <TooltipTrigger asChild>
                    <Button type='button' variant='link' className="p-0 text-destructive underline h-fit" role='button' onClick={() => onAddRow(differenceAmount ?? 0)}>
                        <TextComponent className='text-destructive'>{formatCurrency(differenceAmount, currency)}</TextComponent>
                    </Button>
                </TooltipTrigger>
                <TooltipContent>
                    {_("Add a charge to the payment entry with the difference amount")}
                </TooltipContent>
            </Tooltip>


        </div> : null}

    </div>
}
//// Neoffice — `currency`: the amounts of this window and of its list were written in the currency of the site
const GetUnpaidInvoicesButton = ({ currency }: { currency: string }) => {

    const [isOpen, setIsOpen] = useAtom(isUnpaidInvoicesButtonOpen)

    const { control } = useFormContext<PaymentEntry>()

    const partyType = useWatch({ control, name: 'party_type' })
    const party = useWatch({ control, name: 'party' })
    const partyName = useWatch({ control, name: 'party_name' })
    const amount = useWatch({ control, name: 'paid_amount' })

    return <>

        <Dialog open={isOpen} onOpenChange={setIsOpen}>
            {partyType && party && <DialogTrigger asChild>
                {/* //// Neoffice — wrapped in _() (1f2847e); upstream ships the bare English label. */}
                <Button variant='outline' size='sm' type='button'>{_("Get Unpaid Invoices")}</Button>
            </DialogTrigger>}
            {/* //// Neoffice — width rewritten (e582a55), same reason as the outer modal above. */}
            <DialogContent className='!max-w-[min(72vw,1000px)] w-[min(72vw,1000px)] sm:!max-w-[min(72vw,1000px)]'>
                <DialogHeader>
                    {/* //// Neoffice — wrapped in _() with placeholders (1f2847e). Upstream concatenates English */}
                    {/* //// fragments around the party name and the amount, which cannot be translated as a sentence. */}
                    <DialogTitle>{_("Select Invoices")}</DialogTitle>
                    <DialogDescription>{_("Unpaid invoices from {0} for {1}.", [partyName ?? '', formatCurrency(amount, currency)])}</DialogDescription>
                </DialogHeader>
                {/* //// Neoffice — `currency` added, see above. */}
                <FetchInvoicesModal currency={currency} onClose={() => setIsOpen(false)} />
            </DialogContent>
        </Dialog>
    </>
}

interface OutstandingInvoice {
    voucher_type: string
    voucher_no: string
    bill_no?: string
    due_date: string
    invoice_amount: number
    outstanding_amount: number,
    payment_term?: string,
    payment_term_outstanding?: string,
    account?: string,
    allocated_amount?: number,
    currency?: string, //// Neoffice — sent by the server already: the invoice says its own currency
}
const FetchInvoicesModal = ({ currency, onClose }: { currency: string, onClose: () => void }) => {

    const { getValues, setValue } = useFormContext<PaymentEntry>()

    const { allocatePartyAmount } = usePaymentEntryCalculations()

    const { data, isLoading, error } = useFrappeGetCall<{
        message: OutstandingInvoice[],
        _server_messages?: string
    }>('erpnext.accounts.doctype.payment_entry.payment_entry.get_outstanding_reference_documents', {
        args: {
            company: getValues('company'),
            posting_date: getValues('posting_date'),
            party_type: getValues('party_type'),
            party: getValues('party'),
            party_account: getValues('payment_type') === 'Pay' ? getValues('paid_to') : getValues('paid_from'),
            get_outstanding_invoices: true,
            allocate_payment_amount: 1
        }
    })

    const message = useMemo(() => {
        if (data && data._server_messages) {
            const message = JSON.parse(JSON.parse(data._server_messages)[0])

            return message.message
        }
        return ''
    }, [data])

    const [selectedInvoices, setSelectedInvoices] = useState<OutstandingInvoice[]>([])

    const onSelectRow = (row: OutstandingInvoice) => {
        if (selectedInvoices.includes(row)) {
            setSelectedInvoices(selectedInvoices.filter((invoice) => invoice !== row))
        } else {
            setSelectedInvoices([...selectedInvoices, row])
        }
    }

    const { call: allocateAmountToReferences, loading: allocateAmountToReferencesLoading, error: allocateAmountToReferencesError } = useFrappePostCall('run_doc_method')

    const onSelect = () => {

        allocateAmountToReferences({
            args: {
                paid_amount: getValues("payment_type") === "Pay" ? getValues("paid_amount") : getValues("received_amount"),
                allocate_payment_amount: 1,
                paid_amount_change: false
            },
            method: 'allocate_amount_to_references',
            docs: {
                doctype: 'Payment Entry',
                ...getValues(),
                name: "new-payment-entry-1",
                __unsaved: 1,
                __islocal: 1,
                references: selectedInvoices.map((ref: OutstandingInvoice) => ({
                    reference_doctype: ref.voucher_type,
                    reference_name: ref.voucher_no,
                    due_date: ref.due_date,
                    total_amount: ref.invoice_amount,
                    outstanding_amount: ref.outstanding_amount,
                    bill_no: ref.bill_no,
                    payment_term: ref.payment_term,
                    payment_term_outstanding: ref.payment_term_outstanding,
                    allocated_amount: ref.allocated_amount,
                    account: ref.account,
                    exchange_rate: 1,
                }))
            }
        }).then((res) => {
            const doc = res.docs[0]
            setValue('references', doc.references)
            setValue('unallocated_amount', doc.unallocated_amount)
            setValue('total_allocated_amount', doc.total_allocated_amount)
            setValue('difference_amount', doc.difference_amount)

            allocatePartyAmount(getValues("payment_type") === "Pay" ? getValues("paid_amount") : getValues("received_amount"))

            onClose()
        })
    }
    return <div className="flex flex-col gap-4">
        {isLoading ? <TableLoader columns={6} /> : null}
        {error && <ErrorBanner error={error} />}
        {error && <ErrorBanner error={allocateAmountToReferencesError} />}
        {message ? <MissingFiltersBanner text={<MarkdownRenderer content={message} />} /> : null}

        {data?.message && data?.message?.length > 0 ? <Table>
            <TableHeader>
                <TableRow>
                    <TableHead>
                        <Checkbox checked={selectedInvoices.length === data?.message?.length} onCheckedChange={(checked) => {
                            if (checked) {
                                setSelectedInvoices(data?.message)
                            } else {
                                setSelectedInvoices([])
                            }
                        }} />
                    </TableHead>
                    {/* //// Neoffice — upstream wrote these six column headers as bare JSX text, so they
                        stayed English whatever the user language; every other label in this file goes
                        through _(). We pass them through _() too. */}
                    <TableHead>
                        {/* //// Neoffice — see the block marker above: bare header text never went through _(), now it does (54d0d0a "fix(i18n): pass bare UI strings and throw titles through the translate helpers") */}
                        {_("Type")}
                    </TableHead>
                    <TableHead>
                        {/* //// Neoffice — see the block marker above: bare header text never went through _(), now it does (54d0d0a "fix(i18n): pass bare UI strings and throw titles through the translate helpers") */}
                        {_("Name")}
                    </TableHead>
                    <TableHead>
                        {/* //// Neoffice — see the block marker above: bare header text never went through _(), now it does (54d0d0a "fix(i18n): pass bare UI strings and throw titles through the translate helpers") */}
                        {_("Invoice No")}
                    </TableHead>
                    <TableHead>
                        {/* //// Neoffice — see the block marker above: bare header text never went through _(), now it does (54d0d0a "fix(i18n): pass bare UI strings and throw titles through the translate helpers") */}
                        {_("Due Date")}
                    </TableHead>
                    <TableHead className="text-right">
                        {/* //// Neoffice — see the block marker above: bare header text never went through _(), now it does (54d0d0a "fix(i18n): pass bare UI strings and throw titles through the translate helpers") */}
                        {_("Grand Total")}
                    </TableHead>
                    <TableHead className="text-right">
                        {/* //// Neoffice — see the block marker above: bare header text never went through _(), now it does (54d0d0a "fix(i18n): pass bare UI strings and throw titles through the translate helpers") */}
                        {_("Outstanding")}
                    </TableHead>
                </TableRow>
            </TableHeader>
            <TableBody>
                {data.message.map((ref) => (
                    <TableRow
                        key={ref.voucher_no}
                        onClick={(e) => {
                            const target = e.target as HTMLElement
                            // Do not select the checkbox if the user clicks on the checkbox or the link
                            if (target.tagName !== 'INPUT' && !target.className.includes('chakra-checkbox') && !target.className.includes('chakra-link')) {
                                onSelectRow(ref)
                            }
                        }}
                        className="cursor-pointer">
                        <TableCell>
                            <Checkbox checked={selectedInvoices.includes(ref)}
                                onCheckedChange={(checked) => {
                                    if (checked) {
                                        setSelectedInvoices([...selectedInvoices, ref])
                                    } else {
                                        setSelectedInvoices(selectedInvoices.filter((invoice) => invoice !== ref))
                                    }
                                }}
                            />
                        </TableCell>
                        <TableCell>
                            {/* //// Neoffice — the doctype's name in the user's language (« Sales Invoice » read in English, maintenance#2421) */}
                            {_(ref.voucher_type)}
                        </TableCell>
                        <TableCell>
                            <a
                                target="_blank"
                                className="underline underline-offset-2"
                                href={`/app/${slug(ref.voucher_type)}/${ref.voucher_no}`}>{ref.voucher_no}</a>
                        </TableCell>
                        <TableCell>
                            {ref.bill_no ?? "-"}
                        </TableCell>
                        <TableCell>
                            {formatDate(ref.due_date)}
                        </TableCell>
                        <TableCell className="text-right">
                            {formatCurrency(ref.invoice_amount, ref.currency ?? currency)}{/* //// Neoffice — its currency */}
                        </TableCell>
                        <TableCell className="text-right font-medium">
                            {formatCurrency(ref.outstanding_amount, ref.currency ?? currency)}{/* //// Neoffice — its currency */}
                        </TableCell>
                    </TableRow>
                ))}
            </TableBody>
        </Table> : null}
        {/* //// Neoffice — the summary and the buttons are the sticky bar of the dialog: with a long list of invoices they fell below the visible part (Daniel, 05.11). */}
        <div className="sticky bottom-0 z-10 -mx-6 -mb-6 mt-2 flex items-center justify-between border-t bg-background px-6 pb-6 pt-3">
            <div className="flex gap-2">
                {/* //// Neoffice — wrapped in _() (1f2847e); upstream ships the bare English labels. */}
                <span className="text-muted-foreground">{_("Invoices")}: <span className="text-foreground font-mono font-medium">{selectedInvoices.length}</span></span> /
                <span className="text-muted-foreground">{_("Total")}: <span className="text-foreground font-mono font-medium">{formatCurrency(selectedInvoices.reduce((acc, invoice) => acc + invoice.outstanding_amount, 0), selectedInvoices[0]?.currency ?? currency)}</span></span>
            </div>
            {/* //// Neoffice — see the block marker above: footer made static so it sits inside the sticky bar instead of fixing to the viewport (c635ba9). */}
            <DialogFooter className="static m-0 border-0 bg-transparent p-0">
                <DialogClose asChild>
                    {/* //// Neoffice — wrapped in _() (1f2847e). */}
                    <Button variant='ghost' disabled={allocateAmountToReferencesLoading}>{_("Cancel")}</Button>
                </DialogClose>
                {/* //// Neoffice — wrapped in _() (1f2847e). */}
                <Button onClick={onSelect} disabled={allocateAmountToReferencesLoading}>{_("Select")}</Button>
            </DialogFooter>
        </div>

    </div>
}



//// Neoffice — added: the row of the VAT that was cut out of the row at `index` is always the next one. It is not looked up by its
//// account: the account of the row above may have just been changed.
const vatRowOf = (rows: PaymentEntryDeduction[], index: number) =>
    rows[index]?._is_base_for_vat && rows[index + 1]?._is_vat_line ? rows[index + 1] : undefined

const OtherChargesSection = ({ currency }: { currency: string }) => {

    const { setTotalAllocatedAmount } = usePaymentEntryCalculations()
    //// Neoffice — the VAT hook pulled in (4aa971b): the deductions table now
    //// rewrites its own rows when a VAT line is added or removed. Upstream only reads the form.
    const { getValues, control } = useFormContext<PaymentEntry>()
    const { calculateVat } = useDeductionsVatCalculation()

    //// Neoffice — replace added to the field array (4aa971b): inserting a VAT line means
    //// rewriting the whole deductions array, not appending to it.
    const { fields, append, replace } = useFieldArray({
        control: control,
        name: 'deductions'
    })

    const [selectedRows, setSelectedRows] = useState<number[]>([])
    //// Neoffice — added (4aa971b): the VAT call is a round trip to the server, so the header
    //// shows a Calculating VAT indicator.
    const [isCalculating, setIsCalculating] = useState(false)
    //// Neoffice — added: the amount the field held when it was entered. Left unchanged, it is already net: its VAT is not cut again.
    const enteredAmount = useRef<number | null>(null)

    const onSelectRow = useCallback((index: number) => {
        setSelectedRows(prev => {
            if (prev.includes(index)) {
                return prev.filter(i => i !== index)
            }
            return [...prev, index]
        })
    }, [])

    const onSelectAll = useCallback(() => {
        setSelectedRows(prev => {
            if (prev.length === fields.length) {
                return []
            }
            return [...fields.map((_, index) => index)]
        })
    }, [fields])

    const onRemove = useCallback(() => {
        //// Neoffice — rewritten (4aa971b). Upstream removes rows one index at a time, which shifts
        //// the remaining indexes and detached the VAT line from its base line; filtering and
        //// replacing the whole array keeps the pairs together: a row goes with its VAT. Read from the
        //// form, not from the field array, which does not hold what was typed in the rows that stay.
        const rows = getValues('deductions') ?? []
        replace(rows.filter((_row, index) =>
            !selectedRows.includes(index) && !(selectedRows.includes(index - 1) && vatRowOf(rows, index - 1))))
        setSelectedRows([])
        setTotalAllocatedAmount()
    //// Neoffice — added (4aa971b): removing a VAT line has to put the tax back into its base
    //// line, otherwise the deduction total silently dropped by the VAT amount.
    }, [getValues, selectedRows, replace, setTotalAllocatedAmount])

    const onRemoveVat = useCallback((index: number) => {
        //// Neoffice — the VAT goes back into the row it was cut from, the one just above.
        const rows = getValues('deductions') ?? []
        const vat = vatRowOf(rows, index - 1)
        if (!vat) return
        const base = rows[index - 1]
        replace([
            ...rows.slice(0, index - 1),
            { ...base, amount: flt(flt(base.amount) + flt(vat.amount), 2), _is_base_for_vat: false },
            ...rows.slice(index + 1)
        ])
        setTotalAllocatedAmount()
    //// Neoffice — the rows are read from the form when the button is pressed
    }, [getValues, replace, setTotalAllocatedAmount])

    //// Neoffice — rewritten (c85829f, 4aa971b): upstream just appends an empty row; ours also
    //// focuses the Account field of the new row, because that is always the next thing typed.
    const onAdd = () => {
        append({
            account: '',
            cost_center: getCompanyCostCenter(getValues('company')),
            description: '',
            amount: 0
        } as PaymentEntryDeduction)

        //// Neoffice — added (c85829f): the row is focused through the DOM because the field
        //// components expose no ref. data-deduction-row exists for this.
        // Auto-focus on the Account field of the newly added row
        setTimeout(() => {
            const rows = document.querySelectorAll('[data-deduction-row]')
            const lastRow = rows[rows.length - 1]
            if (lastRow) {
                const accountBtn = lastRow.querySelector('[data-fieldname="account"] button') as HTMLButtonElement
                    ?? lastRow.querySelector('button[class*="min-w-64"]') as HTMLButtonElement
                if (accountBtn) {
                    accountBtn.focus()
                    accountBtn.click()
                }
            }
        }, 100)
    }

    //// Neoffice — added (4aa971b): the whole VAT round trip. When the account or the amount of a
    //// deduction changes, the server splits it into base + VAT and the field array is replaced
    //// with the result. Nothing like this exists upstream. The amount given is always the gross one: the
    //// VAT cut out of it takes the place of the VAT row the deduction already had.
    const cutVat = useCallback(async (index: number, gross: number) => {
        const whole = { ...getValues('deductions')?.[index], amount: gross, _is_base_for_vat: false } as PaymentEntryDeduction

        setIsCalculating(true)

        try {
            //// Neoffice — the whole row goes, never the net one
            const { message } = await calculateVat({
                deductions: [whole],
                company: getValues('company'),
                is_vat_excluded: false,
                disable_vat_calculation: false
            })

            //// Neoffice — read again after the answer: the VAT row it had is replaced, or leaves with an account that has no VAT
            const rows = getValues('deductions') ?? []
            const hadVatRow = !!vatRowOf(rows, index)
            if (!message.has_vat && !hadVatRow) return

            const parts = message.has_vat ? message.deductions.map(part => ({ ...part, amount: flt(part.amount, 2) })) : [whole]
            replace([...rows.slice(0, index), ...parts, ...rows.slice(index + (hadVatRow ? 2 : 1))])
            setTotalAllocatedAmount()
        } catch (error) {
            console.error('VAT calculation error:', error)
        } finally {
            setIsCalculating(false)
        }
    }, [calculateVat, getValues, replace, setTotalAllocatedAmount])

    //// Neoffice — added: another account, another rule. What it cuts is the gross amount of the row, its own and its VAT row's.
    const onAccountChange = useCallback((index: number) => {
        const rows = getValues('deductions') ?? []
        const gross = flt(flt(rows[index]?.amount) + flt(vatRowOf(rows, index)?.amount), 2)
        if (!rows[index]?.account || gross === 0) return
        cutVat(index, gross)
    }, [cutVat, getValues])

    //// Neoffice — added: the field is entered, its amount is remembered (see enteredAmount).
    const onAmountFocus = useCallback((index: number) => {
        enteredAmount.current = flt(getValues('deductions')?.[index]?.amount, 2)
    }, [getValues])

    //// Neoffice — added: an amount that was typed is gross, whatever the row showed before. One that was not touched is left alone:
    //// its VAT was cut again each time the field was left (37.47, 34.66, 32.06 out of 40.50).
    const onAmountBlur = useCallback((index: number) => {
        const row = getValues('deductions')?.[index]
        const amount = flt(row?.amount, 2)
        if (!row?.account || amount === 0 || amount === enteredAmount.current) return
        cutVat(index, amount)
    }, [cutVat, getValues])

    return <div className="flex flex-col gap-2">
        <div className="flex gap-2 items-center">
            {/* //// Neoffice — wrapped in _() (1f2847e). */}
            <H4 className="text-base">{_("Other Charges / Deductions")}</H4>
            <TotalDeductions currency={currency} />
            {/* //// Neoffice — added (4aa971b): the VAT split is a server call, so it needs a visible state. */}
            {isCalculating && <span className="text-xs text-muted-foreground">{_("Calculating VAT...")}</span>}
        </div>
        <Table>
            <TableHeader>
                <TableRow>
                    <TableHead><Checkbox
                        disabled={fields.length === 0}
                        aria-label={_("Select all")}
                        checked={selectedRows.length > 0 && selectedRows.length === fields.length}
                        onCheckedChange={onSelectAll} /></TableHead>
                    <TableHead>{_("Account")} <span className="text-destructive">*</span></TableHead>
                    <TableHead>{_("Cost Center")} <span className="text-destructive">*</span></TableHead>
                    <TableHead>{_("Description")}</TableHead>
                    <TableHead className="text-right">{_("Amount")} <span className="text-destructive">*</span></TableHead>
                    {/* //// Neoffice — added column (4aa971b): holds the VAT badge and the remove-VAT button. */}
                    <TableHead className="w-14"></TableHead>
                </TableRow>
            </TableHeader>
            <TableBody>
                {/* //// Neoffice — the whole row renderer below is ours (4aa971b). Upstream draws one plain row */}
                {/* //// per deduction; ours marks the base line and its generated VAT line, greys the VAT row's */}
                {/* //// account and amount (they come from the tax template, not from the user), and offers to */}
                {/* //// fold the VAT back into the base. At the merge keep both sides. */}
                {fields.map((field, index) => {
                    const isVatLine = field._is_vat_line
                    const isBaseForVat = field._is_base_for_vat

                    return (
                        <TableRow
                            key={field.id}
                            data-deduction-row={index}
                            className={cn(
                                isVatLine && 'bg-blue-50 dark:bg-blue-950/20'
                            )}
                        >
                            <TableCell>
                                {!isVatLine && <Checkbox
                                    checked={selectedRows.includes(index)}
                                    onCheckedChange={() => onSelectRow(index)}
                                    aria-label={_("Select row {0}", [String(index + 1)])}
                                />}
                            </TableCell>

                            <TableCell className="align-top">
                                <div className="flex items-center gap-2">
                                    {isVatLine ? (
                                        <div className="flex items-center gap-2">
                                            <span className="text-sm">{field.account}</span>
                                            <span className='text-xs bg-blue-100 dark:bg-blue-900 text-blue-700 dark:text-blue-300 px-2 py-0.5 rounded'>
                                                {_("VAT")}
                                            </span>
                                        </div>
                                    ) : (
                                        <AccountFormField
                                            name={`deductions.${index}.account`}
                                            label={_("Account")}
                                            rules={{
                                                required: _("Account is required"),
                                                //// Neoffice — another account cuts the gross amount again
                                                onChange: () => onAccountChange(index)
                                            }}
                                            buttonClassName="min-w-64"
                                            isRequired
                                            hideLabel
                                        />
                                    )}
                                </div>
                            </TableCell>
                            <TableCell className="align-top">
                                {isVatLine ? (
                                    <span className="text-sm text-muted-foreground">{field.cost_center}</span>
                                ) : (
                                    <LinkFormField
                                        doctype="Cost Center"
                                        reference_doctype="Payment Entry Deduction"
                                        customQuery={{
                                            query: "erpnext.controllers.queries.get_filtered_dimensions",
                                            filters: {
                                                "dimension": "cost_center",
                                                "company": getValues('company'),
                                            }
                                        }}
                                        rules={{
                                            required: _("Cost Center is required"),
                                        }}
                                        name={`deductions.${index}.cost_center`}
                                        label={_("Cost Center")}
                                        buttonClassName="min-w-48"
                                        hideLabel
                                    />
                                )}
                            </TableCell>
                            <TableCell className="align-top">
                                {isVatLine ? (
                                    <span className="text-sm text-muted-foreground italic">{field.description}</span>
                                ) : (
                                    <DataField
                                        name={`deductions.${index}.description`}
                                        label={_("Remarks")}
                                        inputProps={{
                                            placeholder: _("e.g. Bank Charges"),
                                            className: 'min-w-64'
                                        }}
                                        hideLabel
                                    />
                                )}
                            </TableCell>
                            {/* //// Neoffice — the amount the field is entered with, see onAmountBlur */}
                            <TableCell className="text-right align-top" onFocusCapture={isVatLine ? undefined : () => onAmountFocus(index)}>
                                {isVatLine ? (
                                    <span className="font-mono text-sm text-blue-700 dark:text-blue-300">
                                        {formatCurrency(field.amount, currency)}
                                    </span>
                                ) : (
                                    <CurrencyFormField
                                        name={`deductions.${index}.amount`}
                                        label={_("Amount")}
                                        isRequired
                                        hideLabel
                                        currency={currency}
                                        rules={{
                                            onChange: () => {
                                                setTotalAllocatedAmount()
                                            },
                                            onBlur: () => {
                                                //// Neoffice — only an amount that was typed has its VAT cut
                                                onAmountBlur(index)
                                            }
                                        }}
                                    />
                                )}
                            </TableCell>
                            <TableCell>
                                {isVatLine && (
                                    <Tooltip>
                                        <TooltipTrigger asChild>
                                            <Button
                                                variant='ghost'
                                                size='icon'
                                                type='button'
                                                className="text-blue-600 hover:text-blue-800"
                                                onClick={() => onRemoveVat(index)}
                                            >
                                                <X className="w-4 h-4" />
                                            </Button>
                                        </TooltipTrigger>
                                        <TooltipContent>
                                            {_("Remove VAT extraction")}
                                        </TooltipContent>
                                    </Tooltip>
                                )}
                            </TableCell>
                        </TableRow>
                    )
                })}
            </TableBody>
        </Table>
        <div className="flex justify-between gap-2">
            <div className="flex gap-2 justify-end">
                <div>
                    <Button size='sm' type='button' variant={'outline'} onClick={onAdd}><Plus /> {_("Add Row")}</Button>
                </div>
                {selectedRows.length > 0 && <div>
                    <Button size='sm' type='button' variant={'destructive'} onClick={onRemove}><Trash2 /> {_("Remove")}</Button>
                </div>}
            </div>
        </div>
    </div>
}

const TotalDeductions = ({ currency }: { currency: string }) => {

    const { control } = useFormContext<PaymentEntry>()

    const total_deductions = useWatch({ control, name: 'deductions' })?.reduce((acc: number, row: PaymentEntryDeduction) => acc + row.amount, 0) ?? 0

    return <span className={cn("font-mono font-medium", total_deductions !== 0 ? "text-destructive" : "text-muted-foreground")}>({formatCurrency(total_deductions, currency)})</span>
}
export default RecordPaymentModal