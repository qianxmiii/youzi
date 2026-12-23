"""按 DPS 运单 ID 保存最近一次成功的应付明细。"""
import hashlib
import json
from collections import Counter
import threading
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

import requests

from ..db.datetime_util import now_str
from .shipment_query_config import load_config_json, resolve_dps_authorization

LABELS = {"unchecked": "未核对", "failed": "查询失败", "empty": "未录应付",
          "missing": "缺少运费", "estimate": "运费待确认", "ok": "已录运费"}
FIELDS = ("id", "expenseId", "expenseNameCh", "price", "quantity", "currency",
          "exchangeRate", "totalPrice", "remark", "createTime", "updateTime")
_lock = threading.RLock()
DAILY_KEY = "payable_details.last_auto_date"
SHANGHAI = timezone(timedelta(hours=8))


def _amount(value):
    try:
        n = Decimal(value)
        if n.is_finite() and abs(n) < Decimal("1e20"):
            return n
    except (InvalidOperation, TypeError):
        pass
    raise ValueError("费用金额格式异常")


def _normalized_number(raw):
    text = "" if raw is None else str(raw).strip()
    try:
        value = Decimal(text)
        if value.is_finite() and -100 <= value.adjusted() <= 100:
            return format(value.normalize(), "f") if value else "0"
    except InvalidOperation:
        pass
    return text


def _line_key(line):
    currency = str(line.get("currency") or "").strip().upper()
    return (str(line.get("expenseId") or line.get("expenseNameCh") or "").strip(),
            "CNY" if currency == "1" else currency,
            *(_normalized_number(line.get(k)) for k in ("price", "quantity", "totalPrice", "exchangeRate")),
            str(line.get("remark") or "").strip())


def duplicate_indexes(items):
    keys = [_line_key(line) for line in items]
    counts = Counter(keys)
    return [i for i, key in enumerate(keys)
            if counts[key] > 1 and key[0] and key[1] and key[4] not in ("", "0")]


def expense_version(items, state=None):
    # Ignore response order and synchronization timestamps, retain repeated lines.
    entries = sorted((str(line.get("id") or ""), _line_key(line)) for line in items)
    return hashlib.sha256(json.dumps((state, entries), ensure_ascii=False).encode()).hexdigest()


def record_changes(conn, waybill, previous, current, stamp):
    old = {item["id"]: item for item in previous}
    new = {item["id"]: item for item in current}
    for key in old.keys() | new.keys():
        before, after = old.get(key), new.get(key)
        if before and after and _line_key(before) == _line_key(after):
            continue
        conn.execute("""INSERT INTO shipment_expense_changes
                        (waybill_id, recorded_at, before_item, after_item) VALUES (?,?,?,?)""",
                     (waybill, stamp, before and json.dumps(before, ensure_ascii=False),
                      after and json.dumps(after, ensure_ascii=False)))


def expense_changes(conn, waybill):
    rows = conn.execute("""SELECT id, recorded_at, before_item, after_item
                           FROM shipment_expense_changes WHERE waybill_id=? ORDER BY id DESC""", (waybill,))
    return [dict(id=key, recordedAt=stamp, before=before and json.loads(before),
                 after=after and json.loads(after)) for key, stamp, before, after in rows]


def save_details(conn, waybill, result, stamp):
    previous = conn.execute("SELECT items, state, synced_at FROM shipment_expense_details WHERE waybill_id=?",
                            (waybill,)).fetchone()
    if previous and previous[2]:
        record_changes(conn, waybill, json.loads(previous[0]), json.loads(result[0]), stamp)
    if (not previous or previous[1] != result[3] or
            expense_version(json.loads(previous[0])) != expense_version(json.loads(result[0]))):
        conn.execute("""UPDATE shipment_profit_reviews SET reviewed_at=NULL, changed=2
                        WHERE reviewed_at IS NOT NULL AND shipment_id IN
                        (SELECT id FROM shipments WHERE waybill_id=?)""", (waybill,))
    conn.execute("""INSERT INTO shipment_expense_details
        (waybill_id,items,freight,other,state,synced_at,attempted_at)
        VALUES (?,?,?,?,?,?,?) ON CONFLICT(waybill_id) DO UPDATE SET
        items=excluded.items,freight=excluded.freight,other=excluded.other,state=excluded.state,
        synced_at=excluded.synced_at,attempted_at=excluded.attempted_at,error=NULL""",
                 (waybill, *result, stamp, stamp))


def freight_pending(item, total):
    return (total <= 0 or not item["price"] or _amount(item["price"]) <= 0
            or any(word in item["remark"] for word in ("单价暂无", "暂估", "待定", "暂定")))


def parse(payload, waybill, catalog):
    if not isinstance(payload, dict) or str(payload.get("code")) != "200" or not isinstance(payload.get("data"), list):
        raise ValueError("DPS 未返回有效应付明细")
    items, seen = [], set()
    freight = other = Decimal(0)
    found = estimated = mixed = False
    for raw in payload["data"]:
        if not isinstance(raw, dict) or str(raw.get("waybillId")) != waybill:
            raise ValueError("应付明细与运单不匹配")
        item = {key: str(raw[key]).strip() if raw.get(key) is not None else "" for key in FIELDS}
        if not item["id"] or item["id"] in seen or not item["expenseId"]:
            raise ValueError("费用标识缺失或重复")
        seen.add(item["id"])
        name = catalog.get(item["expenseId"]) or item["expenseNameCh"]
        if not name:
            raise ValueError("费用类型未识别")
        item["expenseNameCh"] = name
        total = _amount(item["totalPrice"])
        mixed |= item["currency"] not in ("1", "CNY")
        if name == "运费":
            found = True
            freight += total
            estimated |= freight_pending(item, total)
        else:
            other += total
        items.append(item)
    if not items:
        state = "empty"
    elif not found:
        state = "missing"
    else:
        state = "estimate" if estimated else "ok"
    return (json.dumps(items, ensure_ascii=False), None if mixed or not found else str(freight),
            None if mixed or not items else str(other), state)


def _fetch(session, url, auth, waybill, catalog):
    response = session.get(url, params={"WaybillId": waybill}, headers={"Authorization": auth},
                           timeout=15, allow_redirects=False)
    if response.status_code != 200:
        raise ValueError(f"DPS 请求失败 HTTP {response.status_code}")
    return parse(response.json(), waybill, catalog)


def refresh(db, path, ids, *, automatic=False, stop=None):
    if not _lock.acquire(blocking=False):
        raise ValueError("应付明细正在更新，请稍后重试")
    try:
        try:
            config = load_config_json(path)
        except (OSError, ValueError):
            raise ValueError("无法读取 DPS 配置") from None
        block = config.get("dps_getExpenseDetails")
        if not isinstance(block, dict) or not block.get("url") or str(block.get("method", "GET")).upper() != "GET":
            raise ValueError("请配置 dps_getExpenseDetails 查询地址和 GET 方法")
        auth = resolve_dps_authorization(config, block)
        if not auth:
            raise ValueError("缺少 DPS 授权")
        with db.lock:
            catalog = dict(db.conn.execute("SELECT code,name_zh FROM expense_type_codes"))
        updated, errors, consecutive = 0, [], 0
        with requests.Session() as session:
            for sid in dict.fromkeys(ids):
                if stop and stop.is_set():
                    break
                with db.lock:
                    row = db.conn.execute("SELECT waybill_id,shipment_no FROM shipments WHERE id=?", (sid,)).fetchone()
                if not row or not row[0]:
                    errors.append(f"{row[1] if row else '运单'} 缺少 DPS 运单 ID")
                    continue
                waybill, number = row
                error = None
                try:
                    result = _fetch(session, block["url"], auth, waybill, catalog)
                except requests.RequestException:
                    error = "网络或响应异常"
                except ValueError as exc:
                    error = str(exc)
                stamp = now_str()
                with db.lock, db.conn as conn:
                    if error:
                        conn.execute("""INSERT INTO shipment_expense_details(waybill_id,attempted_at,error)
                            VALUES (?,?,?) ON CONFLICT(waybill_id) DO UPDATE SET
                            attempted_at=excluded.attempted_at,error=excluded.error""", (waybill, stamp, error))
                        errors.append(f"{number} {error}")
                        consecutive += 1
                    else:
                        save_details(conn, waybill, result, stamp)
                        updated += 1
                        consecutive = 0
                if automatic and consecutive >= 3:
                    break
        return {"updated": updated, "errors": errors, "failed": len(errors)}
    finally:
        _lock.release()


def daily_check(db, path, stop, *, today=None):
    from .shipment_profit import report

    today = today or date.today()
    rows, _ = report(db, today - timedelta(days=today.weekday() + 7), today, compare=False)
    ids = [row["id"] for row in rows if (row["expenseState"] != "ok"
           or row["discountStatus"] in ("discountMissing", "discountWrong"))
           and row["hasWaybill"] and (row["expenseAttempt"] or "")[:10] != today.isoformat()]
    if ids:
        refresh(db, path, ids, automatic=True, stop=stop)


def run_if_due(db, path, stop, now):
    """返回当日是否已经安排补查。手动更新占用时稍后再试。"""
    if now.hour < 9 or stop.is_set() or not _lock.acquire(blocking=False):
        return False
    try:
        # 请求前原子登记，热加载及多个进程共用同一数据库时也只触发一次。
        with db.lock, db.conn as conn:
            claimed = conn.execute("""
                INSERT INTO app_settings(key, value, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                WHERE app_settings.value < excluded.value
            """, (DAILY_KEY, now.date().isoformat(), now.isoformat(timespec="seconds"))).rowcount
        if claimed:
            daily_check(db, path, stop, today=now.date())
        return True
    finally:
        _lock.release()


def daily_worker(db, path, stop):
    handled = None
    while not stop.is_set():
        now = datetime.now(SHANGHAI)
        if now.hour >= 9 and handled != now.date():
            try:
                if run_if_due(db, path, stop, now):
                    handled = now.date()
            except Exception as exc:
                print(f"[定时同步] 应付明细补查失败（{type(exc).__name__}）")
        # 仅检查本机时钟，休眠唤醒后也能补跑；临近 9 点时对齐整点。
        due = now.replace(hour=9, minute=0, second=0, microsecond=0)
        stop.wait(min(60, (due - now).total_seconds()) if now < due else 60)
