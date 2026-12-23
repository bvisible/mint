//// Neoffice — added file (no upstream equivalent): what the screen computes from the amount of a rule's line, on the
//// list the server is tested on (mint/apis/amount_formula_cases.json). Run by `yarn test`, before each build.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { build } from 'esbuild'

const here = new URL('.', import.meta.url)
const cases = JSON.parse(readFileSync(new URL('../../mint/apis/amount_formula_cases.json', here), 'utf8'))
const bundle = await build({
    entryPoints: [new URL('../src/lib/amountFormula.ts', here).pathname],
    bundle: true,
    write: false,
    format: 'esm',
})
const { computeAmountFormula, evaluateAmountFormula } = await import(
    `data:text/javascript;base64,${Buffer.from(bundle.outputFiles[0].contents).toString('base64')}`
)

for (const [formula, amount, expected] of cases.calculations) {
    test(`« ${formula} » of ${amount} is ${expected}`, () => {
        assert.ok(Math.abs(evaluateAmountFormula(formula, amount) - expected) < 1e-9)
    })
}

for (const formula of cases.refused) {
    test(`« ${formula} » is no calculation: said so to who writes the rule, 0 in the entry`, () => {
        assert.equal(computeAmountFormula(formula, 200), null)
        assert.equal(evaluateAmountFormula(formula, 200), 0)
    })
}

test('an empty amount is 0, and so is a division by zero', () => {
    assert.equal(evaluateAmountFormula('', 200), 0)
    assert.equal(evaluateAmountFormula('   ', 200), 0)
    assert.equal(evaluateAmountFormula('transaction_amount / 0', 200), 0)
})
