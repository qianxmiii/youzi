const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const Decimal = require('../js/common/decimal.min.js');
const source = fs.readFileSync(path.join(__dirname, '../js/logistics.js'), 'utf8');
const context = { Decimal };
vm.createContext(context);
vm.runInContext(source.slice(source.indexOf('function summarizeBatchCargo('), source.indexOf('function prepareBatchMultiSpec(')), context);
vm.runInContext(source.slice(source.indexOf('function calculate()'), source.indexOf('// 导入数据')), context);

// Independent exact integer arithmetic: dimensions and weight support two decimal places.
function expected(specs, channel) {
    const divisor = channel === 'Express' ? 5000n : 6000n;
    const minimum = channel.includes('express') ? (channel.includes('Air') ? 10n : 12n) : 0n;
    const denominator = divisor * 1000000n;
    const max = (a, b) => a > b ? a : b;
    let actual = 0n, dimensional = 0n, express = 0n;
    for (const s of specs) {
        const q = BigInt(s.quantity);
        const volume = [s.length, s.width, s.height].map(n => BigInt(Math.round(n * 100))).reduce((a, b) => a * b);
        const weight = BigInt(Math.round(s.weight * 100)) * divisor * 10000n;
        actual += max(weight, minimum * denominator) * q;
        dimensional += max(volume, minimum * denominator) * q;
        express += max(weight, volume) * q;
    }
    const numerator = channel === 'Express' ? express : max(actual, dimensional);
    return String((numerator + denominator - 1n) / denominator);
}

function calculator(specs, method) {
    const node = value => ({value: String(value ?? ''), innerText: '', textContent: '', style: {}, classList: {toggle() {}, remove() {}, replace() {}}});
    const elements = new Map();
    const get = id => { if (!elements.has(id)) elements.set(id, node()); return elements.get(id); };
    get('delivery-method').value = method;
    const rows = specs.map(s => {
        const fields = new Map(Object.entries(s).map(([key, value]) => ['.' + key, node(value)]));
        return {classList: {remove() {}}, querySelector(selector) { if (!fields.has(selector)) fields.set(selector, node()); return fields.get(selector); }};
    });
    Object.assign(context, {
        document: {querySelectorAll: () => rows, getElementById: get}, boxRules: {},
        showDeliveryMethodHint() {}, applyDimensionCellWarnings() {}, applyQuantityCellWarnings() {}, applySingleWeightCellWarnings() {},
        bootstrap: {Collapse: class {show() {} hide() {}}}, setTimeout() {},
    });
    context.calculate();
    return get('billing-weight').innerText;
}

const channels = [['Sea express', '海派'], ['Air express', '空派'], ['Sea truck', '卡派'], ['Express', '快递5000']];
const box = (weight, length, width, height, quantity = 1) => ({weight, length, width, height, quantity});
const cases = [
    ['reported 67 cartons', [box(19, 53, 42, 54, 67)]],
    ['mixed dense and bulky', [box(20, 60, 30, 50), box(15, 60, 40, 50)]],
    ['below both minimums', [box(8, 30, 30, 30, 5)]],
    ['exact 12kg', [box(12, 40, 30, 60, 7)]],
    ['exact 10kg', [box(10, 40, 30, 50, 7)]],
    ['just below 12kg', [box(11.99, 10, 10, 10, 9)]],
    ['just above 12kg', [box(12.01, 10, 10, 10, 9)]],
    ['fractional actual weight', [box(19.99, 20, 20, 20, 67)]],
    ['decimal dimensions', [box(4.23, 42.25, 31.12, 17.75, 37)]],
    ['exact integer after repeating division', [box(0.01, 10, 10, 10, 18)]],
    ['same cargo split into rows', Array.from({length: 18}, () => box(0.01, 10, 10, 10))],
    ['zero allocation', [box(19, 53, 42, 54, 0)]],
    ['empty shipment', []],
];
let seed = 123456;
const random = n => { seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0; return seed % n; };
for (let i = 0; i < 250; i++) {
    cases.push([`generated ${i}`, Array.from({length: 1 + random(6)}, () => box((1 + random(8000)) / 100, (1 + random(10000)) / 100, (1 + random(10000)) / 100, (1 + random(10000)) / 100, random(100)))]);
}
const failures = [];
for (const [name, specs] of cases) for (const [channel, method] of channels) {
    const want = expected(specs, channel);
    const batch = context.summarizeBatchCargo(specs, channel).chargeWeight.toString();
    const upper = calculator(specs, method);
    if (batch !== want || upper !== want) failures.push({name, channel, expected: want, batch, calculator: upper});
}
assert.equal(failures.length, 0, JSON.stringify(failures, null, 2));
console.log(`${cases.length} scenarios × ${channels.length} methods: ${cases.length * channels.length * 2} independent batch/calculator checks passed`);
