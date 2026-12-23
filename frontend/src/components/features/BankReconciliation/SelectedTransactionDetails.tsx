import { useMemo } from 'react'
import { ArrowDownRight, ArrowUpRight, Calendar, Landmark } from 'lucide-react'
import { formatCurrency } from '@/lib/numbers'
import { formatDate } from '@/lib/date'
import { UnreconciledTransaction, useGetBankAccounts } from './utils'
import { getCompanyCurrency } from '@/lib/company'
import { Card, CardContent } from '@/components/ui/card'
import { cn } from '@/lib/utils'
import _ from '@/lib/translate'

type Props = {
    transaction: UnreconciledTransaction,
    showAccount?: boolean,
    account?: string
}

const SelectedTransactionDetails = ({ transaction, showAccount = false, account }: Props) => {

    const isWithdrawal = transaction.withdrawal && transaction.withdrawal > 0

    const { banks } = useGetBankAccounts()

    const bank = useMemo(() => {
        if (transaction.bank_account) {
            return banks?.find((bank) => bank.name === transaction.bank_account)
        }
        return null
    }, [transaction.bank_account, banks])

    const amount = transaction.withdrawal ? transaction.withdrawal : transaction.deposit

    const currency = transaction.currency || getCompanyCurrency(transaction.company ?? '')

    return (
        <Card className='rounded-md py-4'>
            <CardContent className='px-4'>
                <div className='flex flex-col gap-2'>
                    <div className='flex justify-between'>
                        <div className='flex flex-col gap-2'>
                            <div className='flex flex-col'> {bank?.logo ? <img
                                src={`/assets/mint/mint/${bank.logo}`}
                                alt={bank.bank}
                                //// Neoffice — bank logo constrained (e582a55). Upstream lets the <img> size itself; the
                                //// Swiss logos we added (PostFinance, Raiffeisen, ZKB) are much wider than the Indian ones
                                //// and blew the detail card open. Box only, no behaviour change.
                                className="object-left object-contain"
                                style={{ maxWidth: '96px', maxHeight: '28px', width: 'auto', height: 'auto' }}
                            /> :
                                <Landmark size={'30px'} />
                            }
                                <span className='font-medium text-sm'>{transaction.bank_account}</span>
                            </div>
                            <div className='flex items-center gap-1'>
                                <Calendar size='16px' />
                                <span className='text-sm'>{formatDate(transaction.date, 'Do MMM YYYY')}</span>
                            </div>
                        </div>
                        <div className='flex flex-col gap-1'>
                            <div className={cn('flex items-center gap-1 text-right px-0 justify-end py-1 rounded-sm',
                                isWithdrawal ? 'text-destructive' : 'text-green-600'
                            )}>
                                {isWithdrawal ? <ArrowUpRight className="w-5 h-5 text-destructive" /> : <ArrowDownRight className="w-5 h-5 text-green-600" />}
                                <span className='text-sm font-semibold uppercase'>{isWithdrawal ? _('Spent') : _('Received')}</span>
                            </div>
                            <span className='font-semibold font-mono text-lg text-right pr-0.5'>{formatCurrency(amount, currency)}</span>
                            {transaction.unallocated_amount && transaction.unallocated_amount !== amount ? <span className='text-muted-foreground'>{_("Unallocated")}: {formatCurrency(transaction.unallocated_amount, currency)}</span> : null}{/* //// Neoffice — the currency of the line, not of the site */}
                        </div>
                    </div>
                    <div className='flex flex-col gap-1'>
                        <span className='text-sm'>{transaction.description}</span>
                        {transaction.reference_number ? <span className='text-sm text-muted-foreground'>{_("Ref")}: {transaction.reference_number}</span> : null}
                        {showAccount && account ? <span className='text-sm text-muted-foreground'>{_("GL Account")}: {account}</span> : null}
                    </div>

                </div>
            </CardContent >
        </Card >
    )
}

export default SelectedTransactionDetails