import json
from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from ..context import LOGISTICS_CONFIG_PATH, _database
from ..db.app_settings_table import set_setting
from ..db.datetime_util import now_str
from ..services.freight_comparison import FreightConfig, KEY as FREIGHT_KEY, read_freight_config
from ..services.profit_discount_rules import DiscountConfig, WarningConfig, read_config, read_warnings, save_config
from ..services.payable_details import LABELS, duplicate_indexes, expense_changes, expense_version, refresh as refresh_details
from ..services.shipment_profit import THRESHOLD_KEY, analyze, export_xlsx, finance_history, profit_overview, reconcile_payable, refresh_finance, report, summarize

router = APIRouter(prefix="/api/v1/shipment-profit", tags=["shipment-profit"])
DIMENSIONS = {"customer": "客户", "channel": "渠道", "country": "国家", "week": "周一", "month": "月份"}


@router.get("")
def profit_report(start: date, end: date, dimension: Literal["customer", "channel", "country", "week", "month"] = "customer",
                  scope: Literal["all", "pending", "missing", "abnormal", "income", "normal", "reviewed", "confirmed", "weighed", "hasIncome", "hasCost", "changed", "lowProfit"] = "all",
                  expense: Literal["all", "unchecked", "failed", "empty", "missing", "estimate", "ok", "loss", "high", "history", "expenseChanges", "payableMismatch", "freightRise", "density", "discountMissing", "discountWrong", "duplicate"] = "all",
                  search: str = "", verified: bool = False, export: bool = False):
    if start > end or end == date.max:
        raise HTTPException(400, "请检查转运日期范围")
    with _database.lock:
        config = read_freight_config(_database.conn)
    rows, threshold = report(_database, start, end, freight_config=config)
    keyword = search.strip().casefold()
    if keyword:
        rows = [r for r in rows if any(keyword in (r[k] or "").casefold()
                                      for k in ("shipmentNo", "customer", "channel", "country", "note"))]
    if verified:
        rows = [r for r in rows if r["category"] in ("normal", "reviewed")]
    overview = profit_overview(rows) if not export else None
    expense_counts = {key: 0 for key in LABELS}
    expense_counts["freightRise"] = sum(r["freightAlert"] for r in rows)
    expense_counts["payableMismatch"] = sum(bool(r["payableDifference"]) for r in rows)
    expense_counts["expenseChanges"] = sum(r["hasExpenseChanges"] for r in rows)
    expense_counts["history"] = sum(r["historyCount"] > 0 for r in rows)
    expense_counts.update(duplicate=sum(r["duplicateExpenses"] for r in rows), all=len(rows), loss=0, high=0, density=0, discountMissing=0, discountWrong=0)
    for row in rows:
        expense_counts[row["expenseState"]] += 1
        expense_counts["loss"] += int("负利润" in row["issues"])
        expense_counts["high"] += int("疑似漏录" in row["issues"])
        expense_counts["density"] += int(row["densityWarning"])
        if row["discountStatus"] in ("discountMissing", "discountWrong"):
            expense_counts[row["discountStatus"]] += 1
    if expense in ("discountMissing", "discountWrong"):
        rows = [r for r in rows if r["discountStatus"] == expense]
    elif expense == "freightRise":
        rows = [r for r in rows if r["freightAlert"]]
    elif expense == "payableMismatch":
        rows = [r for r in rows if r["payableDifference"]]
    elif expense == "expenseChanges":
        rows = [r for r in rows if r["hasExpenseChanges"]]
    elif expense == "history":
        rows = [r for r in rows if r["historyCount"]]
    elif expense == "duplicate":
        rows = [r for r in rows if r["duplicateExpenses"]]
    elif expense == "density":
        rows = [r for r in rows if r["densityWarning"]]
    elif expense in ("loss", "high"):
        issue = "负利润" if expense == "loss" else "疑似漏录"
        rows = [r for r in rows if issue in r["issues"]]
    elif expense != "all":
        rows = [r for r in rows if r["expenseState"] == expense]
    counts = {k: 0 for k in ("missing", "abnormal", "income", "normal", "reviewed", "changed", "expense")}
    for row in rows:
        counts[row["category"]] += 1
    counts["changed"] = sum(bool(r["changed"]) for r in rows)
    counts["lowProfit"] = sum(r["lowProfit"] for r in rows)
    counts["all"] = len(rows)
    counts["pending"] = len(rows) - counts["normal"] - counts["reviewed"]
    if scope == "pending":
        rows = [r for r in rows if r["category"] not in ("normal", "reviewed")]
    elif scope == "confirmed":
        rows = [r for r in rows if r["category"] in ("reviewed", "normal")]
    elif scope == "weighed":
        rows = [r for r in rows if r["profit"] is not None and (r["weight"] or 0) > 0]
    elif scope in ("hasIncome", "hasCost"):
        field = "income" if scope == "hasIncome" else "cost"
        rows = [r for r in rows if r[field] is not None]
    elif scope == "lowProfit":
        rows = [r for r in rows if r["lowProfit"]]
    elif scope == "changed":
        rows = [r for r in rows if r["changed"]]
    elif scope != "all":
        rows = [r for r in rows if r["category"] == scope]
    groups = analyze(rows, dimension, include_ids=not export, start=start, end=end)
    if export:
        return Response(export_xlsx(rows, groups, DIMENSIONS[dimension]),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    return dict(items=rows, freightConfig=config, overview=overview, counts=counts, expenseCounts=expense_counts, threshold=threshold, summary=summarize(rows), groups=groups)


class ExpenseRefresh(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=10)


@router.post("/expenses")
def refresh_expenses(body: ExpenseRefresh):
    try:
        return refresh_details(_database, LOGISTICS_CONFIG_PATH, body.ids)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/expenses/{sid}")
def get_expenses(sid: str):
    with _database.lock:
        row = _database.conn.execute("""SELECT e.items,e.synced_at,e.error,s.payable_cny,e.state,s.waybill_id FROM shipments s
            LEFT JOIN shipment_expense_details e ON e.waybill_id=s.waybill_id WHERE s.id=?""", (sid,)).fetchone()
        changes = expense_changes(_database.conn, row[5]) if row else []
    if not row:
        raise HTTPException(404, "运单不存在")
    items = json.loads(row[0] or "[]")
    repeated = set(duplicate_indexes(items))
    return dict(items=[dict(item, duplicate=i in repeated) for i, item in enumerate(items)],
                changes=changes, syncedAt=row[1], error=row[2], cost=row[3],
                **reconcile_payable(items, row[3], "failed" if row[2] is not None else row[4] or "unchecked"))


@router.get("/history/{sid}")
def profit_history(sid: str):
    return {"items": finance_history(_database, sid)}


class FinanceRefresh(BaseModel):
    shipmentNos: list[str] = Field(min_length=1)


@router.post("/refresh")
def refresh(body: FinanceRefresh):
    return refresh_finance(_database, LOGISTICS_CONFIG_PATH, body.shipmentNos)


class ReviewItem(BaseModel):
    id: str
    income: float | None
    cost: float | None
    dpsProfit: float | None
    dpsRate: float | None
    expenseVersion: str | None = None


class ReviewInput(BaseModel):
    items: list[ReviewItem] = Field(min_length=1)
    reviewed: bool | None = None
    note: str | None = Field(None, max_length=500)


@router.put("/review")
def review(body: ReviewInput):
    if body.reviewed is None and body.note is None:
        raise HTTPException(400, "请指定核查操作")
    with _database.lock, _database.conn as conn:
        for item in body.items:
            current = conn.execute("""
                SELECT s.receivable_cny, s.payable_cny, s.profit_cny, s.profit_rate, e.items,
                       CASE WHEN e.error IS NOT NULL THEN 'failed' ELSE COALESCE(e.state, 'unchecked') END
                FROM shipments s LEFT JOIN shipment_expense_details e ON e.waybill_id=s.waybill_id
                WHERE s.id = ?
            """, (item.id,)).fetchone()
            if current is None or current[:4] != (item.income, item.cost, item.dpsProfit, item.dpsRate):
                raise HTTPException(409, "运单金额已变化，请刷新后重新核查")
            if body.reviewed and item.expenseVersion != expense_version(json.loads(current[4] or "[]"), current[5]):
                raise HTTPException(409, "应付明细已变化，请刷新后重新核查")
            conn.execute("""
                INSERT INTO shipment_profit_reviews (shipment_id, note, reviewed_at) VALUES (?, ?, ?)
                ON CONFLICT(shipment_id) DO UPDATE SET
                  note = CASE WHEN ? THEN excluded.note ELSE note END,
                  changed = CASE WHEN excluded.reviewed_at IS NOT NULL THEN 0 ELSE changed END,
                  reviewed_at = CASE WHEN ? THEN excluded.reviewed_at ELSE reviewed_at END
            """, (item.id, (body.note or "").strip(), now_str() if body.reviewed else None,
                  body.note is not None, body.reviewed is not None))
    return {"ok": True}


def _channel_rules(reader):
    with _database.lock:
        config = reader(_database.conn)
        channels = _database.conn.execute("""
            SELECT code, name_zh FROM channel_codes WHERE TRIM(code) <> ''
            ORDER BY name_zh, code
        """).fetchall()
    return {**config.model_dump(), "channels": [
        {"value": code, "label": f"{name} · {code}" if name else code} for code, name in channels
    ]}


@router.get("/discount-rules")
def discount_rules():
    return _channel_rules(read_config)


@router.get("/warning-rules")
def warning_rules():
    return _channel_rules(read_warnings)


@router.put("/warning-rules")
def update_warning_rules(body: WarningConfig):
    return _save_channel_rules(body)


@router.put("/discount-rules")
def update_discount_rules(body: DiscountConfig):
    return _save_channel_rules(body)


def _save_channel_rules(body):
    with _database.lock, _database.conn as conn:
        try:
            return save_config(conn, body)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc


class Threshold(BaseModel):
    high: int = Field(ge=1, le=100)
    freightConfig: FreightConfig | None = None


@router.put("/threshold")
def set_threshold(body: Threshold):
    with _database.lock, _database.conn as conn:
        set_setting(conn, THRESHOLD_KEY, body.high)
        if body.freightConfig is not None:
            set_setting(conn, FREIGHT_KEY, body.freightConfig.model_dump_json())
    return {"ok": True}
