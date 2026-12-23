//// Neoffice — added file (no upstream equivalent in Mint). The amount of a rule's line is a number or a calculation on
//// `transaction_amount`, like "transaction_amount * 0.5". Upstream ran it as code of the page; it is read here as a
//// calculation, and nothing else: numbers, transaction_amount, + - * / % and parentheses.
////
//// ERPNext 16 has this file too (banking/src/lib/amountFormula.ts, frappe/erpnext 2cb577b912), under the same name and
//// with the same `evaluateAmountFormula`, on the package safe-expr-eval 1.0.4. We do not take the package: it skips what it
//// does not know instead of refusing it, so an amount comes out wrong without a word ("transaction_amount * .5" gives
//// 5 times the amount, "transaction_amount ^ 2" the amount itself). To bring back to the banking module at the v16 move.
////
//// The server reads the same things at the save (mint/apis/amount_formula.py); both are tested on one list,
//// mint/apis/amount_formula_cases.json (`yarn test`).

/** A number or the name stops where it is written: "12abc", "0.5.5" and "transaction_amounts" are read as neither. */
const TOKEN = /\s*((?:transaction_amount|[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?![\w.])|[-+*/%()])/y

const tokenize = (formula: string): string[] => {
    const text = formula.trim()
    const tokens: string[] = []
    TOKEN.lastIndex = 0
    while (TOKEN.lastIndex < text.length) {
        const position = TOKEN.lastIndex
        const token = TOKEN.exec(text)
        if (!token) throw new SyntaxError(`Not a calculation, from position ${position}: ${formula}`)
        tokens.push(token[1])
    }
    return tokens
}

const calculate = (formula: string, transactionAmount: number): number => {
    const tokens = tokenize(formula)
    let next = 0

    const operand = (): number => {
        const token = tokens[next++]
        if (token === "-") return -operand()
        if (token === "+") return operand()
        if (token === "(") {
            const value = sum()
            if (tokens[next++] !== ")") throw new SyntaxError(`A parenthesis is not closed: ${formula}`)
            return value
        }
        const value = token === "transaction_amount" ? transactionAmount : Number(token)
        if (Number.isNaN(value)) throw new SyntaxError(`A number is missing: ${formula}`)
        return value
    }

    const product = (): number => {
        let value = operand()
        while (["*", "/", "%"].includes(tokens[next])) {
            const operator = tokens[next++]
            const right = operand()
            value = operator === "*" ? value * right : operator === "/" ? value / right : value % right
        }
        return value
    }

    const sum = (): number => {
        let value = product()
        while (["+", "-"].includes(tokens[next])) {
            value = tokens[next++] === "+" ? value + product() : value - product()
        }
        return value
    }

    const value = sum()
    if (next < tokens.length) throw new SyntaxError(`An operator is missing: ${formula}`)
    return value
}

/** What the formula gives for this transaction, or null when it is not a calculation. */
export const computeAmountFormula = (formula: string, transactionAmount: number): number | null => {
    try {
        const value = calculate(formula, transactionAmount)
        return Number.isFinite(value) ? value : null
    } catch {
        return null
    }
}

/** The amount to write in the entry: 0 for an empty amount, and for one that cannot be computed. */
export const evaluateAmountFormula = (formula: string, transactionAmount: number): number =>
    computeAmountFormula(formula, transactionAmount) ?? 0
