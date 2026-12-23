//// Neoffice — added file (no upstream equivalent): what an amount field reads when a person types or pastes an amount, and in
//// which currency an amount is written. « 1500,5 » was read 15005 and nothing said it. The field is played with the very functions
//// of the library that draws it (react-currency-input-field), with the separators our helper gives it. Run by `yarn test`.
import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { test } from 'node:test'
import { build } from 'esbuild'

const source = new URL('../src/', import.meta.url).pathname
const bundle = await build({
    stdin: {
        contents: `
            export * from './lib/numbers'
            export { cleanValue, formatValue } from 'react-currency-input-field'
        `,
        resolveDir: source,
        loader: 'ts',
    },
    bundle: true,
    write: false,
    format: 'esm',
})

const site = { number_format: "#'###.##", currency: 'CHF' }
globalThis.window = globalThis
globalThis.frappe = { boot: { sysdefaults: site } }
const { cleanValue, formatValue, getCurrencyFormatInfo, readDecimalComma } = await import(
    `data:text/javascript;base64,${Buffer.from(bundle.outputFiles[0].contents).toString('base64')}`
)

/** An amount field of the screen, for a site that writes its numbers `format`. */
const field = (format, prefix = 'CHF ') => {
    site.number_format = format
    const { group_sep: groupSeparator, decimal_str: decimalSeparator } = getCurrencyFormatInfo('CHF')
    const options = { groupSeparator, decimalSeparator, prefix }
    const read = (raw) => cleanValue({
        value: raw, decimalsLimit: 2, transformRawValue: readDecimalComma?.(groupSeparator, decimalSeparator), ...options,
    })
    const amount = (raw) => parseFloat(read(raw).replace(decimalSeparator, '.'))
    return {
        // the whole text at once, in the place of what the field held (it is selected when the field is entered)
        paste: (text) => amount(text),
        // one key after the other: at each key the field reads what it shows and writes it again
        type: (text) => amount([...text].reduce((shown, key) => formatValue({ value: read(shown + key), ...options }), '')),
    }
}

for (const [text, expected] of [
    ['1500,5', 1500.5],
    ['1500,50', 1500.5],
    ['1500.5', 1500.5],
    ["1'500.50", 1500.5],
    ["1'500,50", 1500.5],
    ['1.500,50', 1500.5],
    ['1,500.50', 1500.5],
    ['1,500', 1500],
    ['1,500,000', 1500000],
    ['0,05', 0.05],
    ['CHF 1500,5', 1500.5],
]) {
    test(`« ${text} » pasted in a field in francs is ${expected}`, () => {
        assert.equal(field("#'###.##").paste(text), expected)
    })
}

for (const [text, expected] of [
    ['1500,5', 1500.5],
    ['1500,50', 1500.5],
    ['1500.50', 1500.5],
    ["1'500.50", 1500.5],
    ["1'500,50", 1500.5],
    ['0,05', 0.05],
]) {
    test(`« ${text} » typed key by key in a field in francs is ${expected}`, () => {
        assert.equal(field("#'###.##").type(text), expected)
        assert.equal(field('# ###.##').type(text.replace("'", ' ')), expected)
    })
}

test('where the comma has a meaning already, the field reads it as before', () => {
    assert.equal(field('#,###.##').type('1,500.50'), 1500.5)
    assert.equal(field('#,###.##').paste('1,500'), 1500)
    assert.equal(field('#.###,##').type('1500,5'), 1500.5)
    assert.equal(field('#.###,##').paste('1.500,50'), 1500.5)
})

const files = readdirSync(source, { recursive: true })
    .filter((file) => /\.tsx?$/.test(file))
    // what is commented out is not shown (`{/* … */}`)
    .map((file) => [file, readFileSync(source + file, 'utf8').replace(/\{\/\*[\s\S]*?\*\/\}/g, '')])

test('every amount field reads the comma', () => {
    const fields = files.flatMap(([file, text]) => text.split(/<CurrencyInput\b/).slice(1).map((props) => [file, props.split('/>')[0]]))
    assert.ok(fields.length >= 3)
    for (const [file, props] of fields) {
        assert.match(props, /transformRawValue=\{readDecimalComma\(groupSeparator, decimalSeparator\)\}/, file)
    }
})

test('an amount filter opens empty: written in it, « 0.00 » swallowed the first figure typed', () => {
    // two decimals are there already: the figure typed after them is the third one, which the field drops
    assert.equal(field("#'###.##").type('0.007'), 0)
    for (const [file, text] of files) {
        assert.doesNotMatch(text, /[aA]mountFilter\b.*\{\s*value: 0,\s*stringValue: '0\.00'/, file)
    }
})

test('an amount says its currency: without one it is written in the currency of the site', () => {
    const alone = files.flatMap(([file, text]) => callsOf('formatCurrency', text)
        .filter((args) => args.length === 1)
        .map((args) => `${file}: formatCurrency(${args[0]})`))
    assert.deepEqual(alone, [])
    // the smallest and the largest amount of a rule are the fields that had none
    for (const [file, text] of files.filter(([, text]) => /<CurrencyFormField\b/.test(text))) {
        for (const props of text.split(/<CurrencyFormField\b/).slice(1)) assert.match(props.split('/>')[0], /\bcurrency=\{/, file)
    }
})

/** The arguments of each call of a function in a source. */
function callsOf(name, text) {
    const calls = []
    for (const { index } of text.matchAll(new RegExp(`(?<!const )\\b${name}\\(`, 'g'))) {
        const args = ['']
        for (let i = index + name.length + 1, depth = 0; depth >= 0; i++) {
            const c = text[i]
            if ('([{'.includes(c)) depth++
            if (')]}'.includes(c)) depth--
            if (depth < 0) break
            if (c === ',' && depth === 0) args.push('')
            else args[args.length - 1] += c
        }
        calls.push(args)
    }
    return calls
}
