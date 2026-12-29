/**
 * logistics.js 物流相关功能
 */

// 新增常量 exchange_rate
const exchange_rate = 6.6; //美元汇率
const cost_exchange_rate = 6.7; //美元汇率
let valid_date = ''; //报价有效日期
const LINE_BREAK = '\n';
let addFee = new Decimal(0); //其他费用
const receiver = "Dear";

// 引入 data.js 中的数组
const {deliveryMethodsByCountry, quickReplies} = window.data;

// 页面加载时初始化
window.onload = function () {

    // 获取下一个星期五的日期
    valid_date = getNextFriday();
    // valid_date = "03/19";

    init(); // 初始化
    eventListener();
};

/**
 * 初始化
 */
function init() {

    // 初始化派送方式
    updateDeliveryMethods();
    // 渲染价格表格
    renderPriceTable();
    // 初始化时渲染标签按钮
    renderTagButtons();
    // 初始化
    initQuickReplyCategories();
    // 初始化车型查询 Tab
    initVehicleTab();
    // 初始化Tab 常用地址簿
    initAddressBook();
    // 初始化产品选择下拉框
    initProductSelect();
    // 初始化分泡比例控制
    initVolumeRatioControl();
}


/**
 * 监听输入
 */
function eventListener() {
    // t4_channel 的 change 由 tab.js initT4ChannelSelect 绑定

    // 监听备注框 Ctrl+C 复制触发保存报价历史
    const notesEl = document.getElementById('notes');
    if (notesEl) {
        notesEl.addEventListener('keydown', function(e) {
            const isCtrlC = (e.ctrlKey || e.metaKey) && (e.key === 'c' || e.key === 'C' || e.keyCode === 67);
            if (isCtrlC) {
                setTimeout(() => {
                    if (typeof saveQuoteHistory === 'function') {
                        saveQuoteHistory();
                    }
                }, 0);
            }
        });
    }
}


/** 箱规尺寸单元格：有输入才判断；空则清除样式；0 零值警告；≥62 超长警告 */
function applyDimensionCellWarnings(cell, valueDecimal) {
    if ((cell.value || '').trim() === '') {
        cell.classList.remove('zero-value-warning', 'special-size-warning');
        return;
    }
    if (valueDecimal.equals(0)) {
        cell.classList.add('zero-value-warning');
        cell.classList.remove('special-size-warning');
        return;
    }
    cell.classList.remove('zero-value-warning');
    if (valueDecimal.greaterThanOrEqualTo(62)) {
        cell.classList.add('special-size-warning');
    } else {
        cell.classList.remove('special-size-warning');
    }
}

/** 箱数单元格：有输入才判断零值警告 */
function applyQuantityCellWarnings(cell, valueDecimal) {
    if ((cell.value || '').trim() === '') {
        cell.classList.remove('zero-value-warning');
        return;
    }
    cell.classList.toggle('zero-value-warning', valueDecimal.equals(0));
}

/** 单箱实重：有输入才判断（≥22kg 红；<12kg 蓝） */
function applySingleWeightCellWarnings(cell, valueDecimal) {
    if ((cell.value || '').trim() === '') {
        cell.classList.remove('single-weight-warning', 'single-weight-low');
        return;
    }
    if (valueDecimal.greaterThanOrEqualTo(22)) {
        cell.classList.add('single-weight-warning');
        cell.classList.remove('single-weight-low');
    } else if (valueDecimal.lessThan(12)) {
        cell.classList.remove('single-weight-warning');
        cell.classList.add('single-weight-low');
    } else {
        cell.classList.remove('single-weight-warning', 'single-weight-low');
    }
}

// 计算箱规
let historyTimer;
let importedBoxes = null;
let quoteSource = '';
let importStale = false;
let recognitionError = '';

function validateBoxes(rows) {
    const labels = {length:'长', width:'宽', height:'高', weight:'单箱实重', quantity:'箱数'};
    const keys = Object.keys(labels);
    const errors = [], boxes = [];
    rows.forEach((row, index) => {
        const cells = keys.map(key => row.querySelector('.' + key));
        const active = cells.some(cell => cell.value !== '' || cell.validity?.badInput);
        const box = {};
        cells.forEach((cell, i) => {
            const key = keys[i];
            const value = Number(cell.value);
            const invalid = active && (cell.value === '' || !Number.isFinite(value) ||
                (key === 'quantity' ? value < 0 || !Number.isSafeInteger(value) :
                    key === 'weight' ? value < 0 : value <= 0));
            cell.classList.toggle('is-invalid', invalid);
            if (invalid) errors.push('第' + (index + 1) + '行' + labels[key] +
                (key === 'quantity' ? '须为非负整数' : key === 'weight' ? '须为非负数，未知可填 0' : '须大于 0'));
            box[key] = value;
        });
        if (active) boxes.push(box);
    });
    return {boxes, error: errors.join('；')};
}

function calculate() {
    let rows = document.querySelectorAll('.input-row');
    clearTimeout(historyTimer);
    const {boxes, error} = validateBoxes(rows);
    document.getElementById('box-error').textContent = error;
    if (importedBoxes !== null && (error || importedBoxes !== JSON.stringify(boxes))) {
        importStale = true;
        updateQuote();
    }
    if (error || !boxes.length) {
        rows.forEach(row => row.querySelectorAll('.result-cell').forEach(cell => cell.textContent = '—'));
        for (const key of ['total-volume','total-weight','total-quantity','total-dimension-weight',
            'billing-weight','volume-ratio','summary-chargeweight','summary-size','summary-desc']) {
            document.getElementById(key).textContent = error ? '—' : '0';
        }
        document.getElementById('warningsToggle').style.display = 'none';
        document.getElementById('box-warnings').value = '';
        return false;
    }
    let totalQuantity = new Decimal(0);
    let totalVolume = new Decimal(0);
    let totalWeight = new Decimal(0);
    let totalBoxVolume = new Decimal(0);
    let billingActualWeight = new Decimal(0);
    let billingBoxVolume = new Decimal(0);
    let expressBillingVolume = new Decimal(0);
    let deliveryMethod = document.getElementById("delivery-method").value;
    const volumeRatio = deliveryMethod === '快递5000' ? 5000 : 6000;
    let calCountry = document.getElementById("cal-country").value;
    let calChannel = document.getElementById("cal-channel").value;
    
    // 显示派送方式提示信息
    showDeliveryMethodHint(deliveryMethod);
    const rules = boxRules[calCountry]?.[calChannel]; // 获取当前国家和渠道的规则
    let warnings = [];
    let sizeinfo ='';

    rows.forEach((row, index) => {
        let length = new Decimal(row.querySelector('.length').value || 0);
        let width = new Decimal(row.querySelector('.width').value || 0);
        let height = new Decimal(row.querySelector('.height').value || 0);
        let weight = new Decimal(row.querySelector('.weight').value || 0);
        let quantity = new Decimal(row.querySelector('.quantity').value || 0);

        if (quantity.gt(0)) sizeinfo += `\n${weight.gt(0) ? weight + 'kg ' : ''}${length}*${width}*${height}cm ${quantity}${new Decimal(weight).greaterThanOrEqualTo(50) ? '托' : '箱'}`;
        // 计算体积 (cbm)
        const singleBoxVolume = length.mul(width).mul(height);
        const rowBoxVolume = singleBoxVolume.mul(quantity);
        let volume = rowBoxVolume.dividedBy(1000000);
        volume = volume.mul(100).ceil().div(100); // 保留两位小数并向上取整

        // 计算单箱材积 (kg)
        const singleDimensionWeight = singleBoxVolume.div(volumeRatio);

        // 计算实重 (kg)
        const rowWeight = weight.mul(quantity);

        // 计算材积重 (kg) —— 与派送方式联动（快递5000 使用 5000，否则使用 6000）
        const dimensionWeight = rowBoxVolume.div(volumeRatio);

        // 检查派送方式为"快递派"时，调整实重和材积重
        const minWeight = deliveryMethod === '海派' ? 12 : deliveryMethod === '空派' ? 10 : 0;
        const hasCargo = weight.greaterThan(0) || singleDimensionWeight.greaterThan(0);
        const singleBillingWeight = hasCargo
            ? Decimal.max(weight, singleDimensionWeight, minWeight)
            : new Decimal(0);
        // 只对海派/空派补足单箱最低重量，再按整票实重与材积重取大。
        // 原始实重、材积重不变，保底只作用于计费比较口径。
        const seaNeedsMinimum = weight.lt(12) && singleBoxVolume.lt(12 * volumeRatio);
        const minimumPerBox = hasCargo && (deliveryMethod !== '海派' || seaNeedsMinimum) ? minWeight : 0;
        billingActualWeight = billingActualWeight.add(Decimal.max(weight, minimumPerBox).mul(quantity));
        // 海派仅实重补底，材积按整票实际体积计算。
        billingBoxVolume = billingBoxVolume.add(Decimal.max(singleBoxVolume, deliveryMethod === '空派' ? volumeRatio * minimumPerBox : 0).mul(quantity));
        expressBillingVolume = expressBillingVolume.add(Decimal.max(rowWeight.mul(volumeRatio), rowBoxVolume));
        row.querySelector('.single-billing-weight').textContent = `${singleBillingWeight.toDecimalPlaces(3)} kg`;


        // 计算周长 (cm)
        let sides = [length, width, height].sort((a, b) => a.minus(b).toNumber()); // 排序：从小到大
        let perimeter = sides[0].add(sides[1]).mul(2).add(sides[2]);

        // 更新单行数据
        row.querySelector('.result-cell:nth-child(7)').innerText = `${volume} cbm`;
        row.querySelector('.result-cell:nth-child(8)').innerText = `${singleDimensionWeight.toDecimalPlaces(3)} kg`;
        row.querySelector('.result-cell:nth-child(9)').innerText = `${rowWeight} kg`;
        row.querySelector('.result-cell:nth-child(10)').innerText = `${dimensionWeight.toDecimalPlaces(3)} kg`;
        row.querySelector('.result-cell:nth-child(11)').innerText = `${perimeter} cm`;

        let singleDimensionWeightCell = row.querySelector('.result-cell:nth-child(8)');
        singleDimensionWeightCell.classList.toggle('highlight-red', singleDimensionWeight.greaterThanOrEqualTo(25)); // 材积大于25kg就提示

        // 高亮显示周长
        let perimeterCell = row.querySelector('.result-cell:nth-child(11)');
        perimeterCell.classList.toggle('highlight-red', perimeter.greaterThanOrEqualTo(260));

        // 移除之前的整行样式
        row.classList.remove('special-size-warning');

        let lengthCell = row.querySelector('.length');
        let widthCell = row.querySelector('.width');
        let heightCell = row.querySelector('.height');
        let weightCell = row.querySelector('.weight');
        let quantityCell = row.querySelector('.quantity');

        applyDimensionCellWarnings(lengthCell, length);
        applyDimensionCellWarnings(widthCell, width);
        applyDimensionCellWarnings(heightCell, height);
        applyQuantityCellWarnings(quantityCell, quantity);
        applySingleWeightCellWarnings(weightCell, weight);

        // 累加总计
        totalQuantity = totalQuantity.add(quantity);
        totalVolume = totalVolume.add(volume);
        totalWeight = totalWeight.add(rowWeight);
        totalBoxVolume = totalBoxVolume.add(rowBoxVolume);

        // 检查规则
        if (rules && quantity.gt(0)) {
            let isOver = false;
            let warningStr = `第 ${index + 1} 行：${quantity} 箱，`;
            if (weight.greaterThan(rules.maxWeight)) {
                warningStr += `单件实重 ${weight} kg (> ${rules.maxWeight} kg),`;
                isOver = true;
            }
            if (sides[2].greaterThan(rules.maxLength)) {
                warningStr += `最长边 ${sides[2]} cm (> ${rules.maxLength} cm), `;
                isOver = true;
            }
            if (sides[1].greaterThan(rules.maxSecondLength)) {
                warningStr += `第二长边 ${sides[1]} cm (> ${rules.maxSecondLength} cm), `;
                isOver = true;
            }
            if (perimeter.greaterThan(rules.maxPerimeter)) {
                warningStr += `围长 ${perimeter} cm (> ${rules.maxPerimeter} cm),`;
                isOver = true;
            }
            if (rules.maxDimensionWeight && singleDimensionWeight > rules.maxDimensionWeight) {
                warningStr += `单箱材积 ${singleDimensionWeight} kg (> ${rules.maxDimensionWeight} kg),`;
                isOver = true;
            }

            if (isOver) warnings.push(warningStr);
        }
        
    });

    totalVolume = totalVolume.mul(100).ceil().div(100);// 向上取整保留两位小数
    totalWeight = totalWeight.ceil(); // 向上取整
    const totalDimensionWeight = totalBoxVolume.div(volumeRatio).ceil();

    // 更新总计数据
    document.getElementById('total-volume').innerText = totalVolume.toString(); 
    document.getElementById('total-weight').innerText = totalWeight.toString(); 
    document.getElementById('total-quantity').innerText = totalQuantity.toString();
    document.getElementById('total-dimension-weight').innerText = totalDimensionWeight.toString(); // 向上取整

    // 计算计费重
    const billingWeight = (deliveryMethod === '快递5000'
        ? expressBillingVolume
        : Decimal.max(billingActualWeight.mul(volumeRatio), billingBoxVolume)).div(volumeRatio).ceil();
    document.getElementById('billing-weight').innerText = billingWeight.toString();

    // 计算泡比
    if (!totalWeight.equals(0) && !totalVolume.equals(0)) {
        let volumeRatio = totalWeight.dividedBy(totalVolume);
        document.getElementById('volume-ratio').innerText = volumeRatio.toFixed(0);
    } else {
        document.getElementById('volume-ratio').innerText = '0';
    }

     // 更新汇总信息
     document.getElementById('summary-size').textContent = sizeinfo.trim();
     document.getElementById('summary-chargeweight').innerText = billingWeight;
     
     // 计算单箱实重，判断是否使用托（pallets）单位
     let singleWeight = 0;
     let quantityUnit = 'ctns';
     if (totalQuantity.greaterThan(0)) {
         singleWeight = totalWeight.dividedBy(totalQuantity).toNumber();
         if (singleWeight >= 50) {
             quantityUnit = 'pallets';
         } else {
             if (totalQuantity.equals(1)) {
                 quantityUnit = 'ctn';
             }
         }
     }
     document.getElementById('summary-desc').textContent = `${totalQuantity}${quantityUnit} ${totalWeight.gt(0) ? totalWeight + 'kg ' : ''}${totalVolume}cbm`;

    // 获取DOM元素
    const warningsTextarea = document.getElementById('box-warnings');
    const warningsToggle = document.getElementById('warningsToggle');
    const warningCount = document.getElementById('warningCount');
    const warningsCollapse = new bootstrap.Collapse('#warningsCollapse', {
        toggle: false
    });

    if (warnings.length > 0) {
        // 有警告的情况
        warningsTextarea.value = warnings.join('\n');
        warningsTextarea.classList.replace('no-warnings', 'has-warnings');

        // 显示警告按钮并更新计数
        warningsToggle.style.display = 'inline-block';
        warningCount.textContent = warnings.length;

        // 自动展开警告框
        warningsCollapse.show();

        // 添加动画效果
        warningsTextarea.style.animation = 'shake 0.5s';
        setTimeout(() => {
            warningsTextarea.style.animation = '';
        }, 500);
    } else {
        // 无警告的情况
        warningsTextarea.value = '✓ 所有箱规符合要求';
        warningsTextarea.classList.replace('has-warnings', 'no-warnings');

        // 隐藏警告按钮
        warningsToggle.style.display = 'none';

        // 自动收起警告框
        warningsCollapse.hide();
    }
    
    // 自动保存计算历史（延迟3秒保存，避免频繁保存）
    historyTimer = setTimeout(() => {
        if (typeof saveCalculationHistory === 'function') {
            saveCalculationHistory();
        }
    }, 3000);
    return true;
}

// 导入数据
function importData() {
    if (!calculate()) {
        showToast(document.getElementById('box-error').textContent || '请先填写箱规', 'warning');
        return;
    }
    setQuoteSource('来自箱规表');
    importedBoxes = JSON.stringify(validateBoxes(document.querySelectorAll('.input-row')).boxes);

    let totalQuantity = parseInt(document.getElementById('total-quantity').innerText) || 0; //箱数
    let totalWeight = parseFloat(document.getElementById('total-weight').innerText) || 0; //实重
    let totalVolume = parseFloat(document.getElementById('total-volume').innerText) || 0; //体积
    document.getElementById('quantity').value = totalQuantity;
    document.getElementById('weight').value = totalWeight;
    document.getElementById('volume').value = totalVolume;

    updateQuote();

    // 显示成功提示
    showToast('数据导入成功', 'success');

    // 获取图标元素
    const importIcon = document.getElementById('import-icon');

    // 改变图标为 bi-send-check
    importIcon.classList.remove('bi-send');
    importIcon.classList.add('bi-send-check');

    // 2 秒后恢复图标为 bi-send
    setTimeout(() => {
        importIcon.classList.remove('bi-send-check');
        importIcon.classList.add('bi-send');
    }, 2000);
}

// 显示报价
function setQuoteSource(source) {
    importedBoxes = null;
    quoteSource = source;
    importStale = false;
    recognitionError = '';
    if (source !== '来自报价识别') document.getElementById('package-info-input').value = '';
}

function readInsuranceFee() {
    if (!document.getElementById('insurance-fee-checkbox').checked) return {};
    const value = document.getElementById('insured-value');
    const rate = document.getElementById('insurance-rate');
    if (!value.value || !value.validity.valid || value.valueAsNumber <= 0) return { error: '请输入大于 0 的货值' };
    if (!rate.value || !rate.validity.valid) return { error: '保险费率须为 0 至 100%' };
    const amount = new Decimal(value.value).mul(rate.value).div(100).toDecimalPlaces(2, Decimal.ROUND_HALF_UP);
    return { amount };
}

function quoteError(insurance = readInsuranceFee()) {
    if (insurance.error) return insurance.error;
    if (recognitionError) return recognitionError;
    if (importStale) return '箱规已变更，请重新导入';
    for (const [id, label] of [['quantity','箱数'], ['weight','实重'], ['volume','体积']]) {
        const input = document.getElementById(id);
        const n = Number(input.value);
        if (input.validity.badInput || !Number.isFinite(n) || n < 0) return label + '须为非负数';
        if (id === 'quantity' && !Number.isSafeInteger(n)) return '箱数须为整数';
    }
    const hasInput = ['address', 'postcode'].some(id => document.getElementById(id).value.trim()) ||
        ['quantity', 'weight', 'volume', 'cost_rmb', 'profit_rmb'].some(id => Number(document.getElementById(id).value) !== 0);
    if (!hasInput) return '请先填写报价信息';
    return '';
}

function updateQuote() {
    const weightWarning = document.getElementById('express-weight-warning');
    weightWarning.hidden = true;
    const insurance = readInsuranceFee();
    const insuranceEnabled = document.getElementById('insurance-fee-checkbox').checked;
    document.getElementById('insurance-fields').style.display = insuranceEnabled ? 'flex' : 'none';
    const insuranceCurrency = document.getElementById('quote-type').value.includes('RMB') ? 'RMB' : 'USD';
    document.getElementById('insurance-currency').textContent = insuranceCurrency;
    document.getElementById('insurance-subtotal').textContent = insurance.amount
        ? `保险费 = ${insurance.amount.toFixed(2)} ${insuranceCurrency}` : insurance.error || '';
    const error = quoteError(insurance);
    const hint = document.getElementById('quote-source');
    hint.textContent = error && quoteSource ? error : quoteSource;
    hint.className = error ? 'text-danger' : 'text-muted';
    document.getElementById('copy-quote-button').disabled = !!error;
    if (error) {
        for (const key of ['notes','chargeWeight','chargeCBM','volumeRatio','dimensionWeight',
            'price_rmb','price_usd','total_profit_rmb','total_price_usd','total_price_rmb','unit_price','total_unit_price','profit_rate']) {
            const output = document.getElementById(key);
            if (output) output.value = '';
        }
        if (typeof clearHighlightedCells === 'function') clearHighlightedCells();
        document.getElementById('profit_rate').value = '—';
        document.getElementById('t4_priceResult').textContent = '单价：请先完成单地址报价输入';
        return;
    }
    if (typeof applySurchargeFeeDefaults === 'function') applySurchargeFeeDefaults();

    // 更新附加费输入展示与小计。
    for (const key of ["overlength", "oversize", "overweight"]) {
        const fee = new Decimal(document.getElementById(`${key}-input`).value || 0);
        const quantity = new Decimal(document.getElementById(`${key}-quantity`).value || 0);
        document.getElementById(`${key}-subtotal`).textContent = `= ${fee.mul(quantity).toFixed(2)} RMB`;
        document.getElementById(`${key}-subtotal`).classList.toggle("is-zero", fee.mul(quantity).isZero());
    }
    // 获取用户输入
    let data = getInputData();

    let dimensionWeight = new Decimal(0); //材积重 (kg)
    let chargeWeight = new Decimal(0); //计费重 (kg)
    let priceRmb = new Decimal(0); //计算报价RMB
    let priceUsd = new Decimal(0); //计算报价USD
    let totalProfitRmb = new Decimal(0); // 总利润RMB
    let totalPriceUsd = new Decimal(0); // 总报价USD
    let totalPriceRMB = new Decimal(0); // 总利润USD
    let unitPriceRMB = new Decimal(0); // 报价单价RMB
    let pickupFeeRMB = new Decimal(0); // 提货费RMB
    let pickupFeeUSD = new Decimal(0); // 提货费USD
    let deliveryFeeRMB = 0; // 派送费 RMB 输入
    let deliveryFeeUSD = 0; // 派送费 USD 输入
    
    let MOQ = '';
    let notes = ""; // 备注

    // 获取提货费
    let pickupFeeCheck = document.getElementById("pickup-fee-checkbox").checked;
    pickupFeeRMB = pickupFeeCheck ? parseFloat(document.getElementById("pickup-fee").value) || 0 : 0;
    pickupFeeUSD = pickupFeeCheck ? parseFloat(document.getElementById("pickup-fee-USD").value) || 0 : 0;
    pickUpFee = new Decimal(pickupFeeRMB).dividedBy(exchange_rate).add(pickupFeeUSD).toFixed(0);

    // 与提货费一致，两种币种可同时录入并合并换算。
    let deliveryFeeCheck = document.getElementById("delivery-fee-checkbox")?.checked || false;
    deliveryFeeRMB = deliveryFeeCheck ? parseFloat(document.getElementById("delivery-fee").value) || 0 : 0;
    deliveryFeeUSD = deliveryFeeCheck ? parseFloat(document.getElementById("delivery-fee-USD").value) || 0 : 0;
    // 计入总费用时仍折算：英文总费用用 USD，中文总费用 / 综合单价用 RMB
    const deliveryFee = new Decimal(deliveryFeeRMB).dividedBy(exchange_rate).add(deliveryFeeUSD).toDecimalPlaces(0, Decimal.ROUND_HALF_UP);
    const deliveryFeeRmbTotal = new Decimal(deliveryFeeRMB).add(new Decimal(deliveryFeeUSD).mul(exchange_rate));
    const deliveryFeeTip = formatDeliveryFeeTip(deliveryFeeRMB, deliveryFeeUSD);
    const customsFeeIsUSD = !data.quoteType.includes("RMB");
    const clearanceSupported = data.country === "欧洲" || data.country === "英国";
    const clearanceCheckbox = document.getElementById("clearance-fee-checkbox");
    clearanceCheckbox.disabled = !clearanceSupported;
    const clearanceRequested = clearanceSupported && (clearanceCheckbox.checked || data.isDDU);
    const clearanceAmount = data.country === "欧洲" ? (customsFeeIsUSD ? 62 : 400) : (customsFeeIsUSD ? 48 : 350);
    document.getElementById("clearance-fee-amount").textContent = clearanceSupported ? `${clearanceAmount} ${customsFeeIsUSD ? "USD" : "RMB"}` : "仅欧洲 / 英国";

    const customsFeeAmount = document.getElementById("customs-fee-amount");
    if (customsFeeAmount) customsFeeAmount.textContent = customsFeeIsUSD ? "54 USD" : "350 RMB";
    const customsFeeChecked = document.getElementById("customs-fee-checkbox")?.checked || false;
    const customsFeeUSD = new Decimal(customsFeeChecked ? 54 : 0);
    const customsFeeRMB = new Decimal(customsFeeChecked ? 350 : 0);

    // 计算材积重 (kg) 使用公式：体积 * 1000000 / 6000
    if (data.totalVolume.greaterThan(0)) {
        dimensionWeight = Math.ceil(data.totalVolume.mul(1000000).dividedBy(6000));
        document.getElementById('dimensionWeight').value = dimensionWeight;
    } else {
        dimensionWeight = 0;
        document.getElementById('dimensionWeight').value = 0;
    }

    // 计算计费重 (kg)：取总实重与材积重的较大者
    chargeWeight = Decimal.max(data.totalWeight, dimensionWeight);
    
    // 分泡计算
    const volumeRatioSelect = document.getElementById("volume-ratio-select");
    if (volumeRatioSelect && volumeRatioSelect.value) {
        const volumeRatio = parseFloat(volumeRatioSelect.value) / 100; // 转换为小数
        const actualWeight = new Decimal(data.totalWeight);
        const volumeWeight = new Decimal(dimensionWeight);
        
        // 应用分泡公式：实重 + (泡重 - 实重) × (1 - 分泡比例)
        if (volumeWeight.greaterThan(actualWeight)) {
            const volumeDifference = volumeWeight.minus(actualWeight);
            const discountFactor = new Decimal(1).minus(volumeRatio);
            const discountedVolume = volumeDifference.mul(discountFactor);
            chargeWeight = actualWeight.plus(discountedVolume).ceil(); // 向上取整
        }
    }
    
    if (data.channel.includes('express')) {
        let moqWeight = 0;
        let moqUnit = 0;
        if (data.channel == 'Air express') {
            moqWeight = data.totalQuantity.mul(10);
            moqUnit = 10;
        } else {
            moqWeight = data.totalQuantity.mul(12);
            moqUnit = 12;
        }
        if (chargeWeight.lessThan(moqWeight)) {
            chargeWeight = moqWeight;
            MOQ = 'MOQ each box is '+ moqUnit + 'kg';
        }
    }

    // 如果有MOQ，以录入的MOQ计费重为准
    const moqInput = document.getElementById('moq-input');
    const moqValue = new Decimal(moqInput.value || 21); // 默认值为 21kg
    if (data.isMOQ) {
        if (chargeWeight.lessThan(moqValue)) {
            chargeWeight = moqValue;
        }
    }

    document.getElementById('chargeWeight').value = chargeWeight;
    if (/express$/i.test(data.channel.trim()) && data.totalQuantity.gt(0) &&
        chargeWeight.gt(data.totalQuantity.mul(22))) {
        const average = chargeWeight.div(data.totalQuantity).toDecimalPlaces(2);
        const detail = average.gt(22) ? ` ${average} kg，` : '已';
        weightWarning.textContent = `快递派单箱平均计费重${detail}超过 22 kg，请核对箱重。`;
        weightWarning.hidden = false;
    }

    // 计算计费重 (CBM)：取总实重与材积重的较大者
    const chargeCBM = Decimal.max(data.totalWeight.dividedBy(363), data.totalVolume).toDecimalPlaces(2, Decimal.ROUND_UP);
    document.getElementById('chargeCBM').value = chargeCBM;

    // 计算泡比
    let volumeRatio = new Decimal(0);
    if (!data.totalWeight.equals(0) && !data.totalVolume.equals(0)) {
        volumeRatio = data.totalWeight.dividedBy(data.totalVolume);
        document.getElementById('volumeRatio').value = volumeRatio.toFixed(0);
    } else {
        volumeRatio = new Decimal(0);
        document.getElementById('volumeRatio').value = 0;
    }
    
    // 更新分泡比例显示
    if (typeof toggleVolumeRatioVisibility === 'function') {
        toggleVolumeRatioVisibility();
    }

    // 泡比颜色设置和tooltip
    let volumeRatioInput = document.getElementById('volumeRatio');
    if (volumeRatio.greaterThanOrEqualTo(200)) { // 大于等于200时字体为绿色
        volumeRatioInput.style.color = 'green';
        
        // 从配置中获取tooltip内容
        const billingWeight = new Decimal(document.getElementById('chargeWeight').value || 0);
        const tooltipContent = getCarrierDiscountTooltip(volumeRatio, billingWeight);
        volumeRatioInput.setAttribute('data-bs-toggle', 'tooltip');
        volumeRatioInput.setAttribute('data-bs-placement', 'top');
        volumeRatioInput.setAttribute('data-bs-title', tooltipContent);
        volumeRatioInput.setAttribute('title', tooltipContent);
        
        // 初始化或更新tooltip
        const existingTooltip = bootstrap.Tooltip.getInstance(volumeRatioInput);
        if (existingTooltip) {
            existingTooltip.dispose();
        }
        new bootstrap.Tooltip(volumeRatioInput, {
            html: true,
            placement: 'top'
        });
    } else if (volumeRatio.lessThan(167)) { // 小于167时字体为蓝色
        volumeRatioInput.style.color = 'blue';
        // 移除tooltip
        volumeRatioInput.removeAttribute('data-bs-toggle');
        volumeRatioInput.removeAttribute('data-bs-placement');
        volumeRatioInput.removeAttribute('data-bs-title');
        volumeRatioInput.removeAttribute('title');
        const existingTooltip = bootstrap.Tooltip.getInstance(volumeRatioInput);
        if (existingTooltip) {
            existingTooltip.dispose();
        }
    } else {
        volumeRatioInput.style.color = ''; // 恢复默认颜色
        // 移除tooltip
        volumeRatioInput.removeAttribute('data-bs-toggle');
        volumeRatioInput.removeAttribute('data-bs-placement');
        volumeRatioInput.removeAttribute('data-bs-title');
        volumeRatioInput.removeAttribute('title');
        const existingTooltip = bootstrap.Tooltip.getInstance(volumeRatioInput);
        if (existingTooltip) {
            existingTooltip.dispose();
        }
    }


    if (data.isUSD){ //如果输入成本是美元，先转换成RMB
        data.costRmb = data.costRmb.mul(exchange_rate);
    }
    // 计算报价 (RMB) = 成本 (RMB) + 利润 (RMB)
    priceRmb = data.costRmb.add(data.profitRmb);
    document.getElementById("price_rmb").value = priceRmb.toFixed(2);
    
    // 计算报价 (USD) = 报价 (RMB) / exchange_rate
    priceUsd = new Decimal(0);
    if (data.quoteType.includes("CBM")) {
        priceUsd = priceRmb.dividedBy(exchange_rate).toFixed(0);
    } else {
        priceUsd = priceRmb.dividedBy(exchange_rate).toFixed(2); // 保留两位小数
    }
    document.getElementById("price_usd").value = priceUsd;

    // 成本利润率 = 利润 / 成本
    let profitRateInput = document.getElementById('profit_rate');
    profitRateInput.value = '—';
    profitRateInput.style.color = '';
    if (!data.costRmb.equals(0)) {
        let profitRate = data.profitRmb.dividedBy(data.costRmb);
        profitRateInput.value = profitRate.mul(100).ceil().toString() + "%"; // 显示为百分比

        if (profitRate.equals(0)) {
            profitRateInput.style.color = '';
        } else if (profitRate.lessThan(0.15)) {
            profitRateInput.style.color = '#ea4335';
        } else if (profitRate.lessThan(0.20)) {
            profitRateInput.style.color = '#fbbc05';
        } else if (profitRate.lessThan(0.25)) {
            profitRateInput.style.color = '#4285f4';
        } else {
            profitRateInput.style.color = '#34a853';
        }
    }
    
    // 计算总利润 (RMB) = 计费重 * 利润 (RMB)
    totalProfitRmb = new Decimal(0);
    if (data.quoteType.includes("CBM")) {
        totalProfitRmb = chargeCBM.mul(data.profitRmb);
    } else {
        totalProfitRmb = chargeWeight.mul(data.profitRmb);
    }
    document.getElementById("total_profit_rmb").value = totalProfitRmb; // 保留两位小数

    // 更新利率的 Tooltip
    updateProfitRateTooltip(totalProfitRmb);

    // 计算总报价 (USD)
    totalPriceUsd = new Decimal(0);
    if (data.quoteType.includes("CBM")) {
        totalPriceUsd = new Decimal(priceUsd).mul(chargeCBM);
    } else {
        totalPriceUsd = new Decimal(priceUsd).mul(chargeWeight);
    }
    document.getElementById("total_price_usd").value = totalPriceUsd;

    // 计算总报价 (RMB) = 总报价 (RMB) / exchange_rate
    totalPriceRMB = new Decimal(0);
    if (data.quoteType.includes("CBM")) {
        totalPriceRMB = new Decimal(priceRmb).mul(chargeCBM);
    } else {
        totalPriceRMB = new Decimal(priceRmb).mul(chargeWeight);
    }
    document.getElementById("total_price_rmb").value = totalPriceRMB.toFixed(2);

    // 计算单价(RMB) = 总报价 (RMB) / 计费重
    unitPriceRMB = chargeWeight !=0 ? totalPriceRMB.dividedBy(chargeWeight) : new Decimal(priceRmb);
    document.getElementById("unit_price").value = unitPriceRMB.toFixed(2);

    // 计算单箱实重，判断是否使用托（pallets）单位
    let singleWeight = 0;
    if (data.totalQuantity.greaterThan(0)) {
        singleWeight = data.totalWeight.dividedBy(data.totalQuantity).toNumber();
    }
    
    let unit = 'ctns ';
    let unitCN = '箱'; // 中文单位
    if (singleWeight >= 50) {
        // 单箱实重大于50KG，使用托（pallets）单位
        unit = 'pallets ';
        unitCN = '托';
    } else {
        // 单箱实重小于等于50KG，使用箱（ctn/ctns）单位
        if (data.totalQuantity <= 1) unit = 'ctn ';
    }

    addFee = new Decimal(0); //每次初始化
    const clearanceFeeTip = clearanceRequested ? getDDUFee(data.country, customsFeeIsUSD ? 1 : 0) : "";
    // 根据选择的备注格式动态生成备注内容
    if (data.quoteType === "通用") {
        // 构建备注内容
        notes = `To ${data.address},${data.totalQuantity.toFixed(0)}${unit}${data.totalWeight.toFixed(0)}kg ${data.totalVolume.toFixed(2)}cbm\n`;
        notes += data.isDDU ?  'DDU ': 'DDP ';
        notes += `${data.channel}: ${priceUsd} usd/kg * ${chargeWeight.toFixed(0)}kg = ${totalPriceUsd}usd `;
        notes += `${getTransitTime(data.country, data.channel, data.postcode, data.address)} days ${MOQ} `;
        if (data.isMOQBox) notes += ' ' + formatMoqBoxTip(data.moqBoxInput, data.moqBoxUnit, data.quoteType);
        if (data.isMOQ) notes += `MOQ is ${data.moqInput}kg `;
        notes += clearanceFeeTip;
        if (data.isRemoteAddress && shippingChannels["快递派"].includes(data.channel)) notes += getRemoteAddressfee(data.totalQuantity);
        if (data.isResidential && shippingChannels["快递派"].includes(data.channel)) notes += getRemoteAddressfee(data.totalQuantity, undefined, 'residential');
        if (data.isOverLength) notes += getOverLengthFee(data.country, data.overLengthQuantity, "USD", data.overLengthFee);
        if (data.isOverSize) notes += getOverSizeFee(data.country, data.overSizeQuantity, "USD", data.overSizeFee);
        if (data.isOverWeight) notes += getOverWeightFee(data.country, data.overWeightQuantity, "USD", data.overWeightFee);
        if (data.pickupFeeCheck) notes += `\nPickup fee: ${pickUpFee} usd`;
        if (deliveryFeeCheck) notes += deliveryFeeTip;
        if (customsFeeChecked) notes += customsFeeIsUSD ? "\nCustoms declaration fee: 54 usd" : "\n报关费: 350 RMB";
        notes += `\nTotal fee: ${totalPriceUsd.add(pickUpFee).add(deliveryFee).add(customsFeeUSD).add(addFee)} usd`;

    } else if (data.quoteType === "通用-CBM") {
        // 构建备注内容
        notes = `To ${data.address},${data.totalQuantity.toFixed(0)}${unit}${data.totalWeight.toFixed(0)}kg ${data.totalVolume.toFixed(2)}cbm\n`;
        notes += data.isDDU ?  'DDU ': 'DDP ';
        notes += `${data.channel}: ${priceUsd} usd/cbm * ${chargeCBM}cbm = ${totalPriceUsd}usd `;
        notes += `${getTransitTime(data.country, data.channel, data.postcode, data.address)} days`;
        if (data.isMOQBox) notes += ' ' + formatMoqBoxTip(data.moqBoxInput, data.moqBoxUnit, data.quoteType);
        notes += clearanceFeeTip;
        if (data.pickupFeeCheck) notes += `\nPickup fee: ${pickUpFee} usd`;
        if (deliveryFeeCheck) notes += deliveryFeeTip;
        if (customsFeeChecked) notes += customsFeeIsUSD ? "\nCustoms declaration fee: 54 usd" : "\n报关费: 350 RMB";
        notes += `\nTotal fee: ${totalPriceUsd.add(pickUpFee).add(deliveryFee).add(customsFeeUSD).add(addFee)} usd`;

    } else if (data.quoteType === "通用-单价") {
        // 构建备注内容
        notes = `${data.address} ${data.channel}: ${priceUsd} usd per kg `;
        notes += `${getTransitTime(data.country, data.channel, data.postcode, data.address)} days`;
        if (data.isMOQBox) notes += ' ' + formatMoqBoxTip(data.moqBoxInput, data.moqBoxUnit, data.quoteType);

    } else if (data.quoteType === "通用-RMB-单价") {
        // 简洁单价行（RMB/kg），对应「通用-单价」的美元版
        notes = `${data.address} ${getCN(data.channel)}: ${priceRmb} RMB/kg `;
        notes += `${getTransitTime(data.country, data.channel, data.postcode, data.address)} 天`;
        if (data.isMOQBox) notes += ' ' + formatMoqBoxTip(data.moqBoxInput, data.moqBoxUnit, data.quoteType);

    } else if (data.quoteType === "通用-RMB") {
        // 构建备注内容
        notes = `${data.address} ${data.totalQuantity.toFixed(0)}${unitCN} ${data.totalWeight.toFixed(0)}kg ${data.totalVolume.toFixed(2)}cbm\n`;
        notes += data.isDDU ?  'DDU ': 'DDP ';
        notes += `${getCN(data.channel)}: ${priceRmb}RMB/kg * ${chargeWeight.toFixed(0)}kg = ${totalPriceRMB}RMB `;
        notes += `${getTransitTime(data.country, data.channel, data.postcode, data.address)} 天 ${MOQ} `;
        if (data.isMOQBox) notes += ' ' + formatMoqBoxTip(data.moqBoxInput, data.moqBoxUnit, data.quoteType);
        notes += clearanceFeeTip;
        if (data.isRemoteAddress && shippingChannels["快递派"].includes(data.channel)) notes += getRemoteAddressfee(data.totalQuantity,"RMB");
        if (data.isResidential && shippingChannels["快递派"].includes(data.channel)) notes += getRemoteAddressfee(data.totalQuantity,"RMB","residential");
        if (data.isOverLength) notes += getOverLengthFee(data.country, data.overLengthQuantity, "RMB", data.overLengthFee);
        if (data.isOverSize) notes += getOverSizeFee(data.country, data.overSizeQuantity, "RMB", data.overSizeFee);
        if (data.isOverWeight) notes += getOverWeightFee(data.country, data.overWeightQuantity, "RMB", data.overWeightFee);
        if (data.pickupFeeCheck) notes += `\n提货费: ${pickupFeeRMB} RMB`;
        if (deliveryFeeCheck) notes += deliveryFeeTip;
        if (customsFeeChecked) notes += customsFeeIsUSD ? "\nCustoms declaration fee: 54 usd" : "\n报关费: 350 RMB";
        notes += `\n总费用: ${totalPriceRMB.add(pickupFeeRMB).add(deliveryFeeRmbTotal).add(customsFeeRMB).add(addFee)} RMB`;

    } else if (data.quoteType === "通用-RMB-CBM") {
        // 构建备注内容
        notes = `${data.address} ${data.totalQuantity.toFixed(0)}${unitCN} ${data.totalWeight.toFixed(0)}kg ${data.totalVolume.toFixed(2)}cbm\n`;
        notes += data.isDDU ?  'DDU ': 'DDP ';
        notes += `${getCN(data.channel)}: ${priceRmb}RMB/cbm * ${chargeCBM}cbm = ${totalPriceRMB}RMB `;
        notes += `${getTransitTime(data.country, data.channel, data.postcode, data.address)} 天 ${MOQ} `;
        if (data.isMOQBox) notes += ' ' + formatMoqBoxTip(data.moqBoxInput, data.moqBoxUnit, data.quoteType);
        notes += clearanceFeeTip;
        if (data.pickupFeeCheck) notes += `\n提货费: ${pickupFeeRMB} RMB`;
        if (deliveryFeeCheck) notes += deliveryFeeTip;
        if (customsFeeChecked) notes += customsFeeIsUSD ? "\nCustoms declaration fee: 54 usd" : "\n报关费: 350 RMB";
        notes += `\n总费用: ${totalPriceRMB.add(pickupFeeRMB).add(deliveryFeeRmbTotal).add(customsFeeRMB).add(addFee)} RMB`;

    }

    if (data.quoteType.includes("单价")) notes += clearanceFeeTip;

    // 统一收集费用：计入单价与单列费用使用同一份金额，避免重复收取。
    const feeItems = [];
    const feeCurrency = customsFeeIsUSD ? "USD" : "RMB";
    const collectRuleFee = (key, name, active, calculate) => {
        if (!active) return;
        const saved = addFee;
        addFee = new Decimal(0);
        const detail = calculate();
        const amount = addFee;
        addFee = saved;
        feeItems.push({key, name, amount, detail});
    };
    const express = shippingChannels["快递派"].includes(data.channel);
    collectRuleFee("remote", "偏远费", data.isRemoteAddress && express, () => getRemoteAddressfee(data.totalQuantity, feeCurrency));
    collectRuleFee("residential", "住宅费", data.isResidential && express, () => getRemoteAddressfee(data.totalQuantity, feeCurrency, "residential"));
    collectRuleFee("overlength", "超长费", data.isOverLength, () => getOverLengthFee(data.country, data.overLengthQuantity, feeCurrency, data.overLengthFee));
    collectRuleFee("oversize", "超尺寸费", data.isOverSize, () => getOverSizeFee(data.country, data.overSizeQuantity, feeCurrency, data.overSizeFee));
    collectRuleFee("overweight", "超重费", data.isOverWeight, () => getOverWeightFee(data.country, data.overWeightQuantity, feeCurrency, data.overWeightFee));
    const pickupRmbTotal = new Decimal(pickupFeeRMB).add(new Decimal(pickupFeeUSD).mul(exchange_rate));
    const toQuoteCurrency = amount => customsFeeIsUSD ? amount.div(exchange_rate) : amount;
    if (pickupFeeCheck) feeItems.push({key: "pickup", name: "提货费", amount: toQuoteCurrency(pickupRmbTotal)});
    if (deliveryFeeCheck) feeItems.push({key: "delivery", name: "派送费", amount: toQuoteCurrency(deliveryFeeRmbTotal)});
    if (customsFeeChecked) feeItems.push({key: "customs", name: "报关费", amount: customsFeeIsUSD ? customsFeeUSD : customsFeeRMB});
    if (clearanceRequested) feeItems.push({key: "clearance", name: "清关费", amount: new Decimal(clearanceAmount)});
    // 附加费按报价币种向上取整，单列与计入单价沿用相同金额。
    feeItems.forEach(fee => { fee.amount = new Decimal(fee.amount).ceil(); });
    // 保险费按货值比例计算，保留到分，不随固定附加费向上取整。
    if (insurance.amount) feeItems.push({key: 'insurance', name: '保险费', amount: insurance.amount});
    const included = feeItems.filter(fee => document.getElementById(`include-fee-${fee.key}`).checked);
    const separate = feeItems.filter(fee => !document.getElementById(`include-fee-${fee.key}`).checked);
    const includedTotal = included.reduce((sum, fee) => sum.add(fee.amount), new Decimal(0));
    const separateTotal = separate.reduce((sum, fee) => sum.add(fee.amount), new Decimal(0));
    const billingQuantity = data.quoteType.includes("CBM") ? chargeCBM : chargeWeight;
    const baseAmount = customsFeeIsUSD ? totalPriceUsd : totalPriceRMB;
    const quoteNumber = value => new Decimal(value).toDecimalPlaces(2).toString();
    const quotedAmount = baseAmount.add(includedTotal);
    // 尚未录入货量时仍展示成本与利润计算出的单价。
    const quotedUnit = billingQuantity.greaterThan(0)
        ? quotedAmount.div(billingQuantity)
        : new Decimal(customsFeeIsUSD ? priceUsd : priceRmb);
    const unitLabel = data.quoteType.includes("CBM") ? "cbm" : "kg";
    const destination = data.address.trim() || data.postcode.trim();
    const quoteDestination = customsFeeIsUSD && destination && !/^To\s/i.test(destination)
        ? `To ${destination}` : destination;
    const hasPrice = !data.costRmb.isZero() || !data.profitRmb.isZero();
    const hasQuantity = billingQuantity.gt(0) && (data.totalWeight.gt(0) || data.totalVolume.gt(0));
    const packageUnit = customsFeeIsUSD ? (singleWeight > 50 ? 'pallet' : data.totalQuantity.eq(1) ? 'ctn' : 'ctns')
        : (singleWeight > 50 ? '托' : '箱');
    const cargo = [
        quoteDestination,
        data.totalQuantity.gt(0) && `${data.totalQuantity}${packageUnit}`,
        data.totalWeight.gt(0) && `${data.totalWeight.toFixed(0)}kg`,
        data.totalVolume.gt(0) && `${quoteNumber(data.totalVolume)}cbm`,
    ].filter(Boolean).join(' ');
    const includedNames = included.map(fee => fee.name).join("、");
    const englishNames = {remote: "Remote address fee", residential: "Residential fee", overlength: "Overlength fee", oversize: "Oversize fee", overweight: "Overweight fee", pickup: "Pickup fee", delivery: "Delivery fee", customs: "Customs declaration fee", clearance: "Customs clearance fee", insurance: "Insurance fee"};
    notes = cargo ? cargo + '\n' : '';
    notes += `${data.isDDU ? "DDU" : "DDP"} ${customsFeeIsUSD ? data.channel : getCN(data.channel)}`;
    if (hasPrice) notes += `: ${quoteNumber(quotedUnit)} ${feeCurrency}/${unitLabel}`;
    if (hasPrice && hasQuantity && !data.quoteType.includes("单价")) notes += ` * ${billingQuantity}${unitLabel} = ${quoteNumber(quotedAmount)} ${feeCurrency}`;
    notes += ` ${getTransitTime(data.country, data.channel, data.postcode, data.address)} ${customsFeeIsUSD ? "days" : "天"} ${MOQ}`;
    if (data.isMOQ && unitLabel === "kg") {
        notes += customsFeeIsUSD ? ` MOQ is ${moqValue}kg` : ` 最低计费重量：${moqValue}kg`;
    }
    if (data.isMOQBox) notes += " " + formatMoqBoxTip(data.moqBoxInput, data.moqBoxUnit, data.quoteType);
    if (included.length) notes += `\n${customsFeeIsUSD ? "Includes: " + included.map(fee => englishNames[fee.key]).join(", ") : "已含：" + includedNames}`;
    for (const fee of separate) {
        notes += fee.detail
            ? `\n${fee.detail.trim()}`
            : `\n${customsFeeIsUSD ? englishNames[fee.key] : fee.name}: ${quoteNumber(fee.amount)} ${feeCurrency}`;
    }
    if (hasPrice && hasQuantity) notes += `\n${customsFeeIsUSD ? "Total fee" : "总费用"}: ${quoteNumber(quotedAmount.add(separateTotal))} ${feeCurrency}`;
    if (data.quoteType === "通用-单价") {
        const rate = hasPrice ? `: ${quoteNumber(quotedUnit)} usd/kg` : '';
        notes = `${destination} ${data.isDDU ? "DDU" : "DDP"} ${data.channel}${rate} ${getTransitTime(data.country, data.channel, data.postcode, data.address)} days`;
        if (insurance.amount) notes += included.some(fee => fee.key === 'insurance')
            ? '\nIncludes: Insurance fee' : `\nInsurance fee: ${quoteNumber(insurance.amount)} usd`;
    }
    const addFeeRMB = new Decimal(0);
    const totalAllFeesRMB = totalPriceRMB.add(customsFeeIsUSD ? includedTotal.mul(exchange_rate) : includedTotal);
    let totalUnitPrice = new Decimal(0);
    if (data.quoteType.includes("CBM")) {
        // 按方计费时，使用计费方
        totalUnitPrice = chargeCBM.greaterThan(0) ? totalAllFeesRMB.dividedBy(chargeCBM) : new Decimal(priceRmb);
    } else {
        // 按重量计费时，使用计费重
        totalUnitPrice = chargeWeight.greaterThan(0) ? totalAllFeesRMB.dividedBy(chargeWeight) : new Decimal(priceRmb);
    }
    
    // 更新综合单价显示
    const totalUnitPriceElement = document.getElementById("total_unit_price");
    totalUnitPriceElement.value = totalUnitPrice.toFixed(2);
    
    // 根据综合单价与基础单价的差异设置颜色提示
    if (totalUnitPrice.greaterThan(unitPriceRMB)) {
        // 如果综合单价高于基础单价（有附加费），显示橙色
        totalUnitPriceElement.style.color = '#ff6600';
    } else {
        totalUnitPriceElement.style.color = ''; // 恢复默认颜色
    }
    
    // 更新 tooltip 显示费用明细
    let feeDetails = `基础报价: ${totalPriceRMB.toFixed(2)} RMB`;
    for (const fee of included) feeDetails += `\n已计入 · ${fee.name}: ${fee.amount.toFixed(2)} ${feeCurrency}`;
    feeDetails += `\n计入单价的运费合计: ${totalAllFeesRMB.toFixed(2)} RMB`;
    totalUnitPriceElement.setAttribute('title', feeDetails);
    totalUnitPriceElement.setAttribute('data-bs-title', feeDetails);
    
    // 刷新 tooltip
    const existingTooltip = bootstrap.Tooltip.getInstance(totalUnitPriceElement);
    if (existingTooltip) {
        existingTooltip.dispose();
    }
    new bootstrap.Tooltip(totalUnitPriceElement, {
        html: true,
        placement: 'top'
    });

    // 获取选中的特别说明并追加到报价文本
    // 根据报价格式选择语言：RMB格式用中文，其他用英文
    const noteLang = data.quoteType.includes("RMB") ? 'cn' : 'en';
    const selectedNotes = getSelectedNotes(noteLang);
    if (selectedNotes.length > 0) {
        const noteTitle = noteLang === 'cn' ? '说明:' : 'Notes:';
        notes += `\n\n${noteTitle}\n`;
        selectedNotes.forEach(note => {
            notes += `• ${note}\n`;
        });
    }

    // 将备注内容填入 textarea
    notes = notes.replace(/\bUSD\b/g, "usd");
    const extraInfo = document.getElementById('quote-extra-info').value.trim();
    document.getElementById("notes").value = extraInfo ? `== ${extraInfo}\n${notes}` : notes;
    syncExpressPrice(data);


}

/**
 * 将合并后的箱规数组写入 #box-table 并触发 calculate（与 parseDimensions 第二步共用）
 */
function renderAllBoxSpecsIntoTable(allBoxSpecs, preserveWeight = false) {
    const tableBody = document.getElementById("box-table");
    if (!tableBody) return;

    while (tableBody.rows.length > 1) {
        tableBody.deleteRow(1);
    }

    if (allBoxSpecs.length === 0) {
        const firstRow = tableBody.rows[0];
        firstRow.querySelector(".length").value = "";
        firstRow.querySelector(".width").value = "";
        firstRow.querySelector(".height").value = "";
        firstRow.querySelector(".weight").value = "";
        firstRow.querySelector(".quantity").value = "";
        firstRow.querySelector(".index-cell").textContent = "1";
        calculate();
        return;
    }

    allBoxSpecs.forEach((boxSpec, index) => {
        let currentRow;
        if (index === 0) {
            currentRow = tableBody.rows[0];
            currentRow.querySelector(".index-cell").textContent = index + 1;
        } else {
            currentRow = tableBody.insertRow();
            currentRow.classList.add("input-row");
            currentRow.innerHTML = `
                <td class="index-cell">${index + 1}</td>
                <td><input type="number" class="form-control length" oninput="calculate()"></td>
                <td><input type="number" class="form-control width" oninput="calculate()"></td>
                <td><input type="number" class="form-control height" oninput="calculate()"></td>
                <td><input type="number" class="form-control weight" oninput="calculate()"></td>
                <td><input type="number" class="form-control quantity" oninput="calculate()"></td>
                <td class="result-cell">0.00 cbm</td>
                <td class="result-cell">0 kg</td>
                <td class="result-cell">0 kg</td>
                <td class="result-cell">0 kg</td>
                <td class="result-cell">0 cm</td>
              <td class="result-cell single-billing-weight">0 kg</td>
                <td>
                    <button type="button" class="btn btn-success btn-sm box-row-action" onclick="addRow()" title="新增行" aria-label="新增行"><i class="bi bi-plus" aria-hidden="true"></i></button>
                    <button type="button" class="btn btn-danger btn-sm box-row-action" onclick="deleteRow(event)" title="删除当前行" aria-label="删除当前行"><i class="bi bi-dash" aria-hidden="true"></i></button>
                    <button type="button" class="btn btn-info btn-sm box-row-action" onclick="copyRow(event)" title="复制当前行" aria-label="复制当前行"><i class="bi bi-clipboard" aria-hidden="true"></i></button>
                </td>
            `;
        }

        currentRow.querySelector(".length").value =
            boxSpec.length === "" ? "" : boxSpec.length;
        currentRow.querySelector(".width").value =
            boxSpec.width === "" ? "" : boxSpec.width;
        currentRow.querySelector(".height").value =
            boxSpec.height === "" ? "" : boxSpec.height;
        currentRow.querySelector(".weight").value =
            boxSpec.weight === 0 ? "0" : boxSpec.weight > 0 ? (preserveWeight ? boxSpec.weight : boxSpec.weight.toFixed(2)) : "";
        currentRow.querySelector(".quantity").value = boxSpec.quantity;
    });

    calculate();
}

/** 解析外箱尺寸字符串；各尺寸可独立带 cm（原始数值，不取整）。 */
function parseLooseDimensionTriple(str) {
    if (!str || typeof str !== "string") return null;
    const s = str.trim().replace(/\u00a0/g, " ").replace(/\s+/g, " ");
    if (/[-−]/.test(s)) return null;
    const m = s.match(
        /^(\d+(?:[.,]\d+)?)\s*(?:cm\s*)?[*xX×хХ]\s*(\d+(?:[.,]\d+)?)\s*(?:cm\s*)?[*xX×хХ]\s*(\d+(?:[.,]\d+)?)/i
    );
    if (!m) return null;
    const a = parseFloat(m[1].replace(",", "."));
    const b = parseFloat(m[2].replace(",", "."));
    const c = parseFloat(m[3].replace(",", "."));
    if (![a, b, c].every((n) => n > 0 && Number.isFinite(n))) return null;
    return { length: a, width: b, height: c };
}

/** 纯数字五段：箱数 重量 长 宽 高（例如：6.00 18 49 43.2 55） */
function parseFiveNumberBoxRow(str) {
    if (!str || typeof str !== "string") return null;
    const s = str
        .trim()
        .replace(/\u00a0/g, " ")
        .replace(/\s+/g, " ");
    const m = s.match(
        /^(\d+(?:[.,]\d+)?)\s+(\d+(?:[.,]\d+)?)\s+(\d+(?:[.,]\d+)?)\s+(\d+(?:[.,]\d+)?)\s+(\d+(?:[.,]\d+)?)$/
    );
    if (!m) return null;
    const qty = parseFloat(m[1].replace(",", "."));
    const weight = parseFloat(m[2].replace(",", "."));
    const length = parseFloat(m[3].replace(",", "."));
    const width = parseFloat(m[4].replace(",", "."));
    const height = parseFloat(m[5].replace(",", "."));
    if (!Number.isSafeInteger(qty) || qty < 0 || !Number.isFinite(weight) || weight < 0 ||
        ![length, width, height].every((n) => Number.isFinite(n) && n > 0)) {
        return null;
    }
    return {
        quantity: qty,
        weight,
        length,
        width,
        height,
    };
}

function parseLooseDecimal(raw) {
    if (raw == null) return NaN;
    const s = String(raw)
        .trim()
        .replace(/\u00a0/g, " ")
        .replace(/,/g, ".")
        .replace(/\s+/g, "");
    if (!s) return NaN;
    const n = Number(s);
    return Number.isFinite(n) ? n : NaN;
}

/**
 * Excel 复制出的 TSV：
 * 1) 三列：箱数 | 单箱毛重kg | 长x宽x高
 * 2) 五列：箱数 | 单箱毛重kg | 长 | 宽 | 高
 * 3) 七列：箱数 | 单箱毛重kg | 长 | x | 宽 | x | 高
 * 支持常见表头与空格分列。整段校验通过后才填入，避免静默漏行。
 */
function parseExcelTsvBoxPaste(raw, onError, allowZero = true) {
    const rows = [];
    const lines = (raw || '').trim().split(/\r?\n/);
    for (const [index, rawLine] of lines.entries()) {
        const line = rawLine.trim();
        if (!line || (index === 0 && /^(箱数|数量|件数|qty|quantity|ctns?|cartons?|boxes)(?:\s|[（(]|$)/i.test(line))) continue;
        const fail = message => {
            onError?.('第' + (index + 1) + '行：' + message);
            return null;
        };
        const fields = line.includes('\t') ? line.split('\t').map(value => value.trim()) :
            (line.match(/^(\S+)\s+(\S+)\s+(.+)$/) || []).slice(1);
        if (fields.length < 3) return fail('请按箱数、单箱重量、尺寸分列');
        const quantity = parseLooseDecimal(fields[0]);
        const weight = parseLooseDecimal(fields[1].replace(/kgs?$/i, ''));
        if (!Number.isSafeInteger(quantity) || quantity < (allowZero ? 0 : 1)) return fail(allowZero ? '箱数须为非负整数' : '箱数须为正整数');
        if (!Number.isFinite(weight) || weight < 0 || (!allowZero && weight === 0)) {
            return fail(allowZero ? '单箱实重须为非负数，未知可填 0' : '单箱实重须大于 0');
        }
        const five = fields.length >= 5 ? fields.slice(2,5) : fields[2].split(/\s+/);
        const dims = five.length === 3 && five.every(value => parseLooseDecimal(value) > 0)
            ? {length:parseLooseDecimal(five[0]),width:parseLooseDecimal(five[1]),height:parseLooseDecimal(five[2])}
            : parseLooseDimensionTriple(fields.slice(2, 7).join(' '));
        if (!dims) return fail('长、宽、高均须大于 0，请检查尺寸格式');
        rows.push({...dims, weight, quantity});
    }
    return rows.length ? rows : null;
}

function mergeBoxSpecRows(rows) {
    const boxSpecMap = new Map();
    const boxesWithoutQuantity = [];

    rows.forEach((row) => {
        const normalizedLength = Math.ceil(row.length);
        const normalizedWidth = Math.ceil(row.width);
        const normalizedHeight = Math.ceil(row.height);
        const normalizedWeight = parseFloat(Number(row.weight).toFixed(2));
        const quantity = Math.floor(row.quantity || 0);

        if (normalizedLength <= 0 || normalizedWidth <= 0 || normalizedHeight <= 0) {
            return;
        }

        if (quantity > 0) {
            const key = `${normalizedLength}-${normalizedWidth}-${normalizedHeight}-${normalizedWeight}`;
            if (boxSpecMap.has(key)) {
                boxSpecMap.get(key).quantity += quantity;
            } else {
                boxSpecMap.set(key, {
                    length: normalizedLength,
                    width: normalizedWidth,
                    height: normalizedHeight,
                    weight: normalizedWeight,
                    quantity,
                });
            }
        } else {
            boxesWithoutQuantity.push({
                length: normalizedLength,
                width: normalizedWidth,
                height: normalizedHeight,
                weight: normalizedWeight,
                quantity: 0,
            });
        }
    });

    return [...Array.from(boxSpecMap.values()), ...boxesWithoutQuantity];
}

/** 从 #box-excel-paste 读取并填入箱规表 */
function parseExcelBoxPasteFromTextarea() {
    const el = document.getElementById("box-excel-paste");
    if (!el) return;
    const raw = el.value.trim();
    if (!raw) {
        if (typeof showToast === "function") showToast("请先粘贴 Excel 内容", "warning");
        return;
    }
    let reason = '';
    const rows = parseExcelTsvBoxPaste(raw, message => { reason = message; });
    if (!rows) {
        if (typeof showToast === "function") {
            showToast(
                reason || "未能识别：支持三列（箱数/单箱kg/长x宽x高）或五列（箱数/单箱kg/长/宽/高），首列须为数字",
                "error"
            );
        }
        return;
    }
    renderAllBoxSpecsIntoTable(mergeBoxSpecRows(rows));
    if (typeof showToast === "function") {
        showToast(`已解析并填入 ${rows.length} 行箱规`, "success");
    }
}

// 不能让后续的无符号匹配把负值或小数箱数截取为正整数。
function invalidCargoText(input) {
    return /[-−]\s*(?:\d|\.\d)/.test(input) ||
        /\d+\.\d*[1-9]\d*\s*x?\s*(?:ctns?|箱|件|box|carton|pal|托)/i.test(input);
}

// 识别箱规信息
function parseDimensions() {
    // 获取输入的文本
    const input = document.getElementById("dimension-input").value.trim();

    if (invalidCargoText(input)) {
        renderAllBoxSpecsIntoTable([]);
        document.getElementById('box-error').textContent = '重量不能为负，尺寸须大于 0，箱数须为非负整数';
        return;
    }
    // 若在单行框里直接粘贴了 Excel 三列表格（含制表符），走表格解析
    if (input.includes("\t")) {
        const tsvRows = parseExcelTsvBoxPaste(input);
        if (tsvRows) {
            renderAllBoxSpecsIntoTable(mergeBoxSpecRows(tsvRows));
            if (typeof showToast === "function") {
                showToast(`已从粘贴解析 ${tsvRows.length} 行箱规`, "success");
            }
            return;
        }
    }
    
    // 使用正则表达式分割输入，支持 '|' 或 'LCL Load Item' 或 或 'Air Load Item'作为分隔符
    // const rows = input.split(/\||== LCL Load Item/).map(row => row.trim());
    const rows = input.split(/\||== LCL Load Item|== Air Load Item/).map(row => row.trim()).filter(row => row); // 过滤掉空字符串

    // 用于存储解析后的箱规数据
    const invalidLines = [];
    // 用于存储和合并相同箱规的 Map（只合并有箱数的）
    // 键：长-宽-高-重量（用于识别相同箱规）
    // 值：{ length, width, height, weight, quantity }
    const boxSpecMap = new Map();
    // 存储没有箱数的箱规（不合并）
    const boxesWithoutQuantity = [];

    // 第一步：解析所有输入行
    rows.forEach((row, index) => {
        // 快捷格式：箱数 重量 长 宽 高（空格分隔）
        const fiveNumRow = parseFiveNumberBoxRow(row);
        if (fiveNumRow) {
            const normalizedLength = Math.ceil(fiveNumRow.length);
            const normalizedWidth = Math.ceil(fiveNumRow.width);
            const normalizedHeight = Math.ceil(fiveNumRow.height);
            const normalizedWeight = parseFloat(fiveNumRow.weight.toFixed(2));
            const quantity = Math.floor(fiveNumRow.quantity || 0);
            const key = `${normalizedLength}-${normalizedWidth}-${normalizedHeight}-${normalizedWeight}`;
            if (boxSpecMap.has(key)) {
                boxSpecMap.get(key).quantity += quantity;
            } else {
                boxSpecMap.set(key, {
                    length: normalizedLength,
                    width: normalizedWidth,
                    height: normalizedHeight,
                    weight: normalizedWeight,
                    quantity: quantity,
                });
            }
            return;
        }

        // 预处理：去掉.00和cm，简化识别
        // 去掉 .00（但保留其他小数，如 .5）
        row = row.replace(/\.00(?=\D|$)/g, '');
        // 去掉 cm（不区分大小写，保留空格）
        row = row.replace(/\s*cm\s*/gi, ' ');

        // 使用正则表达式解析长、宽、高、重量和箱数
        // 尺寸支持 x 或 * 或 × 分隔符，单位支持 cm（如 90*35*35 cm）
        const dimensionRegex = /(\d+(?:\.\d+)?)\s*[*xX×хХ]\s*(\d+(?:\.\d+)?)\s*[*xX×хХ]\s*(\d+(?:\.\d+)?)\s*(cm|mm|MM|m|M|米|inch|in|英寸)?/i;
        const weightRegex = /([\d.]+)\s*(kg|kgs|lb|lbs|磅)/i;
        // 箱数正则：支持带.00的格式（虽然已经预处理去掉，但保留兼容性）
        const quantityRegex = /(\d+(?:\.\d+)?)\s*(X|\s*)\s*(BOX|BOXES|Boxs|CARTON|CARTONS|ctn|ctns|件|箱|pal|pallets|托)/i;

        // 提取长、宽、高
        const dimensionMatch = row.match(dimensionRegex);
        let length = 0, width = 0, height = 0;
        if (dimensionMatch) {
            length = parseFloat(dimensionMatch[1]);
            width = parseFloat(dimensionMatch[2]);
            height = parseFloat(dimensionMatch[3]);
            const unit = (dimensionMatch[4] || '').toLowerCase();
            // 如果是英寸单位，转换为厘米
            if (unit === 'inch' || unit === 'in' || unit === '英寸') {
                length *= 2.54;
                width *= 2.54;
                height *= 2.54;
            }
            // 如果是毫米单位，转换为厘米
            else if (unit === 'mm') {
                length /= 10;
                width /= 10;
                height /= 10;
            }
            // 如果是米单位，转换为厘米
            else if (unit === 'm' || unit === '米') {
                length *= 100;
                width *= 100;
                height *= 100;
            }
        }

        // 提取重量
        const weightMatch = row.match(weightRegex);
        let weight = 0;
        if (weightMatch) {
            weight = parseFloat(weightMatch[1]);
            const unit = (weightMatch[2] || '').toLowerCase();
            // 如果是磅单位，转换为千克
            if (unit === 'lb' || unit === 'lbs' || unit === '磅') {
                weight *= 0.453592;
            }
        }

        // 提取箱数（支持带.00的格式，虽然已经预处理去掉）
        const quantityMatch = row.match(quantityRegex);
        const quantity = quantityMatch ? Number(quantityMatch[1]) : 0;

        // 标准化尺寸（向上取整到整数）
        if ((dimensionMatch && !(length > 0 && width > 0 && height > 0)) ||
            (weightMatch && (!Number.isFinite(weight) || weight < 0)) || (quantityMatch && (!Number.isSafeInteger(quantity) || quantity < 0)) ||
            (!dimensionMatch && !weightMatch)) {
            invalidLines.push(index + 1);
            return;
        }
        const normalizedLength = Math.ceil(length);
        const normalizedWidth = Math.ceil(width);
        const normalizedHeight = Math.ceil(height);
        // 标准化重量（保留2位小数）
        const normalizedWeight = parseFloat(weight.toFixed(2));

        const hasFullDims =
            normalizedLength > 0 && normalizedWidth > 0 && normalizedHeight > 0;

        // 完整尺寸：可先填尺寸、后补重量；无 KG 时重量为 0 也会写入
        if (hasFullDims) {
            if (quantity > 0) {
                // 有箱数：用于合并相同箱规
                const key = `${normalizedLength}-${normalizedWidth}-${normalizedHeight}-${normalizedWeight}`;
                
                // 如果已存在相同箱规，累加数量；否则创建新记录
                if (boxSpecMap.has(key)) {
                    boxSpecMap.get(key).quantity += quantity;
                } else {
                    boxSpecMap.set(key, {
                        length: normalizedLength,
                        width: normalizedWidth,
                        height: normalizedHeight,
                        weight: normalizedWeight,
                        quantity: quantity
                    });
                }
            } else {
                // 没有箱数：单独存储，不合并
                boxesWithoutQuantity.push({
                    length: normalizedLength,
                    width: normalizedWidth,
                    height: normalizedHeight,
                    weight: normalizedWeight,
                    quantity: 0
                });
            }
        } else if (normalizedWeight > 0) {
            // 仅有重量（尺寸未写或未识别全）：先填入重量，尺寸可后补
            if (quantity > 0) {
                const key = `__weight-only__${normalizedWeight}`;
                if (boxSpecMap.has(key)) {
                    boxSpecMap.get(key).quantity += quantity;
                } else {
                    boxSpecMap.set(key, {
                        length: "",
                        width: "",
                        height: "",
                        weight: normalizedWeight,
                        quantity: quantity
                    });
                }
            } else {
                boxesWithoutQuantity.push({
                    length: "",
                    width: "",
                    height: "",
                    weight: normalizedWeight,
                    quantity: 0
                });
            }
        }
    });

    const mergedBoxSpecs = Array.from(boxSpecMap.values());
    if (invalidLines.length) {
        renderAllBoxSpecsIntoTable([]);
        document.getElementById('box-error').textContent = '第' + invalidLines.join('、') + '行：请检查尺寸、重量和箱数';
        return;
    }
    const allBoxSpecs = [...mergedBoxSpecs, ...boxesWithoutQuantity];
    renderAllBoxSpecsIntoTable(allBoxSpecs);
}

// 调整所有箱规的尺寸（运输后尺寸增加）
function adjustDimensions(increment) {
    // 获取所有输入行
    const rows = document.querySelectorAll('.input-row');
    
    // 遍历每一行
    rows.forEach(row => {
        // 获取长、宽、高输入框
        const lengthInput = row.querySelector('.length');
        const widthInput = row.querySelector('.width');
        const heightInput = row.querySelector('.height');
        
        // 获取当前值并增加（只处理有值的输入框）
        if (lengthInput && lengthInput.value && !isNaN(parseFloat(lengthInput.value))) {
            const currentLength = parseFloat(lengthInput.value);
            lengthInput.value = (currentLength + increment).toFixed(1);
        }
        
        if (widthInput && widthInput.value && !isNaN(parseFloat(widthInput.value))) {
            const currentWidth = parseFloat(widthInput.value);
            widthInput.value = (currentWidth + increment).toFixed(1);
        }
        
        if (heightInput && heightInput.value && !isNaN(parseFloat(heightInput.value))) {
            const currentHeight = parseFloat(heightInput.value);
            heightInput.value = (currentHeight + increment).toFixed(1);
        }
    });
    
    // 重新计算
    calculate();
}

// 识别地址、箱数、重量、体积信息
function parsePackageInfo() {
    setQuoteSource('来自报价识别');
    const input = document.getElementById("package-info-input").value.trim();
    if (invalidCargoText(input)) {
        recognitionError = '重量不能为负，尺寸须大于 0，箱数须为正整数';
        return updateQuote();
    }
    // 使用正则表达式解析箱数、重量、体积、尺寸
    const volumeRegex = /([\d.]+)\s*(cbm|方)/i;
    const weightRegex = /([\d.]+)\s*(kg|kgs|lb|lbs|磅)/i;
    const quantityRegex = /(\d+(?:\.\d+)?)\s*(X|\s*)\s*(BOX|BOXES|Boxs|CARTON|CARTONS|ctn|ctns|件|箱|pal|pallets|托)/i;
    // 尺寸识别正则表达式，支持各种分隔符和单位
    const dimensionRegex = /(\d+(?:\.\d+)?)\s*[*xX×хХ]\s*(\d+(?:\.\d+)?)\s*[*xX×хХ]\s*(\d+(?:\.\d+)?)\s*(cm|mm|MM|m|M|米|inch|in|英寸)?/i;
    // 前缀支持带To
    // 识别 1.通用亚马逊仓库 == 开头3个字母 + 1个数字 2. AWD仓库 == IUS 开头 + 一个字母（例如：IUSA）
    const addressRegex = /(?:To \s+)?((?:[A-Z]{3}\d)|IUS[A-Z])\b/i;

    // 提取箱数
    const quantityMatch = input.match(quantityRegex);
    let quantity = quantityMatch ? Number(quantityMatch[1]) : 0;

    // 提取方数
    const volumeMatch = input.match(volumeRegex);
    let volume = volumeMatch ? parseFloat(volumeMatch[1]) : 0;

    // 提取重量
    const weightMatch = input.match(weightRegex);
    let weight = 0;
    if (weightMatch) {
        weight = parseFloat(weightMatch[1]);
        const unit = (weightMatch[2] || '').toLowerCase();

        // 如果是磅单位，转换为千克
        if (unit === 'lb' || unit === 'lbs' || unit === '磅') {
            weight *= 0.453592;
        }
    }

    // 提取尺寸信息
    const dimensionMatch = input.match(dimensionRegex);
    let length = 0, width = 0, height = 0;
    if (dimensionMatch) {
        length = parseFloat(dimensionMatch[1]);
        width = parseFloat(dimensionMatch[2]);
        height = parseFloat(dimensionMatch[3]);
        const unit = (dimensionMatch[4] || '').toLowerCase();
        
        // 如果是英寸单位，转换为厘米
        if (unit === 'inch' || unit === 'in' || unit === '英寸') {
            length *= 2.54;
            width *= 2.54;
            height *= 2.54;
        }
        // 如果是毫米单位，转换为厘米
        else if (unit === 'mm') {
            length /= 10;
            width /= 10;
            height /= 10;
        }
        // 如果是米单位，转换为厘米
        else if (unit === 'm' || unit === '米') {
            length *= 100;
            width *= 100;
            height *= 100;
        }
        
        // 如果识别到尺寸但没有识别到体积，自动计算体积
        if (volume === 0 && quantity > 0) {
            volume = (length * width * height * quantity) / 1000000; // 转换为cbm
        }
    }

    if (dimensionMatch && !(length > 0 && width > 0 && height > 0)) {
        recognitionError = '长、宽、高均须大于 0';
    }
    // 识别地址代码（适配新版 addressByCountry 结构）
    const addressMatch = input.match(addressRegex);
    if (addressMatch) {
        const addressRaw = addressMatch[0];  // 保留原始大小写，如 DFW2n
        const addressCodeUpper = addressRaw.toUpperCase();
        let found = false;
        
        // 记录当前国家，用于检测是否发生变化
        const currentCountry = document.getElementById('country-select').value;
        
        // 遍历所有国家查找匹配（先尝试原始大小写再尝试全大写，兼容 DFW2n、MCI1n 等带小写后缀的仓库码）
        for (const country in addressByCountry) {
            const postcode = addressByCountry[country][addressRaw] || addressByCountry[country][addressCodeUpper];
            if (postcode) {
                const addressCode = addressByCountry[country][addressRaw] !== undefined ? addressRaw : addressCodeUpper;
                document.getElementById('address').value = addressCode;
                document.getElementById('postcode').value = postcode;
                document.getElementById('country-select').value = country;
                found = true;
                
                // 只有国家发生变化时才更新运输方式
                if (currentCountry !== country) {
                    updateDeliveryMethods();
                }
                // 检查邮编是否为偏远地区
                checkRemoteAddress();
                break;
            }
        }
        
        // 未匹配时的处理（可选）
        if (!found) {
            document.getElementById('address').value = addressRaw;
            const defaultCountry = "美国";
            document.getElementById('country-select').value = defaultCountry;
            
            // 只有国家发生变化时才更新运输方式
            if (currentCountry !== defaultCountry) {
                updateDeliveryMethods();
            }
            // 检查邮编是否为偏远地区（即使未匹配，也可能输入的是邮编）
            checkRemoteAddress();
        }
    }

    document.getElementById('quantity').value = quantity;
    document.getElementById('weight').value = Math.ceil(weight);
    document.getElementById('volume').value = new Decimal(volume).toDecimalPlaces(2, Decimal.ROUND_UP);
    
    // 触发计算
    updateQuote();
}

// 检查成本输入，当渠道不为Air express且美元复选框选中时，如果成本超过3显示友好提示
function checkCostInput() {
    const channel = document.getElementById("delivery-method-select").value;
    const isUSD = document.getElementById('USD_check').checked;
    const costValue = parseFloat(document.getElementById("cost_rmb").value) || 0;
    const costInput = document.getElementById("cost_rmb");
    
    // 当渠道不为Air express且美元复选框选中时
    if (!channel.includes("Air express") && isUSD && costValue > 3) {
        // 显示友好提示
        showCostInputWarning();
        // 同时给输入框添加视觉提示
        costInput.style.borderColor = "#ffc107";
        costInput.style.backgroundColor = "#fff3cd";
    } else {
        // 隐藏提示
        hideCostInputWarning();
        // 恢复输入框样式
        costInput.style.borderColor = "";
        costInput.style.backgroundColor = "";
    }
}

// 显示成本输入警告
function showCostInputWarning() {
    const existingWarning = document.getElementById("cost-input-warning");
    
    if (!existingWarning) {
        // 创建toast通知
        const toast = document.createElement("div");
        toast.id = "cost-input-warning";
        toast.className = "toast align-items-center text-bg-warning border-0";
        toast.setAttribute("role", "alert");
        toast.setAttribute("aria-live", "assertive");
        toast.setAttribute("aria-atomic", "true");
        toast.style.cssText = `
            position: fixed;
            top: 20px;
            right: 20px;
            z-index: 1050;
            min-width: 300px;
        `;
        toast.innerHTML = `
            <div class="d-flex">
                <div class="toast-body">
                    <i class="bi bi-exclamation-triangle me-2"></i>
                    您输入的是RMB但美元复选框已勾选，请检查是否需要取消美元复选框
                </div>
                <button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast"></button>
            </div>
        `;
        
        // 将toast添加到body中
        document.body.appendChild(toast);
        
        // 初始化并显示toast
        const bsToast = new bootstrap.Toast(toast, {
            autohide: true,
            delay: 3000
        });
        bsToast.show();
        
        // toast隐藏后自动移除元素
        toast.addEventListener('hidden.bs.toast', function () {
            toast.remove();
        });
    }
}

// 隐藏成本输入警告
function hideCostInputWarning() {
    const existingWarning = document.getElementById("cost-input-warning");
    if (existingWarning) {
        existingWarning.remove();
    }
}

// 获取数据
function getInputData() {
    return {
        country: document.getElementById("country-select").value,
        origin: document.getElementById("origin-select").value,
        totalQuantity: new Decimal(document.getElementById('quantity').value || 0),
        totalWeight: new Decimal(document.getElementById('weight').value || 0),
        totalVolume: new Decimal(document.getElementById('volume').value || 0),
        dimensionWeight: new Decimal(document.getElementById('dimensionWeight').value || 0),
        channel: document.getElementById("delivery-method-select").value,
        address: document.getElementById("address").value.toUpperCase(),
        postcode: document.getElementById("postcode").value,
        costRmb: new Decimal(document.getElementById("cost_rmb").value || 0),
        profitRmb: new Decimal(document.getElementById("profit_rmb").value || 0),
        quoteType: document.getElementById("quote-type").value,
        isRemoteAddress: document.getElementById('remote-address').checked,
        isResidential: document.getElementById('residential-check').checked,
        isMOQ: document.getElementById('MOQ').checked,
        isDDU: document.getElementById('ddu_check').checked,
        isOverLength: document.getElementById('overlength_check')?.checked || false,
        overLengthQuantity: new Decimal(document.getElementById('overlength-quantity')?.value || 0),
        overLengthFee: parseFloat(document.getElementById('overlength-input')?.value) || 0,
        isOverSize: document.getElementById('oversize_check').checked,
        overSizeQuantity: new Decimal(document.getElementById('oversize-quantity').value || 0),
        overSizeFee: parseFloat(document.getElementById('oversize-input').value) || 0,
        isOverWeight: document.getElementById('overweight_check').checked,
        overWeightQuantity: new Decimal(document.getElementById('overweight-quantity').value || 0),
        overWeightFee: parseFloat(document.getElementById('overweight-input').value) || 0,
        isUSD: document.getElementById('USD_check').checked,
        pickupFeeCheck: document.getElementById("pickup-fee-checkbox").checked,
        pickUpFeeRaw: parseFloat(document.getElementById("pickup-fee").value) || 0,
        deliveryFeeCheck: document.getElementById("delivery-fee-checkbox")?.checked || false,
        deliveryFeeRmb: parseFloat(document.getElementById("delivery-fee")?.value) || 0,
        deliveryFeeUsd: parseFloat(document.getElementById("delivery-fee-USD")?.value) || 0,
        moqInput: new Decimal(document.getElementById('moq-input').value || 21),
        isMOQBox: document.getElementById('moq-box-checkbox').checked,
        moqBoxInput: parseFloat(document.getElementById('moq-box-input').value || 12),
        moqBoxUnit: document.getElementById('moq-box-unit')?.value || 'kg',
    };
}

/**
 * 派送费报价文案：按填写币种原样显示，不跟报价格式折算。
 * 只填 RMB →「派送费: x RMB」；只填 USD →「Delivery fee: x USD」；都填则两行。
 */
function formatDeliveryFeeTip(rmb, usd) {
    const r = Number(rmb) || 0;
    const u = Number(usd) || 0;
    let tip = '';
    if (r > 0) tip += `\n派送费: ${r} RMB`;
    if (u > 0) tip += `\nDelivery fee: ${u} USD`;
    return tip;
}

/**
 * MOQ Box 报价提示文案。
 * 报价格式名含 RMB → 中文（单箱最低计费重/方）；否则英文。
 */
function formatMoqBoxTip(value, unit, quoteType) {
    const n = (value != null && !Number.isNaN(Number(value))) ? value : 12;
    const u = unit === 'cbm' ? 'cbm' : 'kg';
    if (String(quoteType || '').includes('RMB')) {
        return u === 'cbm' ? `单箱最低计费方为${n}cbm` : `单箱最低计费重为${n}kg`;
    }
    return `MOQ each box is ${n}${u}`;
}

/* 计算快递派成本 */
function expressRateChannel(channel, withBattery) {
    const mapping = {
        'Fast sea express': '美森正班', 'Fast Maston express': '美森正班',
        'Normal sea express': '美森加班', 'Normal Maston express': '美森加班',
        'Sea express': '普船', 'ZIM sea express': '合德以星',
        'Air express': withBattery ? '空派带电' : '空派不带电'
    };
    return mapping[channel];
}

function showCost(origin, country, channel, postcode, weight, withBattery) {
    const rateChannel = expressRateChannel(channel, withBattery);
    if (!origin || !country || !rateChannel) return 0;
    return calculatePrice(origin, rateChannel, postcode, weight, false) || 0;
}

function syncExpressPrice(data) {
    const rateChannel = expressRateChannel(data.channel, document.getElementById('battery_check').checked);
    if (rateChannel) {
        document.getElementById('t4_region').value = data.origin;
        document.getElementById('t4_channel').value = rateChannel;
    }
    refreshExpressPrice();
}

// 初始化成本提示功能
function initCostTooltip() {
    // 获取成本列的 Tooltip 元素
    const costTooltip = document.getElementById("cost-tooltip");
    
    if (!costTooltip) {
        console.warn('成本提示元素未找到，将在DOM加载完成后重试');
        return;
    }

    // 监听鼠标悬停事件
    costTooltip.addEventListener("mouseenter", function () {
        // 获取必要的参数
        const origin = document.getElementById("origin-select").value;
        const country = document.getElementById("country-select").value;
        const channel = document.getElementById("delivery-method-select").value;
        const postcode = document.getElementById("postcode").value;
        const weight = parseFloat(document.getElementById("chargeWeight").value) || 0;
        const withBattery = document.getElementById("battery_check").checked;

        // 调用 showCost 函数
        const cost = showCost(origin, country, channel, postcode, weight, withBattery);

        // 更新 Tooltip 内容
        if (cost) {
            let tooltipInstance = bootstrap.Tooltip.getInstance(costTooltip);
            if (!tooltipInstance) {
                tooltipInstance = new bootstrap.Tooltip(costTooltip, {
                    placement: "top",
                    trigger: "hover",
                    title: `${cost}`
                });
            } else {
                tooltipInstance.setContent({ '.tooltip-inner': `${cost}` });
            }
            tooltipInstance.show();
        }
    });

    // 监听鼠标离开事件
    costTooltip.addEventListener("mouseleave", function () {
        const tooltipInstance = bootstrap.Tooltip.getInstance(costTooltip);
        if (tooltipInstance) {
            tooltipInstance.hide();
        }
    });
}

// 总利润 悬停显示
function updateProfitRateTooltip(totalProfitRmb) {
    const profitRateInput = document.getElementById("profit_rate");
    if (profitRateInput) {
        // 设置 Tooltip 的内容
        profitRateInput.setAttribute("title", `总利润：${totalProfitRmb.toFixed(2)} RMB`);

        // 初始化或更新 Tooltip
        const tooltip = bootstrap.Tooltip.getInstance(profitRateInput);
        if (tooltip) {
            tooltip.update(); // 更新 Tooltip 内容
        } else {
            // 初始化 Tooltip
            new bootstrap.Tooltip(profitRateInput, {
                placement: "top", // Tooltip 显示在顶部
                trigger: "hover"  // 鼠标悬停时显示
            });
        }
    }
}

// 初始化提货费提示功能
function initPickupFeeTooltip() {
    // 获取提货费输入框元素
    const pickupFeeInput = document.getElementById("pickup-fee");
    
    if (!pickupFeeInput) {
        console.warn('提货费提示元素未找到，将在DOM加载完成后重试');
        return;
    }

    // 监听鼠标悬停事件
    pickupFeeInput.addEventListener("mouseenter", function () {
        // 获取实重和方数
        const totalWeight = parseFloat(document.getElementById("weight").value) || 0;
        const totalVolume = parseFloat(document.getElementById("volume").value) || 0;

        // 获取可选车型
        const availableVehicles = getAvailableVehicles(totalWeight, totalVolume);

        // 生成 Tooltip 内容
        let tooltipContent = "可选车型：<br>";
        if (availableVehicles.length > 0) {
            availableVehicles.forEach((vehicle, index) => {
                if (index === 0) {
                    // 第一行特殊显示 - 推荐车型
                    tooltipContent += `<strong style="color:rgb(181, 176, 174);">★ ${vehicle.name}</strong><span style="color: #ff6600;">（载重：${vehicle.loadWeightRange[0]}~${vehicle.loadWeightRange[1]}kg，载方：${vehicle.loadVolumeRange[0]}~${vehicle.loadVolumeRange[1]}cbm）</span><br>`;
                } else {
                    // 其他行正常显示
                    tooltipContent += `- ${vehicle.name}（载重：${vehicle.loadWeightRange[0]}~${vehicle.loadWeightRange[1]}kg，载方：${vehicle.loadVolumeRange[0]}~${vehicle.loadVolumeRange[1]}cbm）<br>`;
                }
            });
        } else {
            tooltipContent = "无合适车型，请调整重量或方数。";
        }

        // 设置 Tooltip 内容
        const tooltipInstance = bootstrap.Tooltip.getInstance(pickupFeeInput);
        if (tooltipInstance) {
            tooltipInstance.dispose(); // 销毁现有实例
        }
        
        // 重新初始化 Tooltip
        new bootstrap.Tooltip(pickupFeeInput, {
            title: tooltipContent,
            placement: "top", // Tooltip 显示在顶部
            trigger: "hover",  // 鼠标悬停时显示
            html: true // 支持HTML内容
        });
        
        // 显示tooltip
        const newTooltipInstance = bootstrap.Tooltip.getInstance(pickupFeeInput);
        if (newTooltipInstance) {
            newTooltipInstance.show();
            
            // 等待tooltip显示后设置样式
            setTimeout(() => {
                const tooltipElement = document.querySelector('.tooltip');
                if (tooltipElement) {
                    const tooltipInner = tooltipElement.querySelector('.tooltip-inner');
                    if (tooltipInner) {
                        // 设置tooltip样式
                        tooltipInner.style.backgroundColor = '#fff';
                        tooltipInner.style.color = '#495057';
                        tooltipInner.style.border = '2px solidrgb(164, 159, 156)';
                        tooltipInner.style.borderRadius = '8px';
                        tooltipInner.style.boxShadow = '0 4px 12px rgba(175, 166, 161, 0.3)';
                        tooltipInner.style.fontSize = '0.85rem';
                        tooltipInner.style.padding = '0.75rem 1rem';
                        tooltipInner.style.maxWidth = '500px';
                        tooltipInner.style.minWidth = '350px';
                        tooltipInner.style.textAlign = 'left';
                        tooltipInner.style.lineHeight = '1.4';
                        
                        // 设置推荐车型的样式
                        const strongElements = tooltipInner.querySelectorAll('strong');
                        strongElements.forEach(strong => {
                            strong.style.color = '#ff6600';
                            strong.style.fontWeight = 'bold';
                        });
                        
                        // 设置推荐车型信息的样式
                        const spanElements = tooltipInner.querySelectorAll('span');
                        spanElements.forEach(span => {
                            span.style.color = '#ff6600';
                            span.style.fontWeight = 'normal';
                        });
                    }
                }
            }, 10);
        }
    });

    // 监听鼠标离开事件
    pickupFeeInput.addEventListener("mouseleave", function () {
        const tooltipInstance = bootstrap.Tooltip.getInstance(pickupFeeInput);
        if (tooltipInstance) {
            tooltipInstance.hide();
        }
    });
}

/**
 * 根据重量和方数筛选可选车型
 * @param {number} weight - 货物重量 (kg)
 * @param {number} volume - 货物体积 (cbm)
 * @returns {Array} - 符合条件的车型列表
 */
function getAvailableVehicles(weight, volume) {
    return window.data.vehicleTypes.filter(vehicle => {
        const [minWeight, maxWeight] = vehicle.loadWeightRange;
        const [minVolume, maxVolume] = vehicle.loadVolumeRange;
        return weight <= maxWeight-100 && volume <= maxVolume-1;
    });
}

/**
 * 初始化车型查询 Tab
 */
function initVehicleTab() {
    // 动态加载起始地、收货地、货物类型和车型数据
    const pickupLocationSelect = document.getElementById("pickup-location");
    const deliveryLocationSelect = document.getElementById("delivery-location");
    const cargoTypeSelect = document.getElementById("cargo-type");
    const vehicleSelect = document.getElementById("vehicle-select");
    const vehicleTableBody = document.getElementById("vehicle-table-body");

    // // 动态加载起始地
    // window.data.pickupLocations.forEach(location => {
    //     const option = document.createElement("option");
    //     option.value = location;
    //     option.textContent = location;
    //     pickupLocationSelect.appendChild(option);
    // });

    // 动态加载收货地
    window.data.deliveryLocations.forEach(location => {
        const option = document.createElement("option");
        option.value = location;
        option.textContent = location;
        deliveryLocationSelect.appendChild(option);
    });

    // 动态加载货物类型
    window.data.cargoTypes.forEach(type => {
        const option = document.createElement("option");
        option.value = type;
        option.textContent = type;
        cargoTypeSelect.appendChild(option);
    });

    // 动态加载车型
    window.data.vehicleTypes.forEach(vehicle => {
        // 添加到下拉选项
        const option = document.createElement("option");
        option.value = vehicle.name;
        option.textContent = vehicle.name;
        vehicleSelect.appendChild(option);

        // 添加到表格
        const row = document.createElement("tr");
        row.innerHTML = `
            <td>${vehicle.name}</td>
            <td>${vehicle.lengthRange[0]}~${vehicle.lengthRange[1]}</td>
            <td>${vehicle.loadWeightRange[0]}~${vehicle.loadWeightRange[1]}</td>
            <td>${vehicle.loadVolumeRange[0]}~${vehicle.loadVolumeRange[1]}</td>
        `;
        vehicleTableBody.appendChild(row);
    });

    // 监听重量和方数输入框的变化
    const cargoWeightInput = document.getElementById("cargo-weight");
    const cargoVolumeInput = document.getElementById("cargo-volume");
    cargoWeightInput.addEventListener("input", updateVehicleOptions);
    cargoVolumeInput.addEventListener("input", updateVehicleOptions);

    // // 监听车型选择事件
    // vehicleSelect.addEventListener("change", function () {
    //     highlightSelectedVehicle(this.value);
    //     updatePickupFee(pickupLocationSelect.value,this.value);
    // });

    initWarehouseSelect();
}

function initWarehouseSelect() {
    const warehouseSelect = document.getElementById("delivery-location");
    if (!warehouseSelect) return;

    // 监听收货仓选择事件
    warehouseSelect.addEventListener("change", function () {
        updatePickupLocations(this.value);
    });

    updatePickupLocations(warehouseSelect.value);
}

function updatePickupLocations(warehouse) {
    const pickupLocationSelect = document.getElementById("pickup-location");
    if (!pickupLocationSelect) return;

    // 清空下拉菜单
    pickupLocationSelect.innerHTML = '';

    // 获取当前收货仓的起始地
    const pickupLocations = Object.keys(window.data.pickupFee[warehouse]?.pickupLocations || []);

    // 动态加载起始地选项
    pickupLocations.forEach(location => {
        const option = document.createElement("option");
        option.value = location;
        option.textContent = location;
        pickupLocationSelect.appendChild(option);
    });

    // 监听起始地选择事件
    pickupLocationSelect.onchange = updateVehicleOptions;
    updateVehicleOptions();
}

/**
 * 根据重量和方数更新车型下拉选项
 */
function updateVehicleOptions() {
    const warehouse = document.getElementById('delivery-location').value;
    const pickupLocation = document.getElementById('pickup-location').value;
    const weight = Number(document.getElementById("cargo-weight").value);
    const volume = Number(document.getElementById("cargo-volume").value);
    const feedback = document.getElementById('vehicle-feedback');
    const vehicleSelect = document.getElementById('vehicle-select');
    highlightSelectedVehicle('');
    document.getElementById('pickup-fee-display').value = '';
    vehicleSelect.disabled = true;
    feedback.className = 'text-danger';
    if (!(weight > 0 && volume > 0)) {
        vehicleSelect.replaceChildren(new Option('待输入', ''));
        const invalid = ['cargo-weight','cargo-volume'].some(id => {
            const input = document.getElementById(id);
            return input.validity.badInput || (input.value !== '' && Number(input.value) <= 0);
        });
        feedback.textContent = invalid ? '重量和方数均须大于 0' : '请填写重量和方数';
        if (!invalid) feedback.className = 'text-muted';
        return;
    }

    // 获取合适的车型
    const suitableVehicles = getAvailableVehicles(weight, volume);


    // 如果没有合适的车型，提示用户
    if (suitableVehicles.length === 0) {
        vehicleSelect.innerHTML = '<option value="">无合适车型</option>';
        feedback.textContent = '载重或容积超出可选车型范围';

        return;
    }

    vehicleSelect.innerHTML = ''; // 清空选项
    suitableVehicles.forEach(vehicle => {
        const option = document.createElement("option");
        option.value = vehicle.name;
        option.textContent = vehicle.name;
        vehicleSelect.appendChild(option);
    });

    // 找到容量最小的车型
    let minVehicle = suitableVehicles[0];
    for (let vehicle of suitableVehicles) {
        if (vehicle.loadWeightRange[1] < minVehicle.loadWeightRange[1] && 
            vehicle.loadVolumeRange[1] < minVehicle.loadVolumeRange[1]) {
            minVehicle = vehicle;
        }
    }

    vehicleSelect.disabled = false;
    vehicleSelect.value = minVehicle.name;
    vehicleSelect.onchange = () => {
        const selected = suitableVehicles.find(item => item.name === vehicleSelect.value);
        highlightSelectedVehicle(selected.name);
        updatePickupFee(warehouse, pickupLocation, selected.name);
        const hasFee = document.getElementById('pickup-fee-display').value !== '';
        feedback.className = hasFee ? 'text-muted' : 'text-warning-emphasis';
        feedback.textContent = (hasFee ? '' : '该线路未配置此车型费用，请人工核价。') +
            '匹配上限 ' + (selected.loadWeightRange[1] - 100) + ' kg / ' + (selected.loadVolumeRange[1] - 1) + ' m³';
    };
    vehicleSelect.onchange();
}
/**
 * 突出显示所选车型行
 * @param {string} selectedVehicleName - 所选车型名称
 */
function highlightSelectedVehicle(selectedVehicleName) {
    const vehicleTableBody = document.getElementById("vehicle-table-body");
    const rows = vehicleTableBody.getElementsByTagName("tr");

    // 遍历所有行，移除高亮样式
    for (let row of rows) {
        row.classList.remove("highlight-red");
    }

    // 找到所选车型的行并添加高亮样式
    for (let row of rows) {
        const vehicleName = row.cells[0].textContent;
        if (vehicleName === selectedVehicleName) {
            row.classList.add("highlight-red");
            break;
        }
    }
}

/**
 * 更新提货费
 * @param {string} selectedVehicleName - 所选车型名称
 */
function updatePickupFee(warehouse, pickupLocation, selectedVehicle) {
    const vehicles = window.data.pickupFee[warehouse]?.pickupLocations[pickupLocation] || [];
    const selectedVehicleInfo = vehicles.find(vehicle => vehicle.vehicle === selectedVehicle);

    if (selectedVehicleInfo?.fee != null) {
        document.getElementById("pickup-fee-display").value = selectedVehicleInfo.fee;
    } else {
        document.getElementById("pickup-fee-display").value = "";
    }
}

/**
 * 一键清空箱规表格
 */
function clearBoxTable() {
    clearTimeout(historyTimer);
    document.getElementById('box-error').textContent = '';
    document.querySelectorAll('#box-table .is-invalid').forEach(cell => cell.classList.remove('is-invalid'));
    if (importedBoxes !== null) {
        importStale = true;
        updateQuote();
    }
    // 清空箱规识别输入框
    document.getElementById('dimension-input').value = '';
    const excelPaste = document.getElementById('box-excel-paste');
    if (excelPaste) excelPaste.value = '';
    
    // 获取表格的 tbody 元素
    const tableBody = document.getElementById("box-table");
    
    // 清除表格中除第一行外的所有行
    while (tableBody.rows.length > 1) {
        tableBody.deleteRow(1);
    }
    
    // 清空第一行的所有输入框
    const firstRow = tableBody.rows[0];
    firstRow.querySelector('.length').value = '';
    firstRow.querySelector('.width').value = '';
    firstRow.querySelector('.height').value = '';
    firstRow.querySelector('.weight').value = '';
    firstRow.querySelector('.quantity').value = '';
    
    // 清空第一行的结果显示
    firstRow.querySelector('.result-cell:nth-child(7)').innerText = '0.00 cbm';
    firstRow.querySelector('.result-cell:nth-child(8)').innerText = '0 kg';
    firstRow.querySelector('.result-cell:nth-child(9)').innerText = '0 kg';
    firstRow.querySelector('.result-cell:nth-child(10)').innerText = '0 kg';
    firstRow.querySelector('.result-cell:nth-child(11)').innerText = '0 cm';
    firstRow.querySelector('.single-billing-weight').textContent = '0 kg';
    
    // 移除所有警告样式
    firstRow.classList.remove('special-size-warning');
    firstRow.querySelector('.length').classList.remove('special-size-warning', 'zero-value-warning');
    firstRow.querySelector('.width').classList.remove('special-size-warning', 'zero-value-warning');
    firstRow.querySelector('.height').classList.remove('special-size-warning', 'zero-value-warning');
    firstRow.querySelector('.weight').classList.remove('single-weight-warning', 'single-weight-low');
    firstRow.querySelector('.quantity').classList.remove('zero-value-warning');
    
    // 重置总计数据
    document.getElementById('total-volume').innerText = '0.00';
    document.getElementById('total-weight').innerText = '0';
    document.getElementById('total-quantity').innerText = '0';
    document.getElementById('total-dimension-weight').innerText = '0';
    document.getElementById('billing-weight').innerText = '0';
    document.getElementById('volume-ratio').innerText = '0.00';
    
    // 清空汇总信息
    document.getElementById('summary-size').innerText = '[length]*[width]*[height]cm';
    document.getElementById('summary-chargeweight').innerText = '0';
    document.getElementById('summary-desc').innerText = '0ctns 0kg 0cbm';
    
    // 清空警告信息
    const warningsTextarea = document.getElementById('box-warnings');
    if (warningsTextarea) {
        warningsTextarea.value = '✓ 所有箱规符合要求';
        warningsTextarea.classList.replace('has-warnings', 'no-warnings');
    }
    
    // 隐藏警告按钮
    const warningsToggle = document.getElementById('warningsToggle');
    if (warningsToggle) {
        warningsToggle.style.display = 'none';
    }
    
    // 收起警告框
    const warningsCollapse = new bootstrap.Collapse('#warningsCollapse', {
        toggle: false
    });
    warningsCollapse.hide();
}

/** index 报价历史写入 youzi_v2（SQLite）；可在页面里设置 window.YOUZI_V2_ORIGIN 覆盖 */
var YOUZI_V2_QUOTE_ORIGIN =
    (typeof window !== 'undefined' && window.YOUZI_V2_ORIGIN) || 'http://127.0.0.1:3001';

/** 报价历史时间：YYYY-MM-DD HH:mm:ss（本地时区），与示例 2014-12-05 12:00:01 一致 */
function formatQuoteHistoryDateTime(date) {
    var d = date instanceof Date ? date : new Date(date);
    if (isNaN(d.getTime())) {
        return '';
    }
    function pad(n) {
        return String(n).padStart(2, '0');
    }
    return (
        d.getFullYear() +
        '-' +
        pad(d.getMonth() + 1) +
        '-' +
        pad(d.getDate()) +
        ' ' +
        pad(d.getHours()) +
        ':' +
        pad(d.getMinutes()) +
        ':' +
        pad(d.getSeconds())
    );
}

/** 将 ISO、毫秒时间戳等可解析值转为上述格式；无法解析则原样返回字符串 */
function normalizeQuoteHistoryTimestamp(raw) {
    if (raw == null || raw === '') {
        return '';
    }
    if (raw instanceof Date) {
        return formatQuoteHistoryDateTime(raw);
    }
    var d = new Date(raw);
    if (!isNaN(d.getTime())) {
        return formatQuoteHistoryDateTime(d);
    }
    return String(raw);
}

function quoteHistoryApiRowToRecord(apiRow) {
    if (!apiRow || typeof apiRow !== 'object') {
        return null;
    }
    var ex = apiRow.extra;
    if (ex && typeof ex === 'object' && ex.address != null) {
        var r = {};
        for (var k in ex) {
            if (Object.prototype.hasOwnProperty.call(ex, k) && k !== '_source') {
                r[k] = ex[k];
            }
        }
        r.id = apiRow.id;
        if (!r.timestamp && apiRow.updated_at) {
            r.timestamp = normalizeQuoteHistoryTimestamp(apiRow.updated_at);
        } else if (r.timestamp) {
            r.timestamp = normalizeQuoteHistoryTimestamp(r.timestamp);
        }
        if (r.customer == null || r.customer === '') {
            r.customer = '00';
        }
        if (r.productName == null || r.productName === '') {
            r.productName = '00';
        }
        return r;
    }
    if (apiRow.address != null || apiRow.deliveryMethod != null) {
        return {
            id: apiRow.id,
            customer: apiRow.customer != null && apiRow.customer !== '' ? apiRow.customer : '00',
            productName: apiRow.productName != null && apiRow.productName !== '' ? apiRow.productName : '00',
            timestamp: normalizeQuoteHistoryTimestamp(
                apiRow.timestamp || apiRow.updated_at || ''
            ),
            address: apiRow.address || '',
            postcode: apiRow.postcode || '',
            country: apiRow.country || '',
            deliveryMethod: apiRow.deliveryMethod || '',
            origin: apiRow.origin || '',
            quantity: apiRow.quantity || 0,
            weight: apiRow.weight || 0,
            volume: apiRow.volume || 0,
            costRmb: apiRow.costRmb || 0,
            profitRmb: apiRow.profitRmb || 0,
            priceRmb: apiRow.priceRmb || 0,
            priceUsd: apiRow.priceUsd || 0,
            totalPriceUsd: apiRow.totalPriceUsd || 0,
            totalPriceRmb: apiRow.totalPriceRmb || 0,
            unitPriceRmb: apiRow.unitPriceRmb || 0,
            isRemote: !!apiRow.isRemote,
            hasResidential: !!apiRow.hasResidential,
            hasBattery: !!apiRow.hasBattery,
            isOverlength: !!apiRow.isOverlength,
            overlengthFee: apiRow.overlengthFee || 0,
            overlengthQuantity: apiRow.overlengthQuantity || 0,
            isOversize: !!apiRow.isOversize,
            oversizeFee: apiRow.oversizeFee || 0,
            oversizeQuantity: apiRow.oversizeQuantity || 0,
            isOverweight: !!apiRow.isOverweight,
            overweightFee: apiRow.overweightFee || 0,
            overweightQuantity: apiRow.overweightQuantity || 0,
            isMOQ: !!apiRow.isMOQ,
            moqValue: apiRow.moqValue || 0,
            hasPickupFee: !!apiRow.hasPickupFee,
            pickupFeeRmb: apiRow.pickupFeeRmb || 0,
            pickupFeeUsd: apiRow.pickupFeeUsd || 0,
            hasDeliveryFee: !!apiRow.hasDeliveryFee,
            insuredValue: apiRow.insuredValue,
            insuranceRate: apiRow.insuranceRate,
            includeInsurance: !!apiRow.includeInsurance,
            deliveryFeeRmb: apiRow.deliveryFeeRmb || 0,
            deliveryFeeUsd: apiRow.deliveryFeeUsd || 0,
            isDDU: !!apiRow.isDDU,
            isUSD: !!apiRow.isUSD,
            chargeWeight: apiRow.chargeWeight || 0,
            chargeCBM: apiRow.chargeCBM || 0,
            volumeRatio: apiRow.volumeRatio || 0,
            quoteType: apiRow.quoteType || '通用',
            notes: apiRow.notes || ''
        };
    }
    return {
        id: apiRow.id,
        customer: '00',
        productName: '00',
        timestamp: normalizeQuoteHistoryTimestamp(apiRow.updated_at || ''),
        address: '',
        postcode: '',
        country: '',
        deliveryMethod: apiRow.channel || '',
        origin: '',
        quantity: 0,
        weight: 0,
        volume: 0,
        costRmb: 0,
        profitRmb: 0,
        priceRmb: 0,
        priceUsd: 0,
        totalPriceUsd: apiRow.amount || 0,
        totalPriceRmb: 0,
        unitPriceRmb: 0,
        isRemote: false,
        hasResidential: false,
        hasBattery: false,
        isOverlength: false,
        overlengthFee: 0,
        overlengthQuantity: 0,
        isOversize: false,
        oversizeFee: 0,
        oversizeQuantity: 0,
        isOverweight: false,
        overweightFee: 0,
        overweightQuantity: 0,
        isMOQ: false,
        moqValue: 0,
        hasPickupFee: false,
        pickupFeeRmb: 0,
        pickupFeeUsd: 0,
        hasDeliveryFee: false,
        deliveryFeeRmb: 0,
        deliveryFeeUsd: 0,
        isDDU: false,
        isUSD: false,
        chargeWeight: 0,
        chargeCBM: 0,
        volumeRatio: 0,
        quoteType: '通用',
        notes: apiRow.note || ''
    };
}

function refreshQuoteHistoryCache() {
    return fetch(YOUZI_V2_QUOTE_ORIGIN + '/api/quote-history')
        .then(function (res) {
            if (!res.ok) {
                throw new Error('HTTP ' + res.status);
            }
            return res.json();
        })
        .then(function (rows) {
            window.quoteHistoryAll = rows.map(quoteHistoryApiRowToRecord).filter(Boolean);
            window.quoteHistoryPagedSource = null;
            return window.quoteHistoryAll;
        });
}

/**
 * 补全所有箱数为1
 */
function fillQuantityToOne() {
    // 获取表格的 tbody 元素
    const tableBody = document.getElementById("box-table");
    
    // 获取所有输入行
    const rows = tableBody.querySelectorAll('.input-row');
    
    // 遍历每一行，将箱数设置为1
    rows.forEach(row => {
        const quantityInput = row.querySelector('.quantity');
        if (quantityInput) {
            quantityInput.value = '1';
        }
    });
    
    // 触发计算
    calculate();
}

/**
 * 保存报价历史记录（写入 youzi_v2 SQLite，不再使用 localStorage）
 */
function saveQuoteHistory() {
    if (quoteError()) return;
    try {
        // 获取当前报价的所有数据
        var qcEl = document.getElementById('quote-customer-code');
        var qpEl = document.getElementById('quote-product-name');
        var qcVal = (qcEl && qcEl.value.trim()) || '00';
        var qpVal = (qpEl && qpEl.value.trim()) || '00';
        const quoteData = {
            id: generateQuoteId(),
            timestamp: formatQuoteHistoryDateTime(new Date()),
            
            // 基础信息
            customer: qcVal,
            productName: qpVal,
            address: (document.getElementById('address').value || '').toUpperCase(),
            postcode: document.getElementById('postcode').value || '',
            country: document.getElementById('country-select').value || '',
            deliveryMethod: document.getElementById('delivery-method-select').value || '',
            origin: document.getElementById('origin-select').value || '',
            
            // 货物信息
            quantity: parseFloat(document.getElementById('quantity').value) || 0,
            weight: parseFloat(document.getElementById('weight').value) || 0,
            volume: parseFloat(document.getElementById('volume').value) || 0,
            
            // 费用信息
            costRmb: parseFloat(document.getElementById('cost_rmb').value) || 0,
            profitRmb: parseFloat(document.getElementById('profit_rmb').value) || 0,
            priceRmb: parseFloat(document.getElementById('price_rmb').value) || 0,
            priceUsd: parseFloat(document.getElementById('price_usd').value) || 0,
            
            // 特殊选项
            isRemote: document.getElementById('remote-address').checked || false,
            hasResidential: document.getElementById('residential-check').checked || false,
            hasBattery: document.getElementById('battery_check').checked || false,
            isOverlength: document.getElementById('overlength_check')?.checked || false,
            overlengthFee: parseFloat(document.getElementById('overlength-input')?.value) || 0,
            overlengthQuantity: parseFloat(document.getElementById('overlength-quantity')?.value) || 0,
            isOversize: document.getElementById('oversize_check').checked || false,
            oversizeFee: parseFloat(document.getElementById('oversize-input').value) || 0,
            oversizeQuantity: parseFloat(document.getElementById('oversize-quantity').value) || 0,
            isOverweight: document.getElementById('overweight_check').checked || false,
            overweightFee: parseFloat(document.getElementById('overweight-input').value) || 0,
            overweightQuantity: parseFloat(document.getElementById('overweight-quantity').value) || 0,
            isMOQ: document.getElementById('MOQ').checked || false,
            moqValue: parseFloat(document.getElementById('moq-input').value) || 0,
            hasPickupFee: document.getElementById('pickup-fee-checkbox').checked || false,
            insuredValue: document.getElementById('insurance-fee-checkbox').checked
                ? document.getElementById('insured-value').valueAsNumber : null,
            insuranceRate: document.getElementById('insurance-fee-checkbox').checked
                ? document.getElementById('insurance-rate').valueAsNumber : 0.5,
            includeInsurance: document.getElementById('insurance-fee-checkbox').checked && document.getElementById('include-fee-insurance').checked,
            pickupFeeRmb: parseFloat(document.getElementById('pickup-fee').value) || 0,
            pickupFeeUsd: parseFloat(document.getElementById('pickup-fee-USD').value) || 0,
            hasDeliveryFee: document.getElementById('delivery-fee-checkbox')?.checked || false,
            deliveryFeeRmb: parseFloat(document.getElementById('delivery-fee')?.value) || 0,
            deliveryFeeUsd: parseFloat(document.getElementById('delivery-fee-USD')?.value) || 0,
            isDDU: document.getElementById('ddu_check').checked || false,
            isUSD: document.getElementById('USD_check').checked || false,
            
            // 计算结果
            chargeWeight: parseFloat(document.getElementById('chargeWeight').value) || 0,
            chargeCBM: parseFloat(document.getElementById('chargeCBM').value) || 0,
            volumeRatio: parseFloat(document.getElementById('volumeRatio').value) || 0,
            totalPriceUsd: parseFloat(document.getElementById('total_price_usd').value) || 0,
            totalPriceRmb: parseFloat(document.getElementById('total_price_rmb').value) || 0,
            unitPriceRmb: parseFloat(document.getElementById('unit_price').value) || 0,
            
            // 报价格式
            quoteType: document.getElementById('quote-type').value || '通用',
            notes: document.getElementById('notes').value || ''
        };

        fetch(YOUZI_V2_QUOTE_ORIGIN + '/api/quote-history/index', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(quoteData)
        })
            .then(function (res) {
                if (!res.ok) {
                    return res.json().then(
                        function (body) {
                            throw new Error((body && body.detail) || '保存失败');
                        },
                        function () {
                            throw new Error('保存失败');
                        }
                    );
                }
            })
            .catch(function (err) {
                console.error('保存报价历史记录失败:', err);
                if (typeof showToast === 'function') {
                    showToast('保存报价历史失败，请确认 youzi_v2 已启动（端口 3001）', 'error');
                }
            });
                
    } catch (error) {
        console.error('保存报价历史记录失败:', error);
    }
}

/**
 * 生成报价ID
 */
function generateQuoteId() {
    const now = new Date();
    const dateStr = now.getFullYear().toString() + 
                   (now.getMonth() + 1).toString().padStart(2, '0') + 
                   now.getDate().toString().padStart(2, '0');
    const timeStr = now.getHours().toString().padStart(2, '0') + 
                   now.getMinutes().toString().padStart(2, '0') + 
                   now.getSeconds().toString().padStart(2, '0');
    return `quote_${dateStr}_${timeStr}`;
}

/**
 * 加载报价历史记录
 */
function loadQuoteHistory() {
    refreshQuoteHistoryCache()
        .then(function (history) {
            renderQuoteHistoryTable(history);
            updateQuoteHistoryInfo(history.length);
        })
        .catch(function (error) {
            console.error('加载报价历史记录失败:', error);
            if (typeof showToast === 'function') {
                showToast('加载报价历史失败，请确认 youzi_v2 已启动（端口 3001）', 'error');
            }
        });
}

/**
 * 渲染报价历史记录表格
 */
function escapeQuoteHistoryText(value) {
    return String(value ?? '').replace(/[&<>"']/g, ch => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    })[ch]);
}

function renderQuoteHistoryTable(history, page = 1, pageSize = 10) {
    const tbody = document.getElementById('quoteHistoryTableBody');
    if (!tbody) return;
    
    tbody.innerHTML = '';
    
    if (history.length === 0) {
        tbody.innerHTML = '<tr><td colspan="9" class="text-center text-muted">暂无历史记录</td></tr>';
        return;
    }
    
    // 分页处理
    const startIndex = (page - 1) * pageSize;
    const endIndex = startIndex + pageSize;
    const pageData = history.slice(startIndex, endIndex);
    
    pageData.forEach(record => {
        const row = document.createElement('tr');
        // 构建费用显示信息
        let feeInfo = [];
        if (record.hasPickupFee && (record.pickupFeeRmb > 0 || record.pickupFeeUsd > 0)) {
            const fees = [];
            if (record.pickupFeeRmb > 0) fees.push(`¥${escapeQuoteHistoryText(record.pickupFeeRmb)}`);
            if (record.pickupFeeUsd > 0) fees.push(`$${escapeQuoteHistoryText(record.pickupFeeUsd)}`);
            feeInfo.push(`<span class="badge bg-info">提货费: ${fees.join(' / ')}</span>`);
        }
        if (record.hasDeliveryFee && (record.deliveryFeeRmb > 0 || record.deliveryFeeUsd > 0)) {
            const fees = [];
            if (record.deliveryFeeRmb > 0) fees.push(`¥${escapeQuoteHistoryText(record.deliveryFeeRmb)}`);
            if (record.deliveryFeeUsd > 0) fees.push(`$${escapeQuoteHistoryText(record.deliveryFeeUsd)}`);
            feeInfo.push(`<span class="badge bg-primary">派送费: ${fees.join(' / ')}</span>`);
        }
        if (record.isOverlength && record.overlengthFee > 0) {
            feeInfo.push(`<span class="badge bg-warning">超长: ¥${escapeQuoteHistoryText(record.overlengthFee)}/箱</span>`);
        }
        if (record.isOversize && record.oversizeFee > 0) {
            feeInfo.push(`<span class="badge bg-warning">超尺寸: ¥${escapeQuoteHistoryText(record.oversizeFee)}/箱</span>`);
        }
        if (record.isOverweight && record.overweightFee > 0) {
            feeInfo.push(`<span class="badge bg-danger">超重: ¥${escapeQuoteHistoryText(record.overweightFee)}/箱</span>`);
        }
        if (record.isMOQ && record.moqValue > 0) {
            feeInfo.push(`<span class="badge bg-secondary">MOQ: ${escapeQuoteHistoryText(record.moqValue)}kg</span>`);
        }
        
        // 构建运费、偏远、带电等状态信息
        let statusInfo = [];
        if (record.isRemote) {
            statusInfo.push(`<span class="badge bg-dark text-white" style="font-size: 0.7rem;">偏远</span>`);
        }
        if (record.hasResidential) {
            statusInfo.push(`<span class="badge bg-dark text-white" style="font-size: 0.7rem;">住宅</span>`);
        }
        if (record.hasBattery) {
            statusInfo.push(`<span class="badge bg-success text-white" style="font-size: 0.7rem;">带电</span>`);
        }
        if (record.isDDU) {
            statusInfo.push(`<span class="badge bg-primary text-white" style="font-size: 0.7rem;">DDU</span>`);
        }
        if (record.isUSD) {
            statusInfo.push(`<span class="badge bg-warning text-dark" style="font-size: 0.7rem;">USD</span>`);
        }
        
        const feeInfoHtml = feeInfo.join(' ');
        const statusInfoHtml = statusInfo.join(' ');
        
        row.innerHTML = `
            <td>${escapeQuoteHistoryText(normalizeQuoteHistoryTimestamp(record.timestamp))}</td>
            <td>${escapeQuoteHistoryText(record.address)}</td>
            <td>${escapeQuoteHistoryText(record.country)}</td>
            <td>${escapeQuoteHistoryText(record.quantity)}</td>
            <td>${escapeQuoteHistoryText(record.weight)}</td>
            <td>${escapeQuoteHistoryText(record.volume)}</td>
            <td>${escapeQuoteHistoryText(record.priceUsd)}</td>
            <td>
                <div style="font-weight: bold; font-size: 1.1rem; color: #dc3545; text-shadow: 1px 1px 2px rgba(0,0,0,0.1);">$${escapeQuoteHistoryText(record.totalPriceUsd)}</div>
                <div style="margin-top: 2px;">${statusInfoHtml}</div>
                <div style="margin-top: 2px;">${feeInfoHtml}</div>
            </td>
            <td>
                <button class="btn btn-sm btn-outline-primary" data-quote-action="load" title="加载到表单">
                    <i class="bi bi-arrow-clockwise"></i>
                </button>
                <button class="btn btn-sm btn-outline-danger" data-quote-action="delete" title="删除">
                    <i class="bi bi-trash"></i>
                </button>
            </td>
        `;
        row.querySelector('[data-quote-action="load"]').addEventListener('click', () => loadQuoteToForm(record.id));
        row.querySelector('[data-quote-action="delete"]').addEventListener('click', () => deleteQuoteHistory(record.id));
        tbody.appendChild(row);
    });
    
    // 更新分页信息
    updateQuoteHistoryPagination(history.length, page, pageSize);
}

/**
 * 更新报价历史记录信息
 */
function updateQuoteHistoryInfo(totalCount) {
    const infoElement = document.getElementById('quoteHistoryInfo');
    if (infoElement) {
        infoElement.textContent = `共 ${totalCount} 条记录`;
    }
}

/**
 * 更新报价历史记录分页
 */
function updateQuoteHistoryPagination(totalCount, currentPage, pageSize) {
    const totalPages = Math.ceil(totalCount / pageSize);
    const pageInfoElement = document.getElementById('quoteHistoryPageInfo');
    const prevBtn = document.getElementById('quoteHistoryPrev');
    const nextBtn = document.getElementById('quoteHistoryNext');
    
    if (pageInfoElement) {
        pageInfoElement.textContent = `第 ${currentPage} 页，共 ${totalPages} 页`;
    }
    
    if (prevBtn) {
        prevBtn.disabled = currentPage <= 1;
    }
    
    if (nextBtn) {
        nextBtn.disabled = currentPage >= totalPages;
    }
    
    // 保存当前分页状态
    window.currentQuoteHistoryPage = currentPage;
    window.currentQuoteHistoryPageSize = pageSize;
}

/**
 * 搜索报价历史记录
 */
function searchQuoteHistory() {
    const searchTerm = document.getElementById('quoteHistorySearch').value.toLowerCase();
    const countryFilter = document.getElementById('quoteHistoryCountry').value;
    const dateRange = document.getElementById('quoteHistoryDateRange').value;
    
    let history = window.quoteHistoryAll || [];
    
    // 应用筛选
    let filteredHistory = history.filter(record => {
        // 搜索词筛选
        const matchesSearch = !searchTerm || 
            record.address.toLowerCase().includes(searchTerm) ||
            record.postcode.toLowerCase().includes(searchTerm);
        
        // 国家筛选
        const matchesCountry = !countryFilter || record.country === countryFilter;
        
        // 日期筛选
        let matchesDate = true;
        if (dateRange !== 'all') {
            const recordDate = new Date(record.timestamp);
            const now = new Date();
            const daysDiff = (now - recordDate) / (1000 * 60 * 60 * 24);
            matchesDate = daysDiff <= parseInt(dateRange);
        }
        
        return matchesSearch && matchesCountry && matchesDate;
    });

    window.quoteHistoryPagedSource = filteredHistory;
    renderQuoteHistoryTable(filteredHistory, 1, 10);
    updateQuoteHistoryInfo(filteredHistory.length);
}

/**
 * 上一页
 */
function prevQuoteHistoryPage() {
    const currentPage = window.currentQuoteHistoryPage || 1;
    if (currentPage > 1) {
        const history = window.quoteHistoryPagedSource || window.quoteHistoryAll || [];
        renderQuoteHistoryTable(history, currentPage - 1, 10);
    }
}

/**
 * 下一页
 */
function nextQuoteHistoryPage() {
    const currentPage = window.currentQuoteHistoryPage || 1;
    const history = window.quoteHistoryPagedSource || window.quoteHistoryAll || [];
    const totalPages = Math.ceil(history.length / 10);
    
    if (currentPage < totalPages) {
        renderQuoteHistoryTable(history, currentPage + 1, 10);
    }
}

/**
 * 加载报价到表单
 */
function loadQuoteToForm(quoteId) {
    try {
        const history = window.quoteHistoryAll || [];
        const record = history.find(item => item.id === quoteId);
        
        if (!record) {
            showToast('未找到该报价记录', 'warning');
            return;
        }
        
        setQuoteSource("来自报价历史");
        document.getElementById('insurance-fee-checkbox').checked = record.insuredValue > 0;
        document.getElementById('insured-value').value = record.insuredValue ?? '';
        document.getElementById('insurance-rate').value = record.insuranceRate ?? 0.5;
        document.getElementById('include-fee-insurance').checked = !!record.includeInsurance;
        document.getElementById('quote-extra-info').value = (record.notes || '').match(/^== ([^\r\n]+)/)?.[1] || '';
        // 填充表单数据
        document.getElementById('address').value = record.address;
        document.getElementById('postcode').value = record.postcode;
        document.getElementById('country-select').value = record.country;
        document.getElementById('delivery-method-select').value = record.deliveryMethod;
        document.getElementById('origin-select').value = record.origin;
        var qcForm = document.getElementById('quote-customer-code');
        var qpForm = document.getElementById('quote-product-name');
        if (qcForm) {
            qcForm.value = record.customer != null && String(record.customer) !== '' ? record.customer : '00';
        }
        if (qpForm) {
            qpForm.value = record.productName != null && String(record.productName) !== '' ? record.productName : '00';
        }
        
        document.getElementById('quantity').value = record.quantity;
        document.getElementById('weight').value = record.weight;
        document.getElementById('volume').value = record.volume;
        
        document.getElementById('cost_rmb').value = record.costRmb;
        document.getElementById('profit_rmb').value = record.profitRmb;
        
        // 设置特殊选项
        document.getElementById('remote-address').checked = record.isRemote;
        document.getElementById('residential-check').checked = record.hasResidential || false;
        document.getElementById('battery_check').checked = record.hasBattery;
        const overlengthCheck = document.getElementById('overlength_check');
        if (overlengthCheck) {
            overlengthCheck.checked = record.isOverlength || false;
            document.getElementById('overlength-input').value = record.overlengthFee || 0;
            document.getElementById('overlength-quantity').value = record.overlengthQuantity || 0;
        }
        document.getElementById('oversize_check').checked = record.isOversize;
        document.getElementById('oversize-input').value = record.oversizeFee || 0;
        document.getElementById('oversize-quantity').value = record.oversizeQuantity || 0;
        document.getElementById('overweight_check').checked = record.isOverweight;
        document.getElementById('overweight-input').value = record.overweightFee || 0;
        document.getElementById('overweight-quantity').value = record.overweightQuantity || 0;
        document.getElementById('MOQ').checked = record.isMOQ;
        document.getElementById('moq-input').value = record.moqValue || 0;
        document.getElementById('pickup-fee-checkbox').checked = record.hasPickupFee;
        document.getElementById('pickup-fee').value = record.pickupFeeRmb || 0;
        document.getElementById('pickup-fee-USD').value = record.pickupFeeUsd || 0;
        const deliveryFeeCheckbox = document.getElementById('delivery-fee-checkbox');
        if (deliveryFeeCheckbox) {
            deliveryFeeCheckbox.checked = record.hasDeliveryFee || false;
            document.getElementById('delivery-fee').value = record.deliveryFeeRmb || 0;
            document.getElementById('delivery-fee-USD').value = record.deliveryFeeUsd || 0;
        }
        document.getElementById('ddu_check').checked = record.isDDU;
        document.getElementById('USD_check').checked = record.isUSD;
        
        // 触发各种输入框的显示/隐藏
        if (typeof toggleOverLengthFeeInput === 'function') toggleOverLengthFeeInput();
        toggleOverSizeFeeInput();
        toggleOverWeightFeeInput();
        toggleMOQInput();
        togglePickupFeeInput();
        if (typeof toggleDeliveryFeeInput === 'function') toggleDeliveryFeeInput();
        
        document.getElementById('quote-type').value = record.quoteType;
        document.getElementById('notes').value = record.notes;
        
        // 触发计算更新
        updateQuote();
        
        // 关闭模态框
        const modal = bootstrap.Modal.getInstance(document.getElementById('quoteHistoryModal'));
        if (modal) {
            modal.hide();
        }
        
        // 显示成功提示
        showToast('报价记录已加载到表单');
        
    } catch (error) {
        console.error('加载报价记录失败:', error);
        showToast('加载报价记录失败', 'error');
    }
}

/**
 * 删除报价历史记录
 */
function deleteQuoteHistory(quoteId) {
    if (!confirm('确定要删除这条报价记录吗？')) {
        return;
    }
    
    fetch(YOUZI_V2_QUOTE_ORIGIN + '/api/quote-history/' + encodeURIComponent(quoteId), { method: 'DELETE' })
        .then(function (res) {
            if (!res.ok) {
                throw new Error('删除失败');
            }
            loadQuoteHistory();
            showToast('报价记录已删除');
        })
        .catch(function () {
            showToast('删除报价记录失败', 'error');
        });
}

/**
 * 清空报价历史记录
 */
function clearQuoteHistory() {
    if (!confirm('确定要清空所有报价历史记录吗？此操作不可恢复！')) {
        return;
    }
    
    fetch(YOUZI_V2_QUOTE_ORIGIN + '/api/quote-history', { method: 'DELETE' })
        .then(function (res) {
            if (!res.ok) {
                throw new Error('清空失败');
            }
            loadQuoteHistory();
            showToast('所有报价历史记录已清空');
        })
        .catch(function (error) {
            console.error('清空报价历史记录失败:', error);
            showToast('清空报价历史记录失败', 'error');
        });
}

/**
 * 获取 Toast 图标 SVG
 */
function getToastIcon(type) {
    const icons = {
        success: `<svg width="20" height="20" viewBox="0 0 20 20" fill="none" xmlns="http://www.w3.org/2000/svg">
            <path d="M16.7071 5.29289C17.0976 5.68342 17.0976 6.31658 16.7071 6.70711L8.70711 14.7071C8.31658 15.0976 7.68342 15.0976 7.29289 14.7071L3.29289 10.7071C2.90237 10.3166 2.90237 9.68342 3.29289 9.29289C3.68342 8.90237 4.31658 8.90237 4.70711 9.29289L8 12.5858L15.2929 5.29289C15.6834 4.90237 16.3166 4.90237 16.7071 5.29289Z" fill="white"/>
        </svg>`,
        error: `<svg width="20" height="20" viewBox="0 0 20 20" fill="none" xmlns="http://www.w3.org/2000/svg">
            <circle cx="10" cy="10" r="9" fill="white"/>
            <path d="M6 6L14 14M14 6L6 14" stroke="#dc3545" stroke-width="2" stroke-linecap="round"/>
        </svg>`,
        warning: `<svg width="20" height="20" viewBox="0 0 20 20" fill="none" xmlns="http://www.w3.org/2000/svg">
            <path d="M10 2L2 18H18L10 2Z" fill="white"/>
            <path d="M10 7V11M10 15H10.01" stroke="#ffc107" stroke-width="1.5" stroke-linecap="round"/>
        </svg>`,
        info: `<svg width="20" height="20" viewBox="0 0 20 20" fill="none" xmlns="http://www.w3.org/2000/svg">
            <circle cx="10" cy="10" r="9" fill="white"/>
            <path d="M10 6V10M10 14H10.01" stroke="#0dcaf0" stroke-width="1.5" stroke-linecap="round"/>
        </svg>`
    };
    return icons[type] || icons.success;
}

/**
 * 显示提示信息
 */
function showToast(message, type = 'success') {
    const toastElement = document.getElementById('copyToast');
    const toastMessage = document.getElementById('toastMessage');
    const toastIcon = document.getElementById('toastIcon');
    
    if (toastElement && toastMessage && toastIcon) {
        // 设置消息内容
        toastMessage.textContent = message;
        
        // 设置图标和类型
        toastIcon.innerHTML = getToastIcon(type);
        // 移除所有类型类，然后添加当前类型
        toastIcon.classList.remove('success', 'error', 'warning', 'info');
        toastIcon.classList.add(type);
        
        // 清除之前的淡出动画类
        toastElement.classList.remove('fade-out');
        
        // 显示弹窗
        toastElement.style.display = 'block';
        
        // 3秒后自动隐藏
        setTimeout(() => {
            toastElement.classList.add('fade-out');
            setTimeout(() => {
                toastElement.style.display = 'none';
            }, 300);
        }, 3000);
    }
}

// 页面加载完成后初始化报价历史记录功能
document.addEventListener('DOMContentLoaded', function() {
    // 初始化成本提示功能
    initCostTooltip();
    
    // 初始化提货费提示功能
    initPickupFeeTooltip();
    
    // 监听报价历史记录模态框的显示事件
    const quoteHistoryModal = document.getElementById('quoteHistoryModal');
    if (quoteHistoryModal) {
        quoteHistoryModal.addEventListener('shown.bs.modal', function() {
            loadQuoteHistory();
        });
    }
    
    // 监听搜索框的回车事件
    const searchInput = document.getElementById('quoteHistorySearch');
    if (searchInput) {
        searchInput.addEventListener('keypress', function(e) {
            if (e.key === 'Enter') {
                searchQuoteHistory();
            }
        });
    }
});
// ==================== 智能批量报价功能 ====================

/**
 * 批量报价数据
 */
let batchQuoteData = {
    boxSpec: null,
    addressDistribution: [],
    results: []
};

/**
 * 解析箱规信息
 */
const batchAddressCargo = [];

function batchUsesMultiSpec() {
    return document.getElementById('batch-multi-spec').checked;
}

function invalidateBatch(message = '') {
    batchQuoteData.results = [];
    const table = document.getElementById('batch-quote-tables-container');
    table.replaceChildren();
    table.style.display = 'none';
    document.getElementById('batch-export').disabled = true;
    document.getElementById('batch-quote-empty-state').style.display = message ? 'none' : 'block';
    document.getElementById('batch-feedback').textContent = message;
    if (document.getElementById('toastMessage').textContent === '批量报价生成完成') {
        document.getElementById('copyToast').style.display = 'none';
    }
}

function batchError(reason) {
    invalidateBatch(reason + '，结果不可用');
    showToast(reason, 'warning');
}

function batchChanged() {
    if (batchQuoteData.results.length || document.getElementById('batch-feedback').textContent) {
        invalidateBatch('输入已变更，请重新生成报价');
    }
}

function toggleBatchMultiSpec() {
    invalidateBatch();
    const multi = batchUsesMultiSpec();
    document.getElementById('batch-multi-editor').hidden = !multi;
    if (multi) renderBatchMatrix();
    for (const id of ['batch-box-spec', 'batch-address-distribution']) {
        document.getElementById(id).closest('.mb-3').hidden = multi;
    }
    if (!multi) { parseBatchBoxSpec(); parseBatchAddressDistribution(); }
}

const batchMatrix = {validationRequested: false, addresses: ['', ''], rows: [{values: ['', '', '', ''], quantities: ['', '']}]};

function addBatchMatrixRow() {
    batchMatrix.rows.push({values: ['', '', '', ''], quantities: batchMatrix.addresses.map(() => '')});
    renderBatchMatrix();
}
function addBatchMatrixAddress() {
    batchMatrix.addresses.push('');
    batchMatrix.rows.forEach(row => row.quantities.push(''));
    renderBatchMatrix();
}
function batchMatrixAction(label, action, danger = false) {
    const button = document.createElement('button');
    button.type = 'button';
    // 连续录入时 Tab 只在表格输入框间移动，操作按钮仍可鼠标点击。
    button.tabIndex = -1;
    button.className = `btn btn-sm ${danger ? 'btn-outline-danger' : 'btn-outline-primary'} batch-matrix-action`;
    button.textContent = label;
    button.title = label === '×' ? '删除此项' : label;
    button.setAttribute('aria-label', button.title);
    button.onclick = action;
    return button;
}
function parseBatchRecognition(raw) {
    const lines = raw.trim().split(/\r?\n|\||== (?:LCL|Air) Load Item/).map(line => line.trim()).filter(Boolean);
    const specs = [];
    for (const [index, line] of lines.entries()) {
        if (index === 0 && /^(?:箱数|数量|重量|quantity|qty)(?:\s|$)/i.test(line)) continue;
        if (/[-−]\s*\d/.test(line)) throw Error('第' + (index + 1) + '行不能有负数');
        const excel = parseExcelTsvBoxPaste(line, undefined, false);
        if (excel && excel.length === 1) { specs.push(excel[0]); continue; }
        const dims = line.match(/(\d+(?:\.\d+)?)\s*(?:cm\s*)?[*xX×хХ]\s*(\d+(?:\.\d+)?)\s*(?:cm\s*)?[*xX×хХ]\s*(\d+(?:\.\d+)?)\s*(cm|mm|m|米|inch|in|英寸)?/i);
        const weight = line.match(/(\d+(?:\.\d+)?)\s*(kgs?|lbs?|磅)/i);
        if (!dims || !weight) throw Error(`第${index + 1}行无法识别尺寸或重量`);
        const unit = (dims[4] || 'cm').toLowerCase();
        const scale = ['inch','in','英寸'].includes(unit) ? 2.54 : unit === 'mm' ? 0.1 : ['m','米'].includes(unit) ? 100 : 1;
        const w = Number(weight[1]) * (/^(lb|磅)/i.test(weight[2]) ? 0.453592 : 1);
        const values = dims.slice(1,4).map(value => Math.ceil(Number(value) * scale));
        if (w <= 0 || values.some(value => value <= 0)) throw Error(`第${index + 1}行重量或尺寸无效`);
        specs.push({weight:Number(w.toFixed(2)),length:values[0],width:values[1],height:values[2]});
    }
    if (!specs.length) throw Error('请先输入箱规');
    return specs;
}
function recognizeBatchMatrixSpecs() {
    try {
        const specs = parseBatchRecognition(document.getElementById('batch-matrix-recognition').value);
        const rows = specs.map(spec => ({values:[spec.weight, Math.ceil(spec.length), Math.ceil(spec.width), Math.ceil(spec.height)].map(String), quantities:batchMatrix.addresses.map(() => '')}));
        if (batchMatrix.rows.length === 1 && batchMatrix.rows[0].values.every(value => value === '') && batchMatrix.rows[0].quantities.every(value => value === '')) batchMatrix.rows = [];
        batchMatrix.rows.push(...rows);
        renderBatchMatrix();
        showToast(`已追加${rows.length}项箱规，请填写各地址分配箱数`, 'success');
    } catch (error) { showToast(error.message, 'warning'); }
}

function renderBatchMatrix() {
    const container = document.getElementById('batch-matrix-container');
    container.replaceChildren();
    const table = document.createElement('table');
    table.className = 'table table-bordered batch-matrix-table mb-0';
    table.style.width = `${400 + batchMatrix.addresses.length * 148 + 110}px`;
    const cols = document.createElement('colgroup');
    for (let c = 0; c < 5 + batchMatrix.addresses.length; c++) {
        const col = document.createElement('col'); col.style.width = (c < 4 ? 100 : c < 4 + batchMatrix.addresses.length ? 148 : 110) + 'px'; cols.append(col);
    }
    table.append(cols);
    const head = table.createTHead().insertRow();
    ['重量 kg', '长 cm', '宽 cm', '高 cm'].forEach(label => {
        const th = document.createElement('th'); th.textContent = label; head.append(th);
    });
    batchMatrix.addresses.forEach((address, index) => {
        const th = document.createElement('th');
        const input = document.createElement('input');
        input.className = 'form-control form-control-sm'; input.value = address;
        input.placeholder = `地址${index + 1}仓码`;
        input.setAttribute('aria-label', `地址${index + 1}仓码`);
        input.oninput = () => {batchMatrix.addresses[index] = input.value.trim().toUpperCase(); updateBatchMatrix();};
        const postcode = document.createElement('small');
        postcode.className = 'batch-matrix-postcode d-block text-muted mt-1';
        const remove = batchMatrixAction('×', () => {
            if (batchMatrix.addresses.length <= 1) return showToast('至少保留一个地址列', 'warning');
            batchMatrix.addresses.splice(index, 1);
            batchMatrix.rows.forEach(row => row.quantities.splice(index, 1));
            renderBatchMatrix();
        }, true);
        remove.title = `删除地址${index + 1}`; remove.setAttribute('aria-label', remove.title);
        const addressHeading = document.createElement('div'); addressHeading.className = 'batch-matrix-address-heading';
        addressHeading.append(input, remove);
        th.append(addressHeading, postcode); head.append(th);
    });
    const totalHead = document.createElement('th');
    const add = batchMatrixAction('＋', addBatchMatrixAddress);
    add.title = '添加地址列'; add.setAttribute('aria-label', add.title);
    totalHead.append('合计', add); head.append(totalHead);
    const body = table.createTBody();
    batchMatrix.rows.forEach((row, r) => {
        const tr = body.insertRow();
        [...row.values, ...row.quantities].forEach((value, c) => {
            const td = tr.insertCell(), input = document.createElement('input');
            input.type = 'number'; input.min = '0'; input.step = c < 4 ? 'any' : '1';
            input.className = 'form-control form-control-sm'; input.value = value;
            input.setAttribute('aria-label', `箱规${r + 1} ${c < 4 ? ['重量','长','宽','高'][c] : '地址' + (c - 3) + '箱数'}`);
            input.oninput = () => {const raw = input.validity.badInput ? 'invalid' : input.value; if(c < 4) row.values[c] = raw; else row.quantities[c - 4] = raw; updateBatchMatrix();};
            td.append(input);
        });
        const operations = tr.insertCell();
        const total = document.createElement('div'); total.className = 'batch-matrix-row-total';
        const remove = batchMatrixAction('×', () => {
            if (batchMatrix.rows.length <= 1) return showToast('至少保留一行箱规', 'warning');
            batchMatrix.rows.splice(r, 1); renderBatchMatrix();
        }, true);
        remove.title = `删除箱规${r + 1}`; remove.setAttribute('aria-label', remove.title);
        const actions = document.createElement('div'); actions.className = 'batch-matrix-row-actions';
        actions.append(total, remove); operations.append(actions);
    });
    const foot = table.createTFoot().insertRow();
    const label = foot.insertCell(); label.colSpan = 4; label.textContent = '地址合计（箱数 / 实重 / 体积）';
    batchMatrix.addresses.forEach(() => {foot.insertCell().className = 'batch-matrix-address-total';});
    foot.insertCell();
    const addRow = table.tFoot.insertRow().insertCell();
    addRow.colSpan = 5 + batchMatrix.addresses.length;
    addRow.className = 'batch-matrix-add-row';
    addRow.append(batchMatrixAction('＋ 添加箱规', addBatchMatrixRow));
    container.append(table); updateBatchMatrix();
}
function updateBatchMatrix() {
    const errors = [];
    batchAddressCargo.length = 0;
    const seen = new Set();
    batchMatrix.addresses.forEach((address, c) => {
        const specs = [];
        if (!/^[A-Z0-9-]+$/.test(address) || seen.has(address)) errors.push(`地址${c + 1}仓码无效或重复`);
        seen.add(address);
        const postal = Object.values(addressByCountry).map(map => map[address]).find(Boolean);
        document.querySelectorAll('.batch-matrix-postcode')[c].textContent = postal ? `邮编 ${postal}` : address ? '未识别，请核对仓码' : '填写仓码';
        batchMatrix.rows.forEach((row, r) => {
            const values = row.values.map(Number), raw = row.quantities[c], q = raw === '' ? 0 : Number(raw);
            const active = row.values.some(v => v !== '') || row.quantities.some(v => v !== '');
            const validSpec = values.every(v => Number.isFinite(v) && v > 0);
            if (active && !validSpec) errors.push(`箱规${r + 1}重量或尺寸无效`);
            if (!Number.isSafeInteger(q) || q < 0) errors.push('箱规第' + (r + 1) + '行 · ' + (address || '地址' + (c + 1)) + ' 箱数须为非负整数');
            if (validSpec && Number.isSafeInteger(q) && q > 0) specs.push({weight:values[0],length:values[1],width:values[2],height:values[3],quantity:q});
        });
        batchAddressCargo.push({address, specs, valid:true});
        const total = summarizeBatchCargo(specs, 'Sea truck');
        document.querySelectorAll('.batch-matrix-address-total')[c].textContent = `${total.quantity}箱 / ${total.totalWeight}kg / ${total.totalVolume}cbm`;
    });
    document.querySelectorAll('.batch-matrix-row-total').forEach((cell, r) => {
        const quantities = batchMatrix.rows[r].quantities.map(Number);
        cell.textContent = quantities.every(q => Number.isSafeInteger(q) && q >= 0)
            ? quantities.reduce((sum, q) => sum + q, 0) + '箱' : '—';
    });
    const table = document.querySelector('.batch-matrix-table');
    table.querySelectorAll('thead input').forEach((input, c) => input.classList.toggle('is-invalid', (batchMatrix.validationRequested || batchMatrix.addresses[c] !== '') && (!/^[A-Z0-9-]+$/.test(batchMatrix.addresses[c]) || batchMatrix.addresses.indexOf(batchMatrix.addresses[c]) !== c)));
    table.querySelectorAll('tbody tr').forEach((tr,r) => tr.querySelectorAll('input').forEach((input,c) => {
        const row = batchMatrix.rows[r], active = row.values.some(v => v !== '') || row.quantities.some(v => v !== '');
        const n = input.validity.badInput ? NaN : Number(input.value);
        input.classList.toggle('is-invalid', c < 4 ? active && (batchMatrix.validationRequested || input.value !== '') && (!Number.isFinite(n) || n <= 0) : !Number.isSafeInteger(n) || n < 0);
    }));
    if (!batchAddressCargo.some(item => item.specs.length)) errors.push('请录入箱规并分配箱数');
    batchAddressCargo.forEach(item => item.valid = errors.length === 0);
    const status = document.getElementById('batch-matrix-status');
    const showErrors = errors.length && (batchMatrix.validationRequested ||
        errors.some(error => error.includes('非负整数')) || table.querySelector('.is-invalid'));
    status.textContent = showErrors ? [...new Set(errors)].join('；') + '。结果不可用' :
        errors.length ? '空白箱数按 0 处理' : '分配已就绪';
    status.classList.toggle('text-danger', !!showErrors);
    if (errors.length) {
        invalidateBatch();
    } else if (batchQuoteData.results.length) {
        generateBatchQuote(true);
    }
}

function pasteBatchMatrix() {
    const lines = document.getElementById('batch-matrix-paste').value.trim().split(/\r?\n/).map(line => line.split('\t').map(cell => cell.trim()));
    if (lines.length < 2 || lines[0].length < 5 || lines.some(row => row.length !== lines[0].length)) return showToast('请粘贴含表头的完整 Excel 分配表，各行列数需一致', 'warning');
    batchMatrix.addresses = lines[0].slice(4).map(value => value.toUpperCase());
    batchMatrix.rows = lines.slice(1).map(row => ({values:row.slice(0,4), quantities:row.slice(4)}));
    renderBatchMatrix();
}

function summarizeBatchCargo(specs, channel) {
    const isAir = channel.includes('Air') && channel.includes('express');
    const minimum = isAir ? 10 : channel.includes('express') ? 12 : 0;
    const divisor = channel === 'Express' ? 5000 : 6000;
    let quantity = 0, totalWeight = new Decimal(0);
    let actual = new Decimal(0), billingVolume = new Decimal(0), expressVolume = new Decimal(0), totalBoxVolume = new Decimal(0);
    for (const spec of specs) {
        const q = new Decimal(spec.quantity), w = new Decimal(spec.weight);
        const volume = new Decimal(spec.length).mul(spec.width).mul(spec.height);
        quantity += spec.quantity;
        totalWeight = totalWeight.add(w.mul(q));
        totalBoxVolume = totalBoxVolume.add(volume.mul(q));
        const seaNeedsMinimum = w.lt(12) && volume.lt(12 * divisor) && (w.gt(0) || volume.gt(0));
        const actualPerBox = isAir || seaNeedsMinimum ? Decimal.max(w, minimum) : w;
        actual = actual.add(actualPerBox.mul(q));
        // 与箱规计算器一致：累计体积后只除一次，避免循环小数在整数边界多进一公斤。
        billingVolume = billingVolume.add(Decimal.max(volume, isAir ? divisor * minimum : 0).mul(q));
        expressVolume = expressVolume.add(Decimal.max(w.mul(divisor), volume).mul(q));
    }
    return {quantity, totalWeight, totalVolume: totalBoxVolume.div(1000000), dimensionWeight: totalBoxVolume.div(divisor),
        chargeWeight: (channel === 'Express' ? expressVolume : Decimal.max(actual.mul(divisor), billingVolume)).div(divisor).ceil()};
}

function prepareBatchMultiSpec() {
    if (!batchAddressCargo.length || batchAddressCargo.some(item => !item.valid)) {
        batchMatrix.validationRequested = true;
        updateBatchMatrix();
        showToast('请检查标红的仓码、箱规与分配数量', 'warning');
        return false;
    }
    const all = batchAddressCargo.flatMap(item => item.specs);
    const totals = summarizeBatchCargo(all, 'Sea truck');
    batchQuoteData.addressDistribution = batchAddressCargo.filter(item => item.specs.length).map(item => ({address: item.address,
        quantity: item.specs.reduce((sum, spec) => sum + spec.quantity, 0), specs: item.specs.map(spec => ({...spec}))}));
    batchQuoteData.boxSpec = {totalQuantity: totals.quantity, weight: totals.totalWeight.div(totals.quantity).toNumber(),
        volume: totals.totalVolume.div(totals.quantity).toNumber(), rawVolume: totals.totalVolume};
    return true;
}

function parseBatchBoxSpec() {
    batchChanged();
    let input = document.getElementById('batch-box-spec').value.trim();
    if (!input) {
        batchQuoteData.boxSpec = null;
        return '请先输入箱规信息';
    }
    
    if (invalidCargoText(input)) {
        batchQuoteData.boxSpec = null;
        return '重量和尺寸须大于 0，箱数须为正整数';
    }
    // 预处理：去掉.00和cm，简化识别
    // 去掉 .00（但保留其他小数，如 .5）
    input = input.replace(/\.00(?=\D|$)/g, '');
    // 去掉 cm（不区分大小写，保留空格）
    input = input.replace(/\s*cm\s*/gi, ' ');
    
    // 使用更灵活的正则表达式解析箱规信息
    // 支持多种格式：45*45*50 10KG 50CTNS、45x45x50 10kg 50箱、90*35*35 cm 等
    const dimensionRegex = /(\d+(?:\.\d+)?)\s*[*xX×хХ]\s*(\d+(?:\.\d+)?)\s*[*xX×хХ]\s*(\d+(?:\.\d+)?)\s*(cm|mm|MM|m|M|米|inch|in|英寸)?/i;
    const weightRegex = /([\d.]+)\s*(kg|kgs|lb|lbs|磅)/i;
    const quantityRegex = /(\d+(?:\.\d+)?)\s*(X|\s*)\s*(BOX|BOXES|Boxs|CARTON|CARTONS|ctn|ctns|件|箱|pal|pallets|托)/i;
    
    // 提取尺寸信息
    const dimensionMatch = input.match(dimensionRegex);
    let length = 0, width = 0, height = 0;
    if (dimensionMatch) {
        length = parseFloat(dimensionMatch[1]);
        width = parseFloat(dimensionMatch[2]);
        height = parseFloat(dimensionMatch[3]);
        const unit = (dimensionMatch[4] || '').toLowerCase();
        
        // 如果是英寸单位，转换为厘米
        if (unit === 'inch' || unit === 'in' || unit === '英寸') {
            length *= 2.54;
            width *= 2.54;
            height *= 2.54;
        }
        // 如果是毫米单位，转换为厘米
        else if (unit === 'mm') {
            length /= 10;
            width /= 10;
            height /= 10;
        }
        // 如果是米单位，转换为厘米
        else if (unit === 'm' || unit === '米') {
            length *= 100;
            width *= 100;
            height *= 100;
        }
    }
    
    // 提取重量信息
    const weightMatch = input.match(weightRegex);
    let weight = 0;
    if (weightMatch) {
        weight = parseFloat(weightMatch[1]);
        const unit = (weightMatch[2] || '').toLowerCase();
        
        // 如果是磅单位，转换为千克
        if (unit === 'lb' || unit === 'lbs' || unit === '磅') {
            weight *= 0.453592;
        }
    }
    
    // 提取箱数信息
    const quantityMatch = input.match(quantityRegex);
    let totalQuantity = 0;
    if (quantityMatch) {
        totalQuantity = Number(quantityMatch[1]);
    }
    
    // 验证是否成功解析了所有必要信息
    if ([length,width,height,weight,totalQuantity].every(n => Number.isFinite(n) && n > 0) && Number.isSafeInteger(totalQuantity)) {
        const volume = (length * width * height) / 1000000; // 转换为cbm
        
        batchQuoteData.boxSpec = {
            length: length,
            width: width,
            height: height,
            weight: weight,
            volume: volume,
            rawVolume: new Decimal(length).mul(width).mul(height).mul(totalQuantity).div(1000000),
            totalQuantity: totalQuantity
        };
        
    } else {
        batchQuoteData.boxSpec = null;
        if (!dimensionMatch) return '请填写完整的长×宽×高';
        if (!length || !width || !height) return (!length ? '长' : !width ? '宽' : '高') + '须大于 0';
        return !weight ? '单箱实重须大于 0' : '箱数须为正整数';
    }
}

function parseBatchAddressDistribution() {
    batchChanged();
    batchQuoteData.addressDistribution = [];
    const input = document.getElementById('batch-address-distribution').value.trim();
    if (!input) return '请先输入地址分配';
    const distribution = [];
    for (const [i, pair] of input.split('|').entries()) {
        const match = pair.trim().match(/^([A-Z0-9-]+)\s+(\d+)\s*(?:CTNS?|箱)?$/i);
        if (!match || !Number.isSafeInteger(Number(match[2])) || Number(match[2]) < 1) {
            return '第' + (i + 1) + '个地址请填写仓码和正整数箱数';
        }
        distribution.push({address:match[1].toUpperCase(), quantity:Number(match[2])});
    }
    batchQuoteData.addressDistribution = distribution;
}

/**
 * 获取选中的渠道
 */
function getSelectedChannels() {
    const checkboxes = document.querySelectorAll('input[type="checkbox"][value*="truck"], input[type="checkbox"][value*="express"]');
    const selectedChannels = [];
    checkboxes.forEach(checkbox => {
        if (checkbox.checked) {
            selectedChannels.push(checkbox.value);
        }
    });
    return selectedChannels;
}

/**
 * 检查是否需要显示发货区域选择
 */
function checkShippingRegionVisibility() {
    const selectedChannels = getSelectedChannels();
    const hasExpressChannel = selectedChannels.some(channel => 
        channel === 'Sea express' || channel === 'Fast sea express' || channel === 'Air express' || channel === 'ZIM sea express'
    );
    
    const regionContainer = document.getElementById('batch-shipping-region-container');
    if (regionContainer) {
        regionContainer.style.display = hasExpressChannel ? 'block' : 'none';
    }
}

/**
 * 添加渠道选择事件监听器
 */
function addChannelSelectionListeners() {
    const checkboxes = document.querySelectorAll('input[type="checkbox"][value*="truck"], input[type="checkbox"][value*="express"]');
    checkboxes.forEach(checkbox => {
        checkbox.addEventListener('change', checkShippingRegionVisibility);
    });
}

/**
 * 获取渠道徽章样式
 */
function getChannelBadgeClass(channel) {
    switch(channel) {
        case 'Sea truck':
            return 'bg-primary';
        case 'Fast sea truck':
            return 'bg-info';
        case 'Sea express':
            return 'bg-success';
        case 'Fast sea express':
            return 'bg-warning';
        case 'Air express':
            return 'bg-danger';
        default:
            return 'bg-secondary';
    }
}

/**
 * 获取邮编颜色编码
 */
function getPostcodeColorClass(postcode, channel) {
    if (channel !== 'Sea express' && channel !== 'Fast sea express' && channel !== 'Air express' && channel !== 'ZIM sea express') {
        return '';
    }
    
    if (!postcode || postcode.length === 0) {
        return '';
    }
    
    const firstDigit = postcode.charAt(0);
    switch(firstDigit) {
        case '0':
        case '1':
        case '2':
        case '3':
            return 'text-danger fw-bold'; // 红色
        case '4':
        case '5':
        case '6':
        case '7':
            return 'text-warning fw-bold'; // 黄色
        case '9':
            if (postcode.startsWith('96') || postcode.startsWith('97') || postcode.startsWith('98') || postcode.startsWith('99')) {
                return 'text-info fw-bold'; // 蓝色
            }
            return 'text-primary fw-bold'; // 默认蓝色
        case '8':
        case '9':
            return 'text-primary fw-bold'; // 蓝色
        default:
            return '';
    }
}

/**
 * 检查邮编是否为偏远地区
 */
function isRemotePostcode(postcode) {
    if (!postcode || !window.remotePostcodes) {
        return false;
    }
    return window.remotePostcodes.includes(postcode);
}

/**
 * 获取地址显示内容（偏远地区添加图标）
 */
function getAddressDisplayContent(address, postcode, channel) {
    if (channel !== 'Sea express' && channel !== 'Fast sea express' && channel !== 'Air express' && channel !== 'ZIM sea express') {
        return `<span class="fw-bold">${address}</span>`;
    }
    
    if (isRemotePostcode(postcode)) {
        return `<span class="position-relative fw-bold">
                    <i class="bi bi-geo-alt-fill text-danger position-absolute" style="top: -2px; left: -12px; font-size: 0.8rem;" title="偏远地区"></i>
                    ${address}
                </span>`;
    }
    
    return `<span class="fw-bold">${address}</span>`;
}

/**
 * 生成批量报价
 */
function generateBatchQuote(automatic = false) {
    invalidateBatch();
    if (batchUsesMultiSpec()) {
        if (!prepareBatchMultiSpec()) return;
    } else {
        const reason = parseBatchBoxSpec() || parseBatchAddressDistribution();
        if (reason || !batchQuoteData.boxSpec) return batchError(reason || '请先输入箱规信息');
    }

    // 验证总箱数是否匹配
    const totalDistributedQuantity = batchQuoteData.addressDistribution.reduce((sum, item) => sum + item.quantity, 0);
    if (totalDistributedQuantity !== batchQuoteData.boxSpec.totalQuantity) {
        batchError(`总箱数不匹配！箱规中总箱数：${batchQuoteData.boxSpec.totalQuantity}，分配箱数：${totalDistributedQuantity}`);
        return;
    }
    
    // 获取当前选择的渠道和发货地
    const selectedChannels = getSelectedChannels();
    const origin = document.getElementById('origin-select').value;
    const country = document.getElementById('country-select').value;
    
    if (selectedChannels.length === 0) {
        batchError('请至少选择一个渠道');
        return;
    }
    
    if (!origin) {
        batchError('请先选择发货地');
        return;
    }
    
    // 检查是否需要发货区域
    const hasExpressChannel = selectedChannels.some(channel => 
        channel === 'Sea express' || channel === 'Fast sea express' || channel === 'Air express' || channel === 'ZIM sea express'
    );
    
    if (hasExpressChannel) {
        const shippingRegion = document.getElementById('batch-shipping-region').value;
        if (!shippingRegion) {
            batchError('请选择发货区域');
            return;
        }
    }
    
    // 生成每个地址和每个渠道的报价
    const results = [];
    batchQuoteData.addressDistribution.forEach(item => {
        const specs = item.specs || [{...batchQuoteData.boxSpec, quantity: item.quantity}];
        const profit = new Decimal(document.getElementById('batch-profit').value || 0);

        // 遍历所有国家查找匹配
        let matchedCountry = "美国"; // 默认国家
        let postcode = "";

        for (const [country, postalMap] of Object.entries(addressByCountry)) {
            if (postalMap[item.address]) {
                matchedCountry = country;
                postcode = postalMap[item.address];
                break; // 找到后立即退出循环
            }
        }
        
        // 为每个选中的渠道生成报价
        selectedChannels.forEach(channel => {
            const {totalWeight, totalVolume, chargeWeight, dimensionWeight} = summarizeBatchCargo(specs, channel);
            // 计算成本
            let unitCostRMB;
            
            // 对于Sea/Air express类渠道，使用showCost函数计算
            if (channel === 'Sea express' || channel === 'Fast sea express' || channel === 'Air express' || channel === 'ZIM sea express') {
                const shippingRegion = document.getElementById('batch-shipping-region').value;
                const withBattery = false; // 默认不带电池
                unitCostRMB = showCost(shippingRegion, matchedCountry, channel, postcode, chargeWeight, withBattery) || 0;
            } else if (seaTruckPrice[item.address + (channel === 'Fast sea truck' ? ' Fast' : '')] !== undefined) {
                unitCostRMB = seaTruckPrice[item.address + (channel === 'Fast sea truck' ? ' Fast' : '')];
            } else {
                unitCostRMB = 0;
            }
            
            // 计算利润和报价
            const unitProfitRMB = new Decimal(profit);
            const unitPriceRMB = new Decimal(unitCostRMB).plus(unitProfitRMB);
            const unitPrice = new Decimal(unitPriceRMB).div(new Decimal(exchange_rate)).toFixed(2); //转换成美元
            const totalPrice = new Decimal(unitPrice).mul(new Decimal(chargeWeight)); // 使用计费重计算总价
            const transitTime = getTransitTime(matchedCountry, channel, postcode, item.address);
        
        results.push({
            address: item.address,
            postcode: postcode,
                channel: channel,
            quantity: item.quantity,
            boxSpecs: specs.map(spec => ({...spec})),
            dimensionWeight,
            singleWeight: totalWeight.div(item.quantity).toNumber(),
            singleVolume: totalVolume.div(item.quantity).toNumber(),
            totalWeight: totalWeight,
            totalVolume: totalVolume,
            chargeWeight: chargeWeight,
                unitCostRMB: unitCostRMB, // 成本RMB
                unitProfitRMB: unitProfitRMB.toNumber(), // 利润RMB
                unitPriceRMB: unitPriceRMB.toNumber(), // 报价RMB
                unitPrice: unitPrice, // 报价USD
            totalPrice: totalPrice,
            transitTime: transitTime
            });
        });
    });
    
    batchQuoteData.results = results;
    renderBatchQuoteTable();
    
    // 显示表格，隐藏空状态
    document.getElementById('batch-quote-tables-container').style.display = 'block';
    document.getElementById('batch-quote-empty-state').style.display = 'none';
    
    document.getElementById('batch-export').disabled = false;
    if (!automatic) showToast('批量报价生成完成', 'success');
}

/**
 * 渲染批量报价表格
 */
function renderBatchQuoteTable() {
    const container = document.getElementById('batch-quote-tables-container');
    container.innerHTML = '';
    
    // 按渠道分组
    const channelGroups = {};
    batchQuoteData.results.forEach((item, index) => {
        if (!channelGroups[item.channel]) {
            channelGroups[item.channel] = [];
        }
        channelGroups[item.channel].push({...item, originalIndex: index});
    });
    
    // 为每个渠道创建独立的折叠面板
    const channelKeys = Object.keys(channelGroups);
    channelKeys.forEach((channel, index) => {
        const items = channelGroups[channel];
        const channelId = channel.toLowerCase().replace(/\s+/g, '-');
        const isFirst = index === 0; // 第一个渠道默认展开
        
        // 计算该渠道的汇总数据
        let totalQuantity = new Decimal(0);
        let totalWeight = new Decimal(0);
        let totalVolume = new Decimal(0);
        let totalPrice = new Decimal(0);
        let totalCost = new Decimal(0);
        let totalProfit = new Decimal(0);
        let totalChargeWeight = new Decimal(0);
        let addressCount = 0;
        
        items.forEach(item => {
            totalQuantity = totalQuantity.plus(new Decimal(item.quantity));
            totalWeight = totalWeight.plus(new Decimal(item.totalWeight));
            totalVolume = totalVolume.plus(new Decimal(item.totalVolume));
            totalPrice = totalPrice.plus(new Decimal(item.totalPrice));
            totalCost = totalCost.plus(new Decimal(item.unitCostRMB).mul(new Decimal(item.chargeWeight)));
            totalProfit = totalProfit.plus(new Decimal(item.unitProfitRMB).mul(new Decimal(item.chargeWeight)));
            totalChargeWeight = totalChargeWeight.plus(new Decimal(item.chargeWeight));
        });
        
        // 计算地址数量（去重）
        const uniqueAddresses = new Set(items.map(item => item.address));
        addressCount = uniqueAddresses.size;
        
        // 计算成本利润率
        const profitRate = totalCost.isZero() ? null : totalProfit.div(totalCost).mul(100);
        
        // 创建折叠面板
        const collapseItem = document.createElement('div');
        collapseItem.className = 'accordion-item mb-3';
        collapseItem.innerHTML = `
            <h2 class="accordion-header" id="heading-${channelId}">
                <button class="accordion-button ${isFirst ? '' : 'collapsed'}" type="button" 
                        data-bs-toggle="collapse" data-bs-target="#collapse-${channelId}" 
                        aria-expanded="${isFirst ? 'true' : 'false'}" aria-controls="collapse-${channelId}">
                    <span class="badge ${getChannelBadgeClass(channel)} me-2">${channel}</span>
                    报价详情 (${items.length}个地址)
                </button>
            </h2>
            <div id="collapse-${channelId}" class="accordion-collapse collapse ${isFirst ? 'show' : ''}" 
                 aria-labelledby="heading-${channelId}" data-bs-parent="#batch-quote-tables-container">
                <div class="accordion-body">
                    <!-- 表格 -->
                    <div class="table-responsive mb-4">
                        <table class="table table-bordered table-sm">
                            <thead>
                                <tr>
                                    <th style="width: 8%">地址</th>
                                    <th style="width: 6%">邮编</th>
                                    <th style="width: 4%">箱数</th>
                                    <th style="width: 7%">总实重(KG)</th>
                                    <th style="width: 7%">总体积(cbm)</th>
                                    <th style="width: 7%">计费重(kg)</th>
                                    <th style="width: 5%" title="实重 ÷ 原始体积">泡比</th>
                                    <th style="width: 7%">成本(RMB)</th>
                                    <th style="width: 7%">利润(RMB)</th>
                                    <th style="width: 7%">报价(RMB)</th>
                                    <th style="width: 7%">报价(USD)</th>
                                    <th style="width: 7%">总价(USD)</th>
                                    <th style="width: 6%">时效(天)</th>
                                </tr>
                            </thead>
                            <tbody id="batch-quote-tbody-${channelId}">
                                <!-- 数据将在这里生成 -->
                            </tbody>
                        </table>
                    </div>
                    
                    <!-- 汇总信息 -->
                    <div class="mt-3">
                        <!-- 核心财务指标 -->
                        <div class="row mb-3">
                            <div class="col-md-2-4">
                                <div class="summary-card weight-card">
                                    <div class="card-icon">⚖️</div>
                                    <div class="card-content">
                                        <div class="card-title">总计费重</div>
                                        <div class="card-value">${totalChargeWeight.ceil().toNumber()} KG</div>
                                    </div>
                                </div>
                            </div>
                            <div class="col-md-2-4">
                                <div class="summary-card cost-card">
                                    <div class="card-icon">💸</div>
                                    <div class="card-content">
                                        <div class="card-title">总成本 <span class="currency-unit">RMB</span></div>
                                        <div class="card-value">${totalCost.ceil().toNumber()}</div>
                                    </div>
                                </div>
                            </div>
                            <div class="col-md-2-4">
                                <div class="summary-card price-card">
                                    <div class="card-icon">💵</div>
                                    <div class="card-content">
                                        <div class="card-title">总报价 <span class="currency-unit">RMB</span></div>
                                        <div class="card-value">${totalCost.plus(totalProfit).ceil().toNumber()}</div>
                                        <div class="card-subvalue">(${totalPrice.toFixed(2)} USD)</div>
                                    </div>
                                </div>
                            </div>
                            <div class="col-md-2-4">
                                <div class="summary-card profit-card">
                                    <div class="card-icon">💰</div>
                                    <div class="card-content">
                                        <div class="card-title">总利润 <span class="currency-unit">RMB</span></div>
                                        <div class="card-value">${totalProfit.ceil().toNumber()}</div>
                                    </div>
                                </div>
                            </div>
                            <div class="col-md-2-4">
                                <div class="summary-card rate-card">
                                    <div class="card-icon">📊</div>
                                    <div class="card-content">
                                        <div class="card-title">成本利润率</div>
                                        <div class="card-value">${profitRate === null ? '—' : profitRate.toFixed(1) + '%'}</div>
                                    </div>
                                </div>
                            </div>
                        </div>
                        
                        <!-- 基础数据统计 -->
                        <div class="row">
                            <div class="col-md-2-4">
                                <div class="data-card">
                                    <div class="data-label">总箱数</div>
                                    <div class="data-value">${totalQuantity}</div>
                                </div>
                            </div>
                            <div class="col-md-2-4">
                                <div class="data-card">
                                    <div class="data-label">总实重</div>
                                    <div class="data-value">${Math.ceil(totalWeight)} KG</div>
                                </div>
                            </div>
                            <div class="col-md-2-4">
                                <div class="data-card">
                                    <div class="data-label">总体积 <small>按原始体积汇总</small></div>
                                    <div class="data-value">${totalVolume.mul(100).ceil().div(100).toFixed(2)} cbm</div>
                                </div>
                            </div>
                            <div class="col-md-2-4">
                                <div class="data-card">
                                    <div class="data-label">地址数</div>
                                    <div class="data-value">${addressCount}</div>
                                </div>
                            </div>
                            <div class="col-md-2-4">
                                <div class="data-card status-card">
                                    <div class="data-label">状态</div>
                                    <div class="data-value text-success">已生成 ${items.length} 个报价</div>
                                </div>
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        `;
        container.appendChild(collapseItem);
        
        // 填充表格数据
        const tbody = collapseItem.querySelector(`#batch-quote-tbody-${channelId}`);
                items.forEach(item => {
            const volumeRatio = new Decimal(item.totalVolume).greaterThan(0) ? new Decimal(item.totalWeight).div(new Decimal(item.totalVolume)).round() : new Decimal(0);
            const postcodeColorClass = getPostcodeColorClass(item.postcode, item.channel);
            const addressDisplayContent = getAddressDisplayContent(item.address, item.postcode, item.channel);
            
            const row = document.createElement('tr');
            row.innerHTML = `
                <td>${addressDisplayContent}</td>
                <td><span class="${postcodeColorClass}">${item.postcode}</span></td>
                <td>${item.quantity}</td>
                <td>${Math.ceil(item.totalWeight)}</td>
                <td>${new Decimal(item.totalVolume).mul(100).ceil().div(100).toFixed(2)}</td>
                <td>${Math.ceil(item.chargeWeight)}</td>
                <td>${volumeRatio.toNumber()}</td>
                <td>
                    <input type="number" 
                           class="form-control form-control-sm batch-cost-rmb" 
                           value="${item.unitCostRMB.toFixed(2)}" 
                           step="0.01"
                           data-index="${item.originalIndex}"
                           onchange="updateBatchQuoteCost(${item.originalIndex}, this.value)"
                           style="min-width: 70px;" />
                </td>
                <td>
                    <input type="number" 
                           class="form-control form-control-sm batch-profit-rmb" 
                           value="${item.unitProfitRMB.toFixed(2)}" 
                           step="0.01"
                           data-index="${item.originalIndex}"
                           onchange="updateBatchQuoteProfit(${item.originalIndex}, this.value)"
                           style="min-width: 70px;" />
                </td>
                <td>
                    <span class="batch-price-rmb" data-index="${item.originalIndex}">${item.unitPriceRMB.toFixed(2)}</span>
                </td>
                <td>
                    <span class="batch-usd-price" data-index="${item.originalIndex}">${item.unitPrice}</span>
                </td>
                <td>
                    <span class="batch-total-price" data-index="${item.originalIndex}">${item.totalPrice.toFixed(2)}</span>
                </td>
                <td>${item.transitTime}</td>
            `;
            tbody.appendChild(row);
        });
    });
}

/**
 * 更新批量报价成本
 */
function updateBatchQuoteCost(index, newCostRMB) {
    if (index < 0 || index >= batchQuoteData.results.length) return;
    
    const item = batchQuoteData.results[index];
    const costRMB = new Decimal(newCostRMB || 0);
    
    // 更新数据
    item.unitCostRMB = costRMB.toNumber();
    // 重新计算报价（成本 + 利润）
    item.unitPriceRMB = costRMB.plus(new Decimal(item.unitProfitRMB)).toNumber();
    item.unitPrice = new Decimal(item.unitPriceRMB).div(new Decimal(exchange_rate)).toFixed(2);
    item.totalPrice = new Decimal(item.unitPrice).mul(new Decimal(item.chargeWeight)).toFixed(2);
    
    // 更新页面显示
    updateBatchQuoteDisplay(index);
    
    // 更新折叠框内的汇总信息
    updateCollapseSummaryInfo();
}

/**
 * 更新批量报价利润
 */
function updateBatchQuoteProfit(index, newProfitRMB) {
    if (index < 0 || index >= batchQuoteData.results.length) return;
    
    const item = batchQuoteData.results[index];
    const profitRMB = new Decimal(newProfitRMB || 0);
    
    // 更新数据
    item.unitProfitRMB = profitRMB.toNumber();
    // 重新计算报价（成本 + 利润）
    item.unitPriceRMB = new Decimal(item.unitCostRMB).plus(profitRMB).toNumber();
    item.unitPrice = new Decimal(item.unitPriceRMB).div(new Decimal(exchange_rate)).toFixed(2);
    item.totalPrice = new Decimal(item.unitPrice).mul(new Decimal(item.chargeWeight)).toFixed(2);
    
    // 更新页面显示
    updateBatchQuoteDisplay(index);
    
    // 更新折叠框内的汇总信息
    updateCollapseSummaryInfo();
}

/**
 * 更新批量报价价格
 */
function updateBatchQuotePrice(index, newPriceRMB) {
    if (index < 0 || index >= batchQuoteData.results.length) return;
    
    const item = batchQuoteData.results[index];
    const priceRMB = new Decimal(newPriceRMB || 0);
    
    // 更新数据
    item.unitPriceRMB = priceRMB.toNumber();
    item.unitProfitRMB = priceRMB.minus(new Decimal(item.unitCostRMB)).toNumber();
    item.unitPrice = priceRMB.div(new Decimal(exchange_rate)).toFixed(2);
    item.totalPrice = new Decimal(item.unitPrice).mul(new Decimal(item.chargeWeight)).toFixed(2);
    
    // 更新页面显示
    updateBatchQuoteDisplay(index);
    
    // 更新汇总信息
    updateCollapseSummaryInfo();
}

/**
 * 更新批量报价显示
 */
function updateBatchQuoteDisplay(index) {
    const item = batchQuoteData.results[index];
    
    // 更新报价RMB显示
    const priceRmbElement = document.querySelector(`.batch-price-rmb[data-index="${index}"]`);
    if (priceRmbElement) {
        priceRmbElement.textContent = item.unitPriceRMB.toFixed(2);
    }
    
    // 更新USD价格显示
    const usdPriceElement = document.querySelector(`.batch-usd-price[data-index="${index}"]`);
    if (usdPriceElement) {
        usdPriceElement.textContent = item.unitPrice;
    }
    
    // 更新总价显示
    const totalPriceElement = document.querySelector(`.batch-total-price[data-index="${index}"]`);
    if (totalPriceElement) {
        totalPriceElement.textContent = item.totalPrice;
    }
}

/**
 * 更新折叠框内的汇总信息
 */
function updateCollapseSummaryInfo() {
    if (!batchQuoteData.results || batchQuoteData.results.length === 0) {
        return;
    }
    
    // 按渠道分组
    const channelGroups = {};
    batchQuoteData.results.forEach(item => {
        if (!channelGroups[item.channel]) {
            channelGroups[item.channel] = [];
        }
        channelGroups[item.channel].push(item);
    });
    
    // 为每个渠道更新汇总信息
    Object.keys(channelGroups).forEach(channel => {
        const items = channelGroups[channel];
        const channelId = channel.toLowerCase().replace(/\s+/g, '-');
        
        // 计算该渠道的汇总数据
        let totalQuantity = new Decimal(0);
        let totalWeight = new Decimal(0);
        let totalVolume = new Decimal(0);
        let totalPrice = new Decimal(0);
        let totalCost = new Decimal(0);
        let totalProfit = new Decimal(0);
        let totalChargeWeight = new Decimal(0);
        let addressCount = 0;
        
        items.forEach(item => {
            totalQuantity = totalQuantity.plus(new Decimal(item.quantity));
            totalWeight = totalWeight.plus(new Decimal(item.totalWeight));
            totalVolume = totalVolume.plus(new Decimal(item.totalVolume));
            totalPrice = totalPrice.plus(new Decimal(item.totalPrice));
            totalCost = totalCost.plus(new Decimal(item.unitCostRMB).mul(new Decimal(item.chargeWeight)));
            totalProfit = totalProfit.plus(new Decimal(item.unitProfitRMB).mul(new Decimal(item.chargeWeight)));
            totalChargeWeight = totalChargeWeight.plus(new Decimal(item.chargeWeight));
        });
        
        // 计算地址数量（去重）
        const uniqueAddresses = new Set(items.map(item => item.address));
        addressCount = uniqueAddresses.size;
        
        // 计算成本利润率
        const profitRate = totalCost.isZero() ? null : totalProfit.div(totalCost).mul(100);
        
        // 更新折叠框内的汇总信息
        const collapseElement = document.getElementById(`collapse-${channelId}`);
        if (collapseElement) {
            const summarySection = collapseElement.querySelector('.mt-3');
            if (summarySection) {
                summarySection.innerHTML = `
                    <!-- 核心财务指标 -->
                    <div class="row mb-3">
                        <div class="col-md-2-4">
                            <div class="summary-card weight-card">
                                <div class="card-icon">⚖️</div>
                                <div class="card-content">
                                    <div class="card-title">总计费重</div>
                                    <div class="card-value">${totalChargeWeight.ceil().toNumber()} KG</div>
                                </div>
                            </div>
                        </div>
                        <div class="col-md-2-4">
                            <div class="summary-card cost-card">
                                <div class="card-icon">💸</div>
                                <div class="card-content">
                                    <div class="card-title">总成本 <span class="currency-unit">RMB</span></div>
                                    <div class="card-value">${totalCost.ceil().toNumber()}</div>
                                </div>
                            </div>
                        </div>
                        <div class="col-md-2-4">
                            <div class="summary-card price-card">
                                <div class="card-icon">💵</div>
                                <div class="card-content">
                                    <div class="card-title">总报价 <span class="currency-unit">RMB</span></div>
                                    <div class="card-value">${totalCost.plus(totalProfit).ceil().toNumber()}</div>
                                    <div class="card-subvalue">(${totalPrice.toFixed(2)} USD)</div>
                                </div>
                            </div>
                        </div>
                        <div class="col-md-2-4">
                            <div class="summary-card profit-card">
                                <div class="card-icon">💰</div>
                                <div class="card-content">
                                    <div class="card-title">总利润 <span class="currency-unit">RMB</span></div>
                                    <div class="card-value">${totalProfit.ceil().toNumber()}</div>
                                </div>
                            </div>
                        </div>
                        <div class="col-md-2-4">
                            <div class="summary-card rate-card">
                                <div class="card-icon">📊</div>
                                <div class="card-content">
                                    <div class="card-title">成本利润率</div>
                                    <div class="card-value">${profitRate === null ? '—' : profitRate.toFixed(1) + '%'}</div>
                                </div>
                            </div>
                        </div>
                    </div>
                    
                    <!-- 基础数据统计 -->
                    <div class="row">
                        <div class="col-md-2-4">
                            <div class="data-card">
                                <div class="data-label">总箱数</div>
                                <div class="data-value">${totalQuantity}</div>
                            </div>
                        </div>
                        <div class="col-md-2-4">
                            <div class="data-card">
                                <div class="data-label">总实重</div>
                                <div class="data-value">${Math.ceil(totalWeight)} KG</div>
                            </div>
                        </div>
                        <div class="col-md-2-4">
                            <div class="data-card">
                                <div class="data-label">总体积 <small>按原始体积汇总</small></div>
                                <div class="data-value">${totalVolume.mul(100).ceil().div(100).toFixed(2)} cbm</div>
                            </div>
                        </div>
                        <div class="col-md-2-4">
                            <div class="data-card">
                                <div class="data-label">地址数</div>
                                <div class="data-value">${addressCount}</div>
                            </div>
                        </div>
                        <div class="col-md-2-4">
                            <div class="data-card status-card">
                                <div class="data-label">状态</div>
                                <div class="data-value text-success">已生成 ${items.length} 个报价</div>
                            </div>
                        </div>
                    </div>
                `;
            }
        }
    });
}



/**
 * 导出批量报价
 */
function exportBatchQuote() {
    if (batchQuoteData.results.length === 0) {
        showToast('请先生成批量报价', 'warning');
        return;
    }

    // 获取导出格式
    const exportFormat = document.getElementById('batch-export-format').value;
    
    let exportText = '';
    
    if (exportFormat === 'by-address') {
        exportText = exportByAddress();
    } else if (exportFormat === 'by-channel') {
        exportText = exportByChannel();
    } else if (exportFormat === 'excel') {
        exportExcel();
        return; // Excel导出不需要复制到剪贴板
    }
    
    // 复制到剪贴板
    navigator.clipboard.writeText(exportText).then(() => {
        showToast('批量报价单已复制到剪贴板');
    }).catch(() => {
        alert(exportText);
    });
}

/**
 * 按地址导出格式
 */
function exportByAddress() {
    let exportText = '';
    
    // 按地址分组
    const addressGroups = {};
    batchQuoteData.results.forEach(item => {
        if (!addressGroups[item.address]) {
            addressGroups[item.address] = [];
        }
        addressGroups[item.address].push(item);
    });

    // 为每个地址生成报价
    Object.keys(addressGroups).forEach(address => {
        const items = addressGroups[address];
        const firstItem = items[0];
        
        exportText += `To ${address},${firstItem.quantity}ctns ${Math.ceil(firstItem.totalWeight)}kg ${firstItem.totalVolume.toFixed(2, Decimal.ROUND_UP)}cbm\n`;
        
        // 为每个渠道生成报价行
        items.forEach(item => {
            const unitPrice = new Decimal(item.unitPrice);
            const totalCost = unitPrice.mul(new Decimal(item.chargeWeight));

            exportText += `${item.channel}: ${unitPrice.toFixed(2)} usd/kg * ${Math.ceil(item.chargeWeight)}kg = ${totalCost.toFixed(2)}usd ${item.transitTime} days\n`;
        });

        exportText += '\n';
    });

    // 添加汇总信息
    exportText += getExportSummary();
    
    return exportText;
}

/**
 * 按渠道导出格式
 */
function exportByChannel() {
    let exportText = '';
    
    // 按渠道分组
    const channelGroups = {};
    batchQuoteData.results.forEach(item => {
        if (!channelGroups[item.channel]) {
            channelGroups[item.channel] = [];
        }
        channelGroups[item.channel].push(item);
    });

    // 为每个渠道生成报价
    Object.keys(channelGroups).forEach(channel => {
        const items = channelGroups[channel];
        
        // 为每个地址生成报价行
        items.forEach(item => {
            const unitPrice = new Decimal(item.unitPrice);
            const totalCost = unitPrice.mul(new Decimal(item.chargeWeight));

            exportText += `To ${item.address},${item.quantity}ctns ${Math.ceil(item.totalWeight)}kg ${item.totalVolume.toFixed(2, Decimal.ROUND_UP)}cbm\n`;
            exportText += `${item.channel}: ${unitPrice.toFixed(2)} usd/kg * ${Math.ceil(item.chargeWeight)}kg = ${totalCost.toFixed(2)}usd ${item.transitTime} days\n\n`;
        });
    });

    // 添加汇总信息
    exportText += getExportSummary();
    
    return exportText;
}

/**
 * 导出Excel格式
 */
function exportExcel() {
    if (!batchQuoteData.boxSpec || !batchQuoteData.results.length) {
        showToast('请先生成批量报价', 'warning');
        return;
    }
    
    // 创建工作簿
    const wb = XLSX.utils.book_new();
    
    // 准备数据
    const data = [];
    
    // 获取品名（用于文件名前缀）
    const productName = document.getElementById('batch-product-name')?.value?.trim() || '';
    
    // 添加表头
    data.push([
        'Channel',      // 渠道
        'AD',           // 地址
        'CTNS',         // 箱数
        'Size',         // 箱规尺寸
        'Weight',       // 单箱实重
        'Volume',       // 总体积
        'Volume weight', // 总材积重
        'Actual weight', // 总实重
        'Chargeweight', // 总计费重
        'Unit price',   // 报价(USD)
        'Total cost',   // 总价(USD)
        'Transit time', // 时效
        '泡比',         // 泡比
        'Remark'        // 详细备注信息
    ]);
    
    // 按渠道分组数据
    const channelGroups = {};
    batchQuoteData.results.forEach(item => {
        if (!channelGroups[item.channel]) {
            channelGroups[item.channel] = [];
        }
        channelGroups[item.channel].push(item);
    });
    
    // 生成数据行
    Object.keys(channelGroups).forEach(channel => {
        const items = channelGroups[channel];
        
        items.forEach(item => {
            const boxSpec = batchQuoteData.boxSpec;
            const size = item.boxSpecs.map(spec => `${spec.quantity}ctns ${spec.length}*${spec.width}*${spec.height}cm ${spec.weight}kg`).join('\n');
            const singleWeight = item.boxSpecs.map(spec => spec.weight).join(' / '); // 各箱规单件实重
            const totalVolume = new Decimal(item.totalVolume).mul(100).ceil().div(100); // 总体积
            const volumeWeight = new Decimal(item.dimensionWeight); // 渠道对应的材积重
            const actualWeight = new Decimal(item.totalWeight).ceil(); // 总实重
            const chargeableWeight = new Decimal(item.chargeWeight).ceil(); // 总计费重
            const unitPrice = new Decimal(item.unitPrice).toFixed(2); // 报价(USD)
            const totalCost = new Decimal(item.unitPrice).mul(new Decimal(item.chargeWeight)).toFixed(2); // 总价(USD)
            const transitTime = item.transitTime + ' days'; // 时效
            const volumeRatio = new Decimal(item.totalVolume).greaterThan(0) ? 
                new Decimal(item.totalWeight).div(new Decimal(item.totalVolume)).round().toNumber() : 0; // 泡比
            
            // 生成备注信息
            const remark = `To ${item.address},${item.quantity}ctns ${Math.ceil(item.totalWeight)}kg ${totalVolume.toFixed(2)}cbm\n${item.channel}: ${unitPrice} usd/kg * ${Math.ceil(item.chargeWeight)}kg = ${totalCost}usd ${transitTime}`;
            
            // 添加数据行
            data.push([
                item.channel,           // Channel - 渠道
                item.address,           // AD - 地址
                item.quantity,          // CTNS - 箱数
                size,                   // Size - 箱规尺寸
                singleWeight,           // Weight - 单箱实重
                parseFloat(totalVolume.toFixed(2)), // Volume - 总体积
                volumeWeight.toNumber(), // Volume weight - 总材积重
                actualWeight.toNumber(), // Actual weight - 总实重
                chargeableWeight.toNumber(), // Chargeable weight - 总计费重
                parseFloat(unitPrice),  // unit price - 报价(USD)
                parseFloat(totalCost),  // total cost - 总价(USD)
                transitTime,            // transit time - 时效
                volumeRatio,            // 泡比
                remark                  // Remark - 详细信息
            ]);
        });
    });
    
    // 添加汇总行
    const boxSpec = batchQuoteData.boxSpec;
    const totalQuantity = boxSpec.totalQuantity;
    const totalVolume = boxSpec.rawVolume;
    const totalWeight = new Decimal(boxSpec.weight).mul(new Decimal(totalQuantity));
    
    // 计算基础总成本（不含提货费）
    let baseTotalCost = new Decimal(0);
    batchQuoteData.results.forEach(item => {
        const itemCost = new Decimal(item.unitPrice).mul(new Decimal(item.chargeWeight));
        baseTotalCost = baseTotalCost.plus(itemCost);
    });
    
    // 获取提货费
    let pickupFee = new Decimal(document.getElementById('batch-pickup-fee').value || 0);
    pickupFee = pickupFee.div(new Decimal(exchange_rate)).ceil();
    
    // 计算最终总价（基础总成本 + 提货费）
    const totalCost = baseTotalCost.plus(pickupFee);
    
    // 如果有提货费，先添加提货费行
    if (pickupFee.greaterThan(0)) {
        data.push([
            '',                             // Channel
            '',                             // AD
            '',                             // CTNS
            '',                             // Size
            '',                             // Weight
            '',                             // Volume
            '',                             // Volume weight
            '',                             // Actual weight
            '',                             // Chargeable weight
            'Pickup fee',                   // unit price
            parseFloat(pickupFee.toFixed(2)), // Pickup fee - 提货费
            '',                             // transit time
            '',                             // 泡比
            ''                              // Remark
        ]);
    }
    
    // 添加总价行
    data.push([
        '',                             // Channel
        '',                             // AD
        totalQuantity,                  // CTNS - 总箱数
        'boxes',                        // Size
        '',                             // Weight
        parseFloat(totalVolume.mul(100).ceil().div(100).toFixed(2)), // Volume - 总体积
        'cbm',                          // Volume weight
        '',                             // Actual weight - 总实重
        '',                             // Chargeable weight
        'Total',                        // unit price
        parseFloat(totalCost.toFixed(2)), // total cost - 总价
        '',                             // transit time
        '',                             // 泡比
        ''                              // Remark
    ]);
    
    // 使用ExcelJS生成带字体的Excel文件
    if (typeof ExcelJS !== 'undefined') {
        // 使用ExcelJS创建带字体的Excel
        const workbook = new ExcelJS.Workbook();
        const worksheet = workbook.addWorksheet('Sheet1');
        
        // 设置默认字体为微软雅黑
        worksheet.defaultFont = { name: '微软雅黑', size: 11 };
        
        // 添加数据
        data.forEach((row, rowIndex) => {
            const excelRow = worksheet.addRow(row);
            // 设置整行字体为微软雅黑
            excelRow.eachCell((cell) => {
                cell.font = { name: '微软雅黑', size: 11 };
            });
        });
        
        // 设置列宽
        worksheet.columns = [
            { width: 15 }, // Channel
            { width: 10 }, // AD
            { width: 8 },  // CTNS
            { width: 12 }, // Size
            { width: 10 }, // Weight
            { width: 10 }, // Volume
            { width: 12 }, // Volume weight
            { width: 12 }, // Actual weight
            { width: 15 }, // Chargeable weight
            { width: 10 }, // unit price
            { width: 10 }, // total cost
            { width: 12 }, // transit time
            { width: 8 },  // 泡比
            { width: 50 }  // Remark
        ];
        
        // 生成文件名：如果有品名，则在前面加上品名作为前缀
        const now = new Date();
        const month = String(now.getMonth() + 1).padStart(2, '0');
        const day = String(now.getDate()).padStart(2, '0');
        const fileNamePrefix = productName ? `${productName}_` : '';
        const fileName = `${fileNamePrefix}${totalQuantity}ctns_quote_${month}${day}.xlsx`;
        
        // 生成并下载Excel文件
        const currentResults = batchQuoteData.results;
        workbook.xlsx.writeBuffer().then(function(buffer) {
            if (batchQuoteData.results !== currentResults) {
                showToast('报价已变更，请重新导出', 'warning');
                return;
            }
            const blob = new Blob([buffer], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' });
            const link = document.createElement('a');
            link.href = URL.createObjectURL(blob);
            link.download = fileName;
            link.click();
            URL.revokeObjectURL(link.href);
            showToast('已发起 Excel 下载');
        }).catch(() => showToast('生成 Excel 失败，请重试', 'error'));
    } else {
        // 降级使用XLSX
        const ws = XLSX.utils.aoa_to_sheet(data);
        ws['!cols'] = [
            { wch: 15 }, { wch: 10 }, { wch: 8 }, { wch: 12 }, { wch: 10 }, { wch: 10 },
            { wch: 12 }, { wch: 12 }, { wch: 15 }, { wch: 10 }, { wch: 10 },
            { wch: 12 }, { wch: 8 }, { wch: 50 }
        ];
        XLSX.utils.book_append_sheet(wb, ws, 'Sheet1');
        const now = new Date();
        const month = String(now.getMonth() + 1).padStart(2, '0');
        const day = String(now.getDate()).padStart(2, '0');
        const fileNamePrefix = productName ? `${productName}_` : '';
        const fileName = `${fileNamePrefix}${totalQuantity}ctns_quote_${month}${day}.xlsx`;
        XLSX.writeFile(wb, fileName);
        showToast('Excel文件已下载');
    }
}

/**
 * 获取导出汇总信息
 */
function getExportSummary() {
    // 直接使用箱规信息计算汇总
    if (!batchQuoteData.boxSpec || !batchQuoteData.results.length) {
        return '---\nTotal are 0ctns 0kg 0.00cbm\nPickup fee: 0 usd\n';
    }
    
    const boxSpec = batchQuoteData.boxSpec;
    const totalQuantity = new Decimal(boxSpec.totalQuantity);
    const totalWeight = new Decimal(boxSpec.weight).mul(totalQuantity);
    const totalVolume = boxSpec.rawVolume;

    let pickupFee = new Decimal(document.getElementById('batch-pickup-fee').value || 0);
    pickupFee = pickupFee.div(new Decimal(exchange_rate)).ceil();

    let summaryText = '---\n';
    summaryText += `Total are ${totalQuantity.toNumber()}ctns ${totalWeight.ceil().toNumber()}kg ${totalVolume.mul(100).ceil().div(100).toFixed(2)}cbm\n`;
    summaryText += `Pickup fee: ${pickupFee.toNumber()} usd\n`;
    
    return summaryText;
}

/**
 * 清空批量报价
 */
function clearBatchQuote() {
    document.getElementById('batch-matrix-paste').value = '';
    document.getElementById('batch-matrix-recognition').value = '';
    document.getElementById('batch-box-spec').value = '';
    document.getElementById('batch-address-distribution').value = '';
    batchAddressCargo.length = 0;
    batchMatrix.validationRequested = false;
    batchMatrix.addresses = ['', ''];
    batchMatrix.rows = [{values: ['', '', '', ''], quantities: ['', '']}];
    if (batchUsesMultiSpec()) renderBatchMatrix();
    
    batchQuoteData = {
        boxSpec: null,
        addressDistribution: [],
        results: []
    };
    
    invalidateBatch();
    showToast('批量报价已清空');
}

// 页面加载完成后初始化
document.addEventListener('DOMContentLoaded', function() {
    // 添加渠道选择事件监听器
    addChannelSelectionListeners();
    const refreshBatch = () => {
        if (batchUsesMultiSpec() && batchQuoteData.results.length) generateBatchQuote(true);
        else batchChanged();
    };
    document.querySelectorAll('#batch-profit, #batch-pickup-fee, #batch-product-name').forEach(input =>
        input.addEventListener('input', refreshBatch));
    document.querySelectorAll('#batch-quote input[type="checkbox"][value], #batch-shipping-region, #origin-select, #country-select, #battery_check')
        .forEach(input => input.addEventListener('change', refreshBatch));
});

/**
 * 快速添加常用地址组合
 */
function addCommonAddressCombination() {
    // 示例：45*45*50 10KG 50CTNS
    document.getElementById('batch-box-spec').value = '45*45*50 10KG 50CTNS';
    parseBatchBoxSpec();
    
    // 示例：RDU4 4CTNS | AVP1 25CTNS | LAS1 20CTNS | GYR3 1CTNS
    document.getElementById('batch-address-distribution').value = 'RDU4 4CTNS | AVP1 25CTNS | LAS1 20CTNS | GYR3 1CTNS';
    parseBatchAddressDistribution();
    
    // 示例利润
    document.getElementById('batch-profit').value = '0.5';
    
    showToast('已添加示例数据，请修改后点击"生成报价"');
}

// 显示派送方式提示信息
function showDeliveryMethodHint(deliveryMethod) {
    const hintElement = document.getElementById('delivery-method-hint');
    const hintTextElement = document.getElementById('delivery-hint-text');
    
    if (!hintElement || !hintTextElement) return;
    
    // 根据派送方式显示不同的提示信息
    switch(deliveryMethod) {
        case '海派':
            hintTextElement.textContent = '单箱最低计费重为12kg';
            hintElement.style.display = 'block';
            break;
        case '空派':
            hintTextElement.textContent = '单箱最低计费重为10kg';
            hintElement.style.display = 'block';
            break;
        default:
            hintElement.style.display = 'none';
            break;
    }
}

/**
 * 获取承运商货重比减tooltip内容
 * @param {Decimal} volumeRatio - 泡比值
 * @param {Decimal} billingWeight - 计费重
 * @returns {string} - tooltip内容
 */
function getCarrierDiscountTooltip(volumeRatio, billingWeight = null) {
    const carrierConfig = unifiedWeightRatioDiscountConfig;

    // 仅作参考提示；实际报价不自动扣减（见 getCarrierPrice）
    let tooltipContent = `${carrierConfig.name}：\n`;

    const applicableDiscounts = carrierConfig.discounts.filter(item =>
        volumeRatio.greaterThanOrEqualTo(item.ratio)
    );

    if (applicableDiscounts.length > 0) {
        applicableDiscounts.forEach(item => {
            tooltipContent += `1:${item.ratio}减${item.discount}\n`;
        });
    } else {
        tooltipContent += `当前泡比${volumeRatio}不满足任何折扣条件`;
    }

    tooltipContent = tooltipContent.trim();
    return tooltipContent;
}

/**
 * 根据泡比获取适用的折扣
 * @param {Decimal} volumeRatio - 泡比值
 * @param {string} carrier - 承运商名称
 * @param {Decimal} billingWeight - 计费重
 * @returns {number} - 折扣值
 */
function getApplicableDiscount(volumeRatio, carrier = null, billingWeight = null) {
    void carrier; // 保留参数兼容旧调用；优惠与承运商无关
    const carrierConfig = unifiedWeightRatioDiscountConfig;

    // 找到适用的最大折扣
    let applicableDiscount = 0;
    for (const item of carrierConfig.discounts) {
        if (volumeRatio.greaterThanOrEqualTo(item.ratio)) {
            applicableDiscount = item.discount;
        } else {
            break;
        }
    }
    
    return applicableDiscount;
}

/**
 * 更新承运商tooltip
 * 当用户切换承运商时调用
 */
function updateCarrierTooltip() {
    // 重新计算泡比tooltip
    const volumeRatioInput = document.getElementById('volumeRatio');
    const volumeRatio = new Decimal(volumeRatioInput.value || 0);
    
    if (volumeRatio.greaterThanOrEqualTo(200)) {
        // 更新tooltip内容
        const billingWeight = new Decimal(document.getElementById('chargeWeight').value || 0);
        const tooltipContent = getCarrierDiscountTooltip(volumeRatio, billingWeight);
        volumeRatioInput.setAttribute('data-bs-title', tooltipContent);
        volumeRatioInput.setAttribute('title', tooltipContent);
        
        // 重新初始化tooltip
        const existingTooltip = bootstrap.Tooltip.getInstance(volumeRatioInput);
        if (existingTooltip) {
            existingTooltip.dispose();
        }
        new bootstrap.Tooltip(volumeRatioInput, {
            html: true,
            placement: 'top'
        });
    }
}

/**
 * 初始化承运商选择器
 * 页面加载时调用
 */
function initCarrierSelector() {
    const carrierSelect = document.getElementById('carrier-select');
    if (!carrierSelect || typeof expressPricing === 'undefined' || !expressPricing) return;

    carrierSelect.innerHTML = '';
    const carriers = Object.keys(expressPricing).filter((k) => k !== 'updatedAt');
    carriers.forEach(carrierName => {
        const option = document.createElement('option');
        option.value = carrierName;
        option.textContent = carrierName;
        carrierSelect.appendChild(option);
    });

    const preferred =
        typeof defaultCarrier !== 'undefined' && carriers.includes(defaultCarrier)
            ? defaultCarrier
            : carriers[0];
    carrierSelect.value = preferred;
}

/**
 * 初始化分泡比例控制
 */
function initVolumeRatioControl() {
    // 监听派送方式变化
    const deliveryMethodSelect = document.getElementById("delivery-method-select");
    if (deliveryMethodSelect) {
        deliveryMethodSelect.addEventListener("change", toggleVolumeRatioVisibility);
    }
    
    // 初始检查
    toggleVolumeRatioVisibility();
}

/**
 * 切换分泡比例选项的显示/隐藏
 */
function toggleVolumeRatioVisibility() {
    const deliveryMethodSelect = document.getElementById("delivery-method-select");
    const volumeRatioContainer = document.getElementById("volume-ratio-container");
    
    if (!deliveryMethodSelect || !volumeRatioContainer) return;
    
    const selectedMethod = deliveryMethodSelect.value;
    
    // 检查是否为快递派渠道
    const isExpressDelivery = shippingChannels["快递派"].includes(selectedMethod);
    
    // 获取当前泡比
    const volumeRatioElement = document.getElementById("volumeRatio");
    const currentVolumeRatio = volumeRatioElement ? parseFloat(volumeRatioElement.value) || 0 : 0;
    
    // 判断是否显示分泡选项：快递派渠道 且 泡比小于167
    const shouldShowVolumeRatio = isExpressDelivery && currentVolumeRatio < 167;
    
    if (shouldShowVolumeRatio) {
        volumeRatioContainer.style.display = "block";
    } else {
        volumeRatioContainer.style.display = "none";
        // 重置选择
        const volumeRatioSelect = document.getElementById("volume-ratio-select");
        if (volumeRatioSelect) {
            volumeRatioSelect.value = ""; // 重置为默认值（不分泡）
        }
    }
}

// exportAddressBook 和 getAddressBookData 函数已移动到 tab.js

// 复制当前可编辑报价文本，而非重新生成内容。
async function copyQuoteText(button) {
    if (quoteError()) return showToast(quoteError(), "warning");
    const notes = document.getElementById('notes');
    if (!notes.value.trim()) {
        showToast('暂无报价可复制', 'warning');
        return;
    }
    button.disabled = true;
    let copied = false;
    try {
        if (navigator.clipboard && window.isSecureContext) {
            await navigator.clipboard.writeText(notes.value);
            copied = true;
        } else {
            const start = notes.selectionStart;
            const end = notes.selectionEnd;
            notes.focus({ preventScroll: true });
            notes.select();
            copied = document.execCommand('copy');
            notes.setSelectionRange(start, end);
            button.focus({ preventScroll: true });
        }
    } catch (error) {
        copied = false;
    } finally {
        button.disabled = false;
    }
    if (!copied) {
        showToast('复制失败，请选中文本手动复制', 'warning');
        return;
    }
    showToast('报价已复制', 'success');
    if (typeof saveQuoteHistory === 'function') saveQuoteHistory();
}
