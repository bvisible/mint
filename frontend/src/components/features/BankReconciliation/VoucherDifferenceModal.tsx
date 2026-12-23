//// Neoffice — added file (no upstream equivalent). The question asked before a bank line is matched with a payment that says
//// MORE than the bank moved. Upstream matches it at the click, whatever the sums: a line of 160 was closed on a payment of 6,900 of
//// somebody else, and only a small red icon said so (asked on 2026-12-23). The two sums, the two dates and the two names are set side
//// by side, then the person says what becomes of the difference: the rest goes through another transfer, or it is booked on an account
//// and the payment made again for what the bank moved. Nothing is chosen in advance: the third way out, « this is not the right
//// payment », is as near as the other two. The choices look like those of the gap card (GapDecisionCard), which asks the same
//// thing of an invoice; the explanation of each is behind its lightbulb, never a permanent line.
import { FrappeContext, useFrappeGetCall, type FrappeConfig } from "frappe-react-sdk"
import { useContext, useState } from "react"
import { toast } from "sonner"
import AccountsDropdown from "@/components/common/AccountsDropdown"
import InfoHint, { MANUAL } from "@/components/features/StatementImports/InfoHint"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import ErrorBanner from "@/components/ui/error-banner"
import { formatDate } from "@/lib/date"
import { getErrorMessage, slug } from "@/lib/frappe"
import { formatCurrency } from "@/lib/numbers"
import _ from "@/lib/translate"
import { cn } from "@/lib/utils"
import type { LinkedPayment, UnreconciledTransaction } from "./utils"

/** What the server says of a line and of the voucher it would be matched with (mint/apis/voucher_difference.py). */
export interface VoucherDifference {
    difference: number
    currency: string
    receiving: boolean
    line_amount: number
    line_date: string
    line_party: string | null
    voucher_amount: number
    voucher_date: string | null
    voucher_party: string | null
    can_book: boolean
    book_problem: string
    account: string | null
    rows: { account: string, amount: number }[]
    bank_account: string
}

export type DifferenceAnswer = { difference: "awaiting" | "booked", account?: string }

const METHOD = "mint.apis.voucher_difference.get_voucher_difference"

/** Asks the server, at the click, by how much the voucher exceeds the line. Nothing is answered when it cannot say. */
export const useVoucherDifference = () => {
    const { call } = useContext(FrappeContext) as FrappeConfig
    const [loading, setLoading] = useState(false)
    const ask = async (transaction: UnreconciledTransaction, voucher: LinkedPayment): Promise<VoucherDifference | null> => {
        setLoading(true)
        try {
            const answer = await call.get(METHOD, { bank_transaction: transaction.name, voucher_type: voucher.doctype, voucher_name: voucher.name })
            return answer.message
        } catch (error) {
            toast.error(_("Error"), { duration: 5000, description: getErrorMessage(error as Parameters<typeof getErrorMessage>[0]) })
            return null
        } finally {
            setLoading(false)
        }
    }
    return { call: ask, loading }
}

interface Props {
    transaction: UnreconciledTransaction
    voucher: LinkedPayment
    /** what the server said at the click: the window opens on it, and asks again only for another account */
    first: VoucherDifference
    loading: boolean
    onAnswer: (answer: DifferenceAnswer) => void
    onClose: () => void
}

const VoucherDifferenceModal = ({ transaction, voucher, first, loading, onAnswer, onClose }: Props) => {
    const [choice, setChoice] = useState<DifferenceAnswer["difference"] | null>(null)
    const [account, setAccount] = useState<string | null>(null)

    const { data, error, isLoading } = useFrappeGetCall<{ message: VoucherDifference }>(
        METHOD,
        { bank_transaction: transaction.name, voucher_type: voucher.doctype, voucher_name: voucher.name, account: account ?? undefined },
        account ? ["voucher-difference", transaction.name, voucher.name, account] : null,
        { revalidateOnFocus: false, keepPreviousData: true },
    )
    const facts = (account && data?.message) || first
    const money = (amount: number) => formatCurrency(amount, facts.currency)
    const chosen = account ?? facts.account
    // an account that the server refuses (not one of income or expense) is not one to book on
    const ready = choice === "awaiting" || (choice === "booked" && !!chosen && !isLoading && !(account && error))

    const row = (label: string, amount: number, date?: string | null, party?: string | null, strong = false) => (
        <div className={cn("flex items-baseline justify-between gap-4 py-1.5 text-sm", strong ? "font-medium" : "border-b")}>
            <span className="min-w-0">
                {label}
                {(date || party) && <span className="text-muted-foreground">{[date ? formatDate(date) : "", party].filter(Boolean).map((part) => ` · ${part}`).join("")}</span>}
            </span>
            <span className="shrink-0 font-mono tabular-nums">{money(amount)}</span>
        </div>
    )

    const tile = (value: DifferenceAnswer["difference"], label: string, hint: string, disabled = false) => (
        <div className="flex items-center gap-2">
            <button
                type="button"
                role="radio"
                aria-checked={choice === value}
                disabled={disabled}
                onClick={() => setChoice(value)}
                className={cn(
                    "flex min-h-10 min-w-0 flex-1 items-center gap-3 rounded-lg border bg-card px-3 py-2 text-left text-sm font-medium disabled:cursor-not-allowed disabled:opacity-50",
                    choice === value ? "border-2 border-foreground px-[11px]" : "enabled:hover:bg-muted",
                )}
            >
                <span className={cn("size-4 shrink-0 rounded-full border-2", choice === value ? "border-foreground bg-[radial-gradient(circle,currentColor_0_4px,transparent_4.5px)]" : "border-muted-foreground/50")} />
                <span className="min-w-0 flex-1">{label}</span>
            </button>
            <InfoHint href={MANUAL.manualPayment}>{hint}</InfoHint>
        </div>
    )

    return (
        <Dialog open onOpenChange={(open) => { if (!open && !loading) onClose() }}>
            {/* the column never grows with its content: with a sum over a million, the two buttons go one under the other */}
            <DialogContent className="grid-cols-[minmax(0,1fr)] sm:max-w-xl">
                <DialogHeader>
                    <DialogTitle className="pr-8 text-xl leading-tight font-medium">{_("This payment is {0} more than the bank line", [money(facts.difference)])}</DialogTitle>
                    <DialogDescription asChild>
                        <a className="w-fit underline underline-offset-2" href={`/app/${slug(voucher.doctype)}/${voucher.name}`} target="_blank" rel="noopener noreferrer">{voucher.name}</a>
                    </DialogDescription>
                </DialogHeader>
                {error && <ErrorBanner error={error} />}
                <div className="flex flex-col">
                    {row(_("Bank line"), facts.line_amount, facts.line_date, facts.line_party)}
                    {row(_("Payment still to match"), facts.voucher_amount, facts.voucher_date, facts.voucher_party)}
                    {row(_("Difference"), facts.difference, null, null, true)}
                </div>
                <div className="flex flex-col gap-2" role="radiogroup" aria-label={_("What becomes of the difference?")}>
                    <span className="text-base font-medium">{_("What becomes of the difference?")}</span>
                    {tile(
                        "awaiting",
                        facts.receiving ? _("The rest comes in another transfer") : _("The rest leaves in another transfer"),
                        _("The bank line is matched for {0}. The payment stays open for {1}, and is proposed again for the next transfer.", [money(facts.line_amount), money(facts.difference)]),
                    )}
                    {tile(
                        "booked",
                        facts.receiving ? _("The rest will not come: book it") : _("The rest will not be paid: book it"),
                        facts.can_book
                            ? _("The payment is cancelled and made again for {0}, with {1} on the account you choose. The invoice it settles stays settled. For a fee kept by the bank or a small loss.", [money(facts.line_amount), money(facts.difference)])
                            : facts.book_problem,
                        !facts.can_book,
                    )}
                    {choice === "booked" && facts.can_book && (
                        <div className="flex flex-col gap-2 rounded-md border bg-muted/40 p-3">
                            <span className="text-sm font-medium">{_("Account for the difference")}</span>
                            <AccountsDropdown
                                root_type={["Income", "Expense"]}
                                company={transaction.company}
                                value={chosen ?? undefined}
                                onChange={(value) => setAccount(value || null)}
                            />
                            {/* only when the account cuts the VAT: one row would repeat the account and the sum said just above */}
                            {chosen && facts.rows.length > 1 && facts.rows.map((line, index) => (
                                <div key={`${line.account}-${index}`} className="flex justify-between gap-4 text-sm">
                                    <span className="min-w-0 text-muted-foreground">{line.account}</span>
                                    <span className="shrink-0 font-mono tabular-nums">{money(line.amount)}</span>
                                </div>
                            ))}
                        </div>
                    )}
                </div>
                <DialogFooter className="sm:flex-wrap">
                    <Button type="button" variant="outline" disabled={loading} onClick={onClose}>{_("This is not the right payment")}</Button>
                    <Button
                        type="button"
                        disabled={!ready || loading}
                        onClick={() => choice && onAnswer({ difference: choice, account: choice === "booked" ? chosen ?? undefined : undefined })}
                    >
                        {choice === "booked" ? _("Book {0} and reconcile", [money(facts.difference)]) : _("Reconcile")}
                    </Button>
                </DialogFooter>
            </DialogContent>
        </Dialog>
    )
}

export default VoucherDifferenceModal
