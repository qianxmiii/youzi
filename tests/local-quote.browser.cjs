// Run with Node and Playwright (or PLAYWRIGHT_CORE pointing to playwright-core).
const { chromium } = require(process.env.PLAYWRIGHT_CORE || 'playwright');
const path = require('node:path');
const assert = require('node:assert/strict');

const repoRoot = path.resolve(__dirname, '..');
const testOrigin = 'https://youzi-quote.test';
const assets = new Set([
  '/index.html', '/config/style.js', '/data/data.js', '/data/data_basic.js',
  '/data/data_logistics.js', '/data/data_bookmarks.js', '/data/warehouse_data.js',
]);

(async () => {
  const browser = await chromium.launch({channel: process.env.BROWSER_CHANNEL || 'chrome'});
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.route('**/*', async route => {
      const url = new URL(route.request().url());
      if (url.origin !== testOrigin) return route.abort();
      if (url.pathname === '/data/data_price.js') {
        return route.fulfill({ path: path.join(__dirname, 'fixtures', 'quote-pricing.synthetic.js') });
      }
      if (assets.has(url.pathname) || /^\/(?:js|css)\/(?:[\w-]+\/)*[\w.-]+$/.test(url.pathname)) {
        return route.fulfill({ path: path.join(repoRoot, url.pathname) });
      }
      return route.fulfill({ status: 404 });
    });
    await page.goto(testOrigin + '/index.html');
    const count = await page.evaluate(async () => {
      let checks = 0;
      function check(value, description) {
        if (!value) throw Error(description);
        checks++;
      }
      const el = id => document.getElementById(id);
      const text = id => el(id).textContent.trim();
      function input(id, value) {
        const target = typeof id === 'string' ? el(id) : id;
        target.value = value;
        target.dispatchEvent(new Event('input', { bubbles: true }));
      }

      input('address', 'TEST');
      check(el('notes').value.includes('TEST') && !el('notes').value.includes('0ctns'), 'address only');
      const originalQuote = el('notes').value;
      input('quote-extra-info', '  REF-TEST  ');
      updateQuote();
      check(el('notes').value === '== REF-TEST\n' + originalQuote, 'single quote reference on its own line');
      input('quote-extra-info', ' ');
      check(el('notes').value === originalQuote, 'empty reference leaves quote unchanged');
      input('weight', 25);
      check(el('notes').value.includes('25kg') && !el('notes').value.includes('Total fee'), 'weight only, no price');
      input('cost_rmb', 12);
      check(el('notes').value.includes('Total fee') && !el('notes').value.includes('0cbm'), 'partial cargo quote');
      const originalFormat = el('quote-type').value;
      const beforeInsurance = el('notes').value;
      const totalFee = () => Number(el('notes').value.match(/Total fee: ([\d.]+)/)[1]);
      const originalTotal = totalFee();
      el('insurance-fee-checkbox').click();
      check(el('insurance-rate').value === '0.5' && el('copy-quote-button').disabled, 'insurance defaults and missing value');
      input('insured-value', '1235');
      check(text('insurance-subtotal').includes('6.18 USD'), 'insurance rounds to cents');
      check(Math.abs(totalFee() - originalTotal - 6.18) < 0.001, 'insurance counted once');
      el('include-fee-insurance').click();
      check(el('notes').value.includes('Includes: Insurance fee') && Math.abs(totalFee() - originalTotal - 6.18) < 0.001, 'insurance included once');
      el('include-fee-insurance').click();
      input('insurance-rate', '-1');
      check(!el('notes').value && el('copy-quote-button').disabled, 'invalid insurance rate');
      input('insurance-rate', '1');
      for (const option of el('quote-type').options) {
        el('quote-type').value = option.value;
        updateQuote();
        check(el('notes').value.includes(option.value.includes('RMB') ? '保险费: 12.35 RMB' : 'Insurance fee: 12.35 usd'), 'insurance ' + option.value);
      }
      el('quote-type').value = originalFormat;
      el('insurance-fee-checkbox').click();
      check(el('notes').value === beforeInsurance, 'no insurance after switching off');
      input('weight', '');
      check(el('notes').value.includes('usd/kg') && !el('notes').value.includes('Total fee'), 'unit price without cargo');
      input('address', '');
      input('cost_rmb', 0);
      check(!el('notes').value, 'clear partial quote');
      input('dimension-input', '45*45*50cm, 10.15kg, 21ctns');
      parseDimensions();
      const cell = selector => document.querySelector('#box-table .input-row ' + selector);
      check(text('total-quantity') === '21' && text('total-volume') === '2.13', 'dimension recognition');
      check(cell('td:nth-child(9)').textContent.includes('213.15'), 'raw weight');
      adjustDimensions(1);
      check(text('total-volume') === '2.27' && cell('td:nth-child(10)').textContent.includes('377.706'), 'dimension adjustment');
      const lines = '2 10 40x30x20\n3 8 50x40x30';
      check(JSON.stringify(parseExcelTsvBoxPaste(lines)) === JSON.stringify(parseExcelTsvBoxPaste(lines.replace(/ /g, '\t'))), 'space / tab');
      check(parseExcelTsvBoxPaste('箱数\t重量\t长\t宽\t高\n2\t10\t40\t30\t20')[0].width === 30, 'header / five columns');
      for (const bad of ['1.5 10 40x30x20','1 -5 40x30x20','1 10 -40x30x20','1 10 0x30x20']) {
        check(!parseExcelTsvBoxPaste(lines + '\n' + bad), 'reject partial paste ' + bad);
      }
      input('dimension-input','0*30*20cm 10kg 2ctns');
      parseDimensions();
      check(text('box-error').includes('第1行'), 'invalid dimension text');
      input('box-excel-paste', lines);
      parseExcelBoxPasteFromTextarea();
      check(text('total-weight') === '44' && text('total-volume') === '0.23', 'box totals');
      saveCalculationHistory();
      const history = JSON.parse(localStorage.calculationHistory);
      check(history[0].data.boxData.length === 2, 'history details');
      input('package-info-input','21ctns 8.3kg 2.126cbm');
      input('package-info-input','1.5ctns 10kg 1cbm');
      check(el('copy-quote-button').disabled && !el('notes').value, 'invalid package');
      input('package-info-input','21ctns 8.3kg 2.126cbm');
      input('cost_rmb', 10);
      input('profit_rmb', 2);
      check(el('notes').value.includes('9kg 2.13cbm') && el('profit_rate').value === '20%', 'quote rounding and cost rate');
      input('cost_rmb', 0);
      check(el('profit_rate').value === '—', 'zero cost');
      importData();
      check(el('weight').value === '44' && !el('package-info-input').value && text('quote-source').includes('箱规'), 'import source');
      input(cell('.weight'), -5);
      saveCalculationHistory();
      importData();
      check(text('box-error').includes('第1行') && text('total-weight') === '—', 'negative weight');
      check(JSON.parse(localStorage.calculationHistory).length === 1 && el('weight').value === '44', 'invalid import or history');
      check(el('copy-quote-button').disabled && !el('notes').value, 'stale quote');
      input(cell('.weight'),10);
      input(cell('.quantity'),0);
      check(!text('box-error') && Number(text('total-quantity')) === Number(document.querySelectorAll('.input-row .quantity')[1].value), 'zero cartons');
      input(cell('.quantity'),1.5);
      check(text('box-error').includes('非负整数'), 'decimal quantity');
      loadCalculationFromHistory(history[0].id);
      check(text('total-weight') === '44' && document.querySelectorAll('#box-table tr').length === 2,'restore valid');
      importData();
      history[0].data.boxData.shift();
      localStorage.calculationHistory = JSON.stringify(history);
      loadCalculationFromHistory(history[0].id);
      check(text('total-weight') === '24' && text('total-quantity') === '3' && text('total-volume') === '0.18', 'stale history repaired');
      check(el('copy-quote-button').disabled && text('quote-source').includes('重新导入'), 'history invalidates quote');
      input(cell('.weight'),9);
      importData();
      check(el('weight').value === '27' && !el('copy-quote-button').disabled, 'reimport');
      input('postcode','10001');
      el('t4_region').value = '华东';
      el('t4_channel').value = '美森加班';
      el('t4_channel').dispatchEvent(new Event('change'));
      check(text('t4_priceResult').includes('10001') && text('t4_priceResult').includes(el('chargeWeight').value), 'express lookup');
      check(text('t4_priceResult').includes('123.45 RMB/kg'), 'synthetic express price');
      input('delivery-method-select','Sea express');
      check(el('t4_channel').value === '普船' && text('t4_priceResult').includes('345.67 RMB/kg'), 'express channel and currency');
      check(document.querySelectorAll('#eastChinaPriceTable .highlight').length === 1 && !document.querySelector('#southChinaPriceTable .highlight'), 'region highlight');
      input('postcode','');
      check(!text('t4_priceResult').includes('10001'), 'old price gone');

      input('batch-box-spec','40*30*20cm 10KG 5CTNS');
      input('batch-address-distribution','RDU4 2CTNS | AVP1 3CTNS');
      generateBatchQuote();
      const output = () => text('batch-quote-tables-container');
      check(output().includes('0.12 cbm') && output().split('417').length >= 3, 'raw volume and ratio');
      check(!el('batch-export').disabled && getExportSummary().includes('0.12cbm'), 'export ready');
      for (const quote of [exportByAddress(), exportByChannel()]) {
        check(quote.includes('0.12cbm') && quote.includes('0.05cbm') && quote.includes('0.08cbm'), 'text export volume');
      }
      const capture = new Promise((resolve, reject) => {
        const timeout = setTimeout(() => reject(Error('missing Excel export')), 4000);
        HTMLAnchorElement.prototype.click = async function () {
          try {
            const buffer = await (await fetch(this.href)).arrayBuffer();
            clearTimeout(timeout);
            resolve(XLSX.read(buffer, { type: 'array' }).Sheets.Sheet1);
          } catch (e) { reject(e); }
        };
      });
      exportExcel();
      const sheet = await capture;
      check(sheet.F4.v === 0.12 && sheet.M2.v === 417 && sheet.M3.v === 417, 'Excel round trip');
      updateBatchQuoteCost(0,0);
      updateBatchQuoteCost(1,0);
      check(output().includes('—'), 'batch zero cost');
      input('batch-address-distribution','RDU4 2CTNS | AVP1 2CTNS');
      check(el('batch-export').disabled && !output(), 'stale batch export');
      generateBatchQuote();
      check(text('batch-feedback').includes('不匹配') && el('toastIcon').classList.contains('warning'), 'quantity mismatch');
      input('batch-box-spec','0*30*20 10KG 4CTNS');
      generateBatchQuote();
      check(text('batch-feedback').includes('长须大于') && !output(), 'zero length');
      clearBatchQuote();
      el('batch-multi-spec').click();
      input('batch-matrix-paste','重量\t长\t宽\t高\tRDU4\tAVP1\n10\t40\t30\t20\t2\t3\n8\t50\t40\t30\t1\t2');
      pasteBatchMatrix();
      generateBatchQuote();
      check(output().includes('0.30 cbm') && !el('batch-export').disabled, 'matrix total');
      const allocation = document.querySelectorAll('.batch-matrix-table tbody tr')[1].querySelectorAll('input')[4];
      input(allocation,2);
      check(output().includes('0.36 cbm'), 'auto update');
      input(allocation,1.5);
      check(!output() && el('batch-export').disabled && text('batch-matrix-status').includes('RDU4 箱数须为非负整数'), 'matrix warning');
      check(document.querySelectorAll('.batch-matrix-row-total')[1].textContent === '—', 'invalid matrix row total');

      input(allocation,1);
      generateBatchQuote();
      check(!el('batch-export').disabled, 'matrix correction');
      clearBatchQuote();
      check(!output() && el('batch-export').disabled, 'matrix reset');
      initWarehouseModal();
      const search = code => input('warehouseSearchInput',code);
      const first = () => document.querySelector('.warehouse-checkbox');
      search('RDU4'); first().click();
      search('AVP1'); check(!first().checked, 'different result at same index'); first().click();
      search('RDU4'); check(first().checked && text('warehouseSelectedCount').includes('2'), 'multi search');
      let copied;
      window.copyToClipboard = value => { copied = value; };
      copySelectedWarehouses();
      check(copied.includes('RDU4') && copied.includes('AVP1'), 'copy across searches');
      clearWarehouseSelection();
      check(!first().checked, 'clear selection');
      check(!el('vehicle-select').value && !el('pickup-fee-display').value, 'no premature vehicle');
      input('cargo-weight',1000); input('cargo-volume',7);
      check(el('vehicle-select').value && text('vehicle-feedback').includes('匹配上限'), 'vehicle recommendation');
      const pickup = el('pickup-location');
      pickup.add(new Option('missing', 'missing'));
      pickup.value = 'missing';
      updateVehicleOptions();
      check(text('vehicle-feedback').includes('未配置'), 'missing fee explanation');
      check(el('pickup-fee-display').value === '', 'missing fee cleared');
      input('cargo-volume',-1);
      check(!el('vehicle-select').value && !el('pickup-fee-display').value && !document.querySelector('#vehicle-table-body .highlight-red'), 'invalid vehicle');
      input('cargo-volume',100000);
      check(text('vehicle-select').includes('无合适'), 'oversized vehicle');

      el('quick-reply-select').selectedIndex = 1;
      insertQuickReply();
      const copy = document.querySelector('#quickReplyTab button[onclick^="copyQuickReply"]');
      check(el('english-message').value && !copy.disabled, 'reply selected');
      loadQuickReplies('物流');
      check(!el('chinese-message').value && !el('english-message').value && copy.disabled,'reply reset');
      input('quick-reply-search','AWD');
      document.querySelector('#quick-reply-dropdown .dropdown-item').click();
      check(!copy.disabled && el('english-message').value.includes('rejected'), 'search reply');
      input('quick-reply-search','abc');
      check(copy.disabled && !el('english-message').value, 'search reset');
      input('baseDate','2026-12-20');
      for (const [days, expected] of [[30,'2027年01月19日'],[0,'2026年12月20日'],[-1,'2026年12月19日'],[1.5,'整数']]) {
        input('daysInput',days);
        check(text('dateResult1').includes(expected), 'days ' + days);
      }
      input('cargo-input','21ctns 8.3kg 1cbm');
      parseCalTabCargoInfo();
      input('t_price-per-cbm',1000);
      input('t_tax-rate',10);
      check(text('tax-formula').includes('30%') && text('t_charge-weight') === '167', 'tax and charge weight');
      input('cargo-input','21ctns -8kg 1cbm');
      parseCalTabCargoInfo();
      check(text('t_tax-amount') === '—', 'negative cargo text');
      input('cargo-input','21ctns 8.3kg 1cbm');
      parseCalTabCargoInfo();
      input('t_weight',-1);
      check(text('t_tax-amount') === '—', 'invalid DDU');
      input('t_weight',726);
      calculateCostDDU();
      check(text('tax-formula').includes('2 计费方') && Number(text('t_tax-amount')) === Math.ceil(167 * 2 * .3 * cost_exchange_rate), 'tax on billing volume');
      input('dimension-input', '109*100*50cm 0kg 2ctns');
      parseDimensions();
      check(!text('box-error') && cell('.weight').value === '0' && text('total-volume') === '1.09', 'zero weight dimension input');
      input(cell('.weight'), '');
      check(text('box-error').includes('单箱实重'), 'missing weight still requires explicit zero');
      input(cell('.weight'), 0);
      check(!text('box-error') && !text('summary-desc').includes('0kg'), 'manual zero weight');
      input('box-excel-paste', '2\t0\t109\t100\t50');
      parseExcelBoxPasteFromTextarea();
      check(cell('.weight').value === '0' && parseExcelTsvBoxPaste('2 0 109x100x50')[0].weight === 0, 'zero weight Excel');
      saveCalculationHistory();
      const noWeight = JSON.parse(localStorage.calculationHistory).find(row => row.data.totalWeight === 0 && row.data.totalVolume === 1.09);
      input(cell('.weight'), 10);
      loadCalculationFromHistory(noWeight.id);
      check(cell('.weight').value === '0', 'zero weight history restored');
      importData();
      input('cost_rmb', 10);
      for (const format of ['通用-CBM', '通用-RMB-CBM']) {
        el('quote-type').value = format;
        updateQuote();
        check(el('chargeCBM').value === '1.09' && el('notes').value.includes('* 1.09cbm') && !el('notes').value.includes('0kg'), 'volume-only ' + format);
      }
      const oldQuote = { id: 'old', address: 'TEST', weight: 25, costRmb: 12, quoteType: '通用',
        deliveryMethod: el('delivery-method-select').value, country: el('country-select').value, origin: el('origin-select').value };
      window.quoteHistoryAll = [oldQuote, { ...oldQuote, id: 'new', insuredValue: 1000, insuranceRate: 0.8, includeInsurance: true }]
        .map(quoteHistoryApiRowToRecord);
      loadQuoteToForm('new');
      check(text('insurance-subtotal').includes('8.00 USD') && el('include-fee-insurance').checked, 'restore insurance from history');
      loadQuoteToForm('old');
      check(!el('insurance-fee-checkbox').checked && !el('insured-value').value && el('insurance-rate').value === '0.5', 'clear insurance for old records');
      return checks;
    });
    assert.deepEqual(errors, []);
    console.log(count + ' local page checks passed');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
