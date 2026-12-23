//// Neoffice — added file (no upstream equivalent). What undoing a match gives back. A payment that was more than the bank line can be
//// made again with the difference booked on an account (VoucherDifferenceModal); undoing the match brings it back as it was, and the
//// two windows of the undo say so before the click, with the sums (asked on 2026-12-23). Nothing is shown for any other match.
import { useFrappeGetCall } from "frappe-react-sdk"
import { formatCurrency } from "@/lib/numbers"
import _ from "@/lib/translate"

interface GivenBack {
    voucher: string
    amount: number
    difference: number
}

const PaymentGivenBack = ({ transaction, currency }: { transaction: string, currency: string }) => {
    const { data } = useFrappeGetCall<{ message: GivenBack[] }>(
        "mint.apis.voucher_difference.get_payments_given_back",
        { bank_transaction: transaction },
        ["payments-given-back", transaction],
        { revalidateOnFocus: false },
    )
    return (
        <>
            {data?.message.map((payment) => (
                <p key={payment.voucher} className="rounded-md border bg-muted/40 p-3 text-sm">
                    {_("The payment {0} goes back to {1}, as before: the difference of {2} is no longer booked.", [
                        payment.voucher,
                        formatCurrency(payment.amount, currency),
                        formatCurrency(payment.difference, currency),
                    ])}
                </p>
            ))}
        </>
    )
}

export default PaymentGivenBack
