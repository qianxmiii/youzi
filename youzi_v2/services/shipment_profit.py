"""转运日期范围内的拼箱利润核查与汇总。"""
import json
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from io import BytesIO
from math import isfinite

from ..db.app_settings_table import get_setting
from ..db.datetime_util import now_str
from ..db.tracking_freshness import fcl_only_filter_sql
from .shipment_dps_mapper import extract_dps_money
from .shipment_query_config import query_shipments_by_order, shipment_odd
from .freight_comparison import comparisons, previous_rows, read_freight_config
from .payable_details import LABELS, duplicate_indexes, expense_version, freight_pending
from .profit_discount_rules import read_config, read_warnings
from .sync_coordination import serialized_sync

THRESHOLD_KEY = "shipment_profit.high_rate"
CENT = Decimal("0.01")


DISCOUNT_LABELS = {
    "discountMissing": "漏录比重减", "discountWrong": "比重减单价不符",
    "matched": "单价正确", "below": "未达档位", "unknown": "缺少比重",
    "unchecked": "明细待更新", "currency": "币种待核对",
}


def check_discount(row, rule):
    row["discountRule"] = rule.name
    if not rule.enabled:
        row.pop("discountLines", None)
        row.update(discountStatus="disabled", discountLabel="不核查", discountRate=None,
                   discountPrices=[], densityWarning=False)
        return
    lines = json.loads(row.pop("discountLines") or "[]")
    density = row["density"]
    rate = next((-Decimal(str(t.price)) for t in rule.tiers
                 if density is not None and density >= Decimal(str(t.floor))), None)
    prices = []
    if row["expenseState"] in ("unchecked", "failed"):
        status = "unchecked"
    elif density is None:
        status = "unknown"
    elif not lines:
        status = "discountMissing" if rate is not None else "below"
    elif any(currency not in ("1", "CNY") for _, currency in lines):
        status = "currency"
    else:
        for price, _ in lines:
            try:
                value = Decimal(str(price))
                prices.append(value if value.is_finite() else None)
            except InvalidOperation:
                prices.append(None)
        status = "matched" if rate is not None and all(p == rate for p in prices) else "discountWrong"
    row.update(discountStatus=status, discountRate=rate, discountPrices=prices,
               discountLabel=DISCOUNT_LABELS[status],
               densityWarning=status in ("discountMissing", "discountWrong", "currency"))


@serialized_sync
def refresh_finance(db, config_path, shipment_nos):
    numbers = list(dict.fromkeys(shipment_nos))
    updated = 0
    errors = []
    for offset in range(0, len(numbers), 50):
        chunk = numbers[offset:offset + 50]
        parsed, error = query_shipments_by_order(chunk, config_path)
        if error or not parsed:
            errors.append("DPS 查询失败，请核对授权后重试")
            break
        returned = {}
        for row in parsed.get("rows") or []:
            sn = shipment_odd(row)
            returned[sn] = row if sn not in returned else None
        with db.lock, db.conn as conn:
            for sn in chunk:
                row = returned.get(sn)
                if not row:
                    errors.append(f"{sn} 未找到唯一匹配")
                    continue
                params = row["params"] if isinstance(row.get("params"), dict) else {}
                values = []
                for key in ("receivable", "proRecCharge", "profit", "profitRate"):
                    value = extract_dps_money(row, params, key)
                    values.append(value if value is not None and isfinite(value) else None)
                if all(value is None for value in values):
                    errors.append(f"{sn} 未返回财务数据")
                    continue
                cursor = conn.execute("""
                    UPDATE shipments SET receivable_cny = COALESCE(?, receivable_cny),
                        payable_cny = COALESCE(?, payable_cny), profit_cny = COALESCE(?, profit_cny),
                        profit_rate = COALESCE(?, profit_rate), updated_time = ?
                    WHERE shipment_no = ?
                """, (*values, now_str(), sn))
                updated += cursor.rowcount
    return dict(total=len(numbers), updated=updated, failed=len(numbers) - updated, errors=errors)


def rounded(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def margin(profit, income):
    return rounded(profit * 100 / income) if income > 0 else None


def reconcile_payable(items, cost, state):
    result = dict(detailTotal=None, payableDifference=None)
    if state in ("failed", "unchecked") or (not items and state != "empty"):
        return result
    if any(item.get("currency") not in ("1", "CNY") for item in items):
        return result
    try:
        amounts = [Decimal(str(item.get("totalPrice"))) for item in items]
        if not all(value.is_finite() for value in amounts):
            return result
        result["detailTotal"] = rounded(sum(amounts, Decimal(0)))
        if cost is not None:
            result["payableDifference"] = result["detailTotal"] - rounded(Decimal(str(cost)))
    except InvalidOperation:
        pass
    return result


def classify(row, threshold, warning):
    income, cost = row["income"], row["cost"]
    rate = row["dpsRate"]
    issues = []
    profit = calculated = None
    if income is None or income <= 0:
        issues.append("应收待更新")
    if cost is None or cost <= 0:
        issues.append("应付未录")
    if income is not None and cost is not None:
        profit = rounded(income - cost)
        calculated = margin(profit, income)
    weight = row["weight"]
    per_kg = profit / weight if profit is not None and weight and weight > 0 else None
    row.update(perKg=rounded(per_kg) if per_kg is not None else None,
               warningRule=warning.name if warning.enabled else None,
               minRate=warning.minRate if warning.enabled else None,
               minPerKg=warning.minPerKg if warning.enabled else None,
               lowRate=False, lowPerKg=False, lowProfit=False)
    if "应付未录" in issues:
        category = "missing"
    elif issues:
        category = "income"
    else:
        rates = [profit * 100 / income]
        if rate is not None:
            rates.append(rate)
            # DPS 按整数百分点显示利润率。
            if abs(rate - rates[0]) > Decimal("0.5"):
                issues.append("利润率差异")
        if min(rates) < 0:
            issues.append("负利润")
        elif profit == 0:
            issues.append("零利润")
        if max(rates) > threshold:
            issues.append("疑似漏录")
        if warning.enabled:
            if warning.minRate is not None and rates[0] < Decimal(str(warning.minRate)):
                row["lowRate"] = True
                issues.append("利润率偏低")
            if per_kg is not None and warning.minPerKg is not None and per_kg < Decimal(str(warning.minPerKg)):
                row["lowPerKg"] = True
                issues.append("每公斤利润偏低")
            row["lowProfit"] = row["lowRate"] or row["lowPerKg"]
        category = "abnormal" if issues else "normal"
    if row.get("densityWarning"):
        issues.append(row["discountLabel"])
        if category == "normal":
            category = "expense"
    state = row.get("expenseState")
    if state in ("empty", "missing", "estimate", "failed"):
        if state != "empty" or "应付未录" not in issues:
            issues.append(LABELS[state])
        if category == "normal":
            category = "expense"
    if row["freightAlert"]:
        issues.append("运费单价上涨")
        if category == "normal":
            category = "expense"
    if row["payableDifference"]:
        issues.append("应付合计不符")
        if category == "normal":
            category = "expense"
    if row["duplicateExpenses"]:
        issues.append("疑似重复费用")
        if category == "normal":
            category = "expense"
    if row["changed"]:
        issues.append("应付明细变动" if row["changed"] == 2 else "金额变动")
        if category == "normal":
            category = "changed"
    row.update(profit=profit, rate=calculated, issues=issues,
               category="reviewed" if row["reviewedAt"] else category)


def finance_history(db, shipment_id):
    with db.lock:
        records = db.conn.execute("""
            SELECT * FROM shipment_profit_history WHERE shipment_id=? ORDER BY id DESC
        """, (shipment_id,)).fetchall()

    def snapshot(record, prefix):
        values = [record[prefix + key] for key in ("income", "cost", "profit", "rate")]
        income, cost, dps_profit, dps_rate = [Decimal(str(v)) if v is not None else None for v in values]
        profit = rounded(income - cost) if income is not None and cost is not None else None
        return dict(income=income, cost=cost, profit=profit,
                    rate=margin(profit, income) if profit is not None else None,
                    dpsProfit=dps_profit, dpsRate=dps_rate)

    results = []
    for event in records:
        before = snapshot(event, "old_")
        after = snapshot(event, "new_")
        changes = []
        for key, old in before.items():
            new = after[key]
            if old != new:
                delta = new - old if new is not None and old is not None else None
                changes.append(dict(field=key, before=old, after=new, delta=delta))
        results.append(dict(id=event["id"], recordedAt=event["recorded_at"], changes=changes))
    return results


def report(db, start: date, end: date, *, freight_config=None, compare=True):
    lcl, params = fcl_only_filter_sql(include_fcl=False)
    with db.lock:
        rules = read_config(db.conn).rules
        by_channel = {code: rule for rule in rules for code in rule.channels}
        warnings = read_warnings(db.conn).rules
        warning_map = {code: rule for rule in warnings for code in rule.channels}
        threshold = int(get_setting(db.conn, THRESHOLD_KEY, "50"))
        records = db.conn.execute(f"""
            SELECT s.id, s.shipment_no AS shipmentNo, s.customer, s.transit_time AS transitTime,
                   s.channel_code AS channelCode, COALESCE(NULLIF(c.name_zh, ''), s.channel_code) AS channel,
                   s.country_code AS country, s.charged_weight AS weight,
                   s.actual_weight AS actualWeight, s.volume_cbm AS volumeCbm, s.dps_lnoff AS density,
                   (SELECT json_group_array(json_array(json_extract(line.value, '$.price'),
                                                       json_extract(line.value, '$.currency')))
                    FROM json_each(e.items) AS line
                    LEFT JOIN expense_type_codes t ON t.code=json_extract(line.value, '$.expenseId')
                    WHERE COALESCE(t.name_zh, json_extract(line.value, '$.expenseNameCh'))
                          IN ('比重减', '104-优惠-比重减')) AS discountLines,
                   (SELECT COUNT(*) FROM shipment_profit_history h WHERE h.shipment_id=s.id) AS historyCount,
                   EXISTS(SELECT 1 FROM shipment_expense_changes x WHERE x.waybill_id=s.waybill_id) AS hasExpenseChanges,
                   s.receivable_cny AS income, s.payable_cny AS cost,
                   s.profit_cny AS dpsProfit, s.profit_rate AS dpsRate,
                   COALESCE(s.waybill_id, '') <> '' AS hasWaybill,
                   CASE WHEN e.error IS NOT NULL THEN 'failed' ELSE COALESCE(e.state,'unchecked') END AS expenseState,
                   e.items AS expenseItems, e.synced_at AS expenseTime, e.attempted_at AS expenseAttempt, e.error AS expenseError,
                   e.freight AS freight, e.other AS otherCost,
                   r.reviewed_at AS reviewedAt, COALESCE(r.note, '') AS note, r.changed
            FROM shipments s
            LEFT JOIN channel_codes c ON c.code = s.channel_code
            LEFT JOIN shipment_expense_details e ON e.waybill_id=s.waybill_id
            LEFT JOIN shipment_profit_reviews r ON r.shipment_id = s.id
            WHERE s.transit_time >= ? AND s.transit_time < ?
              AND UPPER(TRIM(COALESCE(s.status_code, ''))) NOT IN ('4','CANCELLED','CANCELED','已取消')
              AND COALESCE(c.name_zh, '') <> '整柜' AND {lcl}
            ORDER BY s.transit_time DESC, s.shipment_no
        """, (start.isoformat(), (end + timedelta(days=1)).isoformat(), *params)).fetchall()
        config = freight_config or read_freight_config(db.conn)
        compare = compare and config.enabled and any(r["expenseState"] == "ok" for r in records)
        history = previous_rows(db.conn, start, config.days) if compare else []
    costs = comparisons(history, records, config) if compare else {}
    rows = []
    for record in records:
        row = dict(record)
        row["freightComparison"] = costs.get(row["id"])
        row["freightAlert"] = bool(row["freightComparison"] and row["freightComparison"]["alert"])
        for key in ("density", "actualWeight", "volumeCbm", "freight", "otherCost", "income", "cost", "dpsProfit", "dpsRate", "weight"):
            if row[key] is not None:
                value = Decimal(str(row[key]))
                row[key] = value if value.is_finite() else None
        row["densitySource"] = "DPS" if row["density"] is not None else None
        if row["density"] is None and (row["actualWeight"] or 0) > 0 and (row["volumeCbm"] or 0) > 0:
            row["density"] = row["actualWeight"] / row["volumeCbm"]
            row["densitySource"] = "本地计算"
        items = json.loads(row.pop("expenseItems") or "[]")
        row.update(reconcile_payable(items, row["cost"], row["expenseState"]))
        row["expenseVersion"] = expense_version(items, row["expenseState"])
        row["duplicateExpenses"] = bool(duplicate_indexes(items))
        code = (row["channelCode"] or "").strip()
        check_discount(row, by_channel.get(code, rules[0]))
        row["costComplete"] = (row["expenseState"] == "ok" and row["payableDifference"] == 0
                               and not row["duplicateExpenses"] and not row["densityWarning"])
        row["pendingFreight"] = None
        if row["expenseState"] == "estimate" and row["freight"] is not None:
            row["pendingFreight"] = sum(
                Decimal(x["totalPrice"]) for x in items
                if x["expenseNameCh"] == "运费" and freight_pending(x, Decimal(x["totalPrice"])))
        row["feeTotals"] = {}
        if row["costComplete"]:
            for item in items:
                name = item.get("expenseNameCh") or "未命名"
                row["feeTotals"][name] = row["feeTotals"].get(name, Decimal(0)) + Decimal(str(item["totalPrice"]))
        classify(row, threshold, warning_map.get(code, warnings[0]))
        rows.append(row)
    return rows, threshold


def profit_overview(rows):
    confirmed = [r for r in rows if r["category"] in ("reviewed", "normal")]
    pending = [r for r in rows if r["category"] not in ("reviewed", "normal")]
    return dict(**summarize(rows), confirmedProfit=summarize(confirmed)["profit"],
                pendingProfit=summarize(pending)["profit"], confirmedCount=len(confirmed),
                duplicates=sum(r["duplicateExpenses"] for r in rows),
                missingDiscount=sum(r["discountStatus"] == "discountMissing" for r in rows))


def cost_summary(rows):
    done = [r for r in rows if r.get("costComplete")]
    estimated = [r for r in rows if r.get("expenseState") == "estimate"]
    profits = [r["profit"] for r in done if r["profit"] is not None]
    fees = {}
    for row in done:
        for name, amount in row["feeTotals"].items():
            fees[name] = fees.get(name, Decimal(0)) + amount

    def freight_per(key):
        valid = [r for r in done if r["freight"] is not None and (r[key] or 0) > 0]
        if valid:
            return rounded(sum(r["freight"] for r in valid) / sum(r[key] for r in valid))
        return None

    return dict(costDone=len(done), costPending=len(rows) - len(done), estimated=len(estimated),
                estimatedFreight=rounded(sum(r["pendingFreight"] for r in estimated))
                if estimated and all(r["pendingFreight"] is not None for r in estimated) else None,
                completedProfit=rounded(sum(profits)) if profits else None,
                completedFreight=rounded(fees["运费"]) if "运费" in fees else None,
                freightPerKg=freight_per("weight"), freightPerCbm=freight_per("volumeCbm"),
                feeBreakdown=[dict(name=k, amount=rounded(v)) for k, v in sorted(fees.items())])


def summarize(rows):
    income = sum((r["income"] or 0 for r in rows), Decimal(0))
    cost = sum((r["cost"] or 0 for r in rows), Decimal(0))
    complete = [r for r in rows if r["income"] is not None and r["cost"] is not None]
    profit = sum((r["profit"] for r in complete), Decimal(0))
    base = sum((r["income"] for r in complete), Decimal(0))
    weighed = [r for r in complete if (r["weight"] or 0) > 0]
    weight = sum(r["weight"] for r in weighed)
    return dict(**cost_summary(rows), count=len(rows), income=rounded(income), cost=rounded(cost),
                profit=rounded(profit) if complete else None, rate=margin(profit, base),
                perKg=rounded(sum(r["profit"] for r in weighed) / weight) if weight else None,
                pending=sum(r["category"] not in ("reviewed", "normal") for r in rows),
                incomplete=len(rows) - len(complete))


def period_changes(groups, dimension, start, end):
    """只比较本次筛选覆盖的完整周期，使用成本已录完的利润差额。"""
    complete = {}
    for group in groups:
        first = date.fromisoformat(group["name"] + ("-01" if dimension == "month" else ""))
        length = monthrange(first.year, first.month)[1] if dimension == "month" else 7
        if first >= start and (end - first).days >= length - 1 and group["completedProfit"] is not None:
            complete[first] = group
    for first, group in complete.items():
        previous = first - timedelta(days=7 if dimension == "week" else 1) if first.year > 1 else None
        if dimension == "month":
            previous = previous.replace(day=1) if previous else None
            last_year = first.replace(year=first.year - 1) if first.year > 1 else None
        else:
            year, week, _ = first.isocalendar()
            try:
                last_year = date.fromisocalendar(year - 1, week, 1)
            except ValueError:  # 上一年可能没有第 53 周
                last_year = None
        for key, period in (("periodDelta", previous), ("yearDelta", last_year)):
            if period in complete:
                group[key] = group["completedProfit"] - complete[period]["completedProfit"]


def analyze(rows, dimension, *, include_ids=False, start=None, end=None):
    groups = {}
    for row in rows:
        day = date.fromisoformat(row["transitTime"][:10])
        if dimension == "week":
            key = (day - timedelta(days=day.weekday())).isoformat()
        elif dimension == "month":
            key = day.isoformat()[:7]
        else:
            key = (row[dimension] or "").strip() or "未填写"
        groups.setdefault(key, []).append(row)
    result = []
    for name, group in groups.items():
        item = dict(name=name, **summarize(group))
        if include_ids:
            item["shipmentIds"] = [row["id"] for row in group]
        result.append(item)
    if dimension in ("week", "month"):
        if start and end:
            period_changes(result, dimension, start, end)
        return sorted(result, key=lambda r: r["name"], reverse=True)
    return sorted(result, key=lambda r: (r["profit"] is not None, r["profit"] or 0), reverse=True)


def export_xlsx(rows, groups, dimension_label):
    from openpyxl import Workbook
    from openpyxl.utils import get_column_letter

    book = Workbook()
    sheet = book.active
    sheet.title = "拼箱利润核查"
    sheet.append(["运单号", "转运时间", "客户", "渠道", "国家", "计费重 kg", "应收", "应付",
                  "计算利润", "计算利润率 %", "DPS 利润", "DPS 利润率 %", "核查结果", "核查时间", "备注", "运费", "其他应付", "运费核对", "明细上次成功时间",
                  "实重 kg", "方数 m³", "比重 kg/m³", "比重来源", "比重减核对", "应录单价", "实录单价", "比重减规则",
                  "利润/公斤", "预警规则", "最低利润率 %", "最低利润/公斤", "计费重档位", "运费单价", "历史运费单价中位数", "历史票数", "涨幅 %", "应付明细合计", "明细减应付差额"])
    for r in rows:
        comparison = r["freightComparison"] or {}
        sheet.append([r[k] for k in ("shipmentNo", "transitTime", "customer", "channel", "country", "weight",
                      "income", "cost", "profit", "rate", "dpsProfit", "dpsRate")] +
                     ["、".join(r["issues"]) or "正常", r["reviewedAt"], r["note"], r["freight"], r["otherCost"],
                      LABELS[r["expenseState"]], r["expenseTime"], r["actualWeight"], r["volumeCbm"],
                      rounded(r["density"]) if r["density"] is not None else None, r["densitySource"],
                      r["discountLabel"], r["discountRate"],
                      "、".join(str(v) if v is not None else "缺失" for v in r["discountPrices"]), r["discountRule"],
                      r["perKg"], r["warningRule"], r["minRate"], r["minPerKg"]] +
                     [comparison.get(k) for k in ("band", "price", "median", "samples", "change")] +
                     [r["detailTotal"], r["payableDifference"]])
    analysis = book.create_sheet("利润分析")
    analysis.append([dimension_label, "票数", "应收", "应付", "利润", "综合利润率 %", "利润/公斤", "待核查", "金额不全"])
    if dimension_label in ("周一", "月份"):
        for header in ("已录完利润", "环比差额", "同比差额"):
            analysis.cell(1, analysis.max_column + 1, header)
    for group in groups:
        analysis.append([group[k] for k in ("name", "count", "income", "cost", "profit", "rate", "perKg", "pending", "incomplete")] +
                        ([group["completedProfit"], group.get("periodDelta"), group.get("yearDelta")]
                         if dimension_label in ("周一", "月份") else []))
    costs = book.create_sheet("成本分析")
    names = sorted({fee["name"] for g in groups for fee in g["feeBreakdown"] if fee["name"] != "运费"})
    costs.append([dimension_label, "票数", "成本已录完", "未录完", "运费待确认票数", "待确认运费",
                  "已录完利润", "运费", "运费/计费kg", "运费/实际m³", *names])
    for group in groups:
        fees = {fee["name"]: fee["amount"] for fee in group["feeBreakdown"]}
        costs.append([group[k] for k in ("name", "count", "costDone", "costPending", "estimated",
                      "estimatedFreight", "completedProfit", "completedFreight", "freightPerKg",
                      "freightPerCbm")] + [fees.get(name) for name in names])
    for tab in book:
        tab.freeze_panes = "B2"
        tab.auto_filter.ref = tab.dimensions
        for index, column in enumerate(tab.columns, 1):
            tab.column_dimensions[get_column_letter(index)].width = 24 if index <= 4 or index >= 13 else 16
            for cell in column:
                if isinstance(cell.value, str):
                    cell.data_type = "s"
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()
