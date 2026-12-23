"""DPS 费用类型全量同步。"""

import calendar
import threading
from datetime import datetime
from pathlib import Path

import requests

from ..db.app_settings_table import get_setting, set_setting
from ..db.connection import Database
from ..db.datetime_util import now_str
from .shipment_query_config import load_config_json, resolve_dps_authorization

LAST_SYNC = "expense_types_last_sync"
_sync_lock = threading.Lock()


def is_due(last: str | None, now: datetime) -> bool:
    if not last:
        return True
    try:
        previous = datetime.fromisoformat(last)
        year = previous.year + int(previous.month == 12)
        month = previous.month % 12 + 1
        day = min(previous.day, calendar.monthrange(year, month)[1])
        return now >= previous.replace(year=year, month=month, day=day)
    except (TypeError, ValueError):
        return True


def _fetch(path: Path) -> dict[str, tuple[str, str, str]]:
    try:
        config = load_config_json(path)
    except (OSError, ValueError):
        raise ValueError("无法读取 DPS 配置") from None
    block = config.get("dps_getExpenseType")
    if not isinstance(block, dict) or not block.get("url"):
        raise ValueError("请配置 dps_getExpenseType.url")
    method = str(block.get("method") or "GET").strip().upper()
    if method not in ("GET", "POST"):
        raise ValueError("费用类型查询仅支持 GET 或 POST")
    auth = resolve_dps_authorization(config, block)
    if not auth:
        raise ValueError("缺少 DPS 鉴权配置")
    try:
        response = requests.request(
            method, block["url"], headers={"Authorization": auth, "Accept": "application/json"},
            timeout=30, allow_redirects=False,
        )
        if response.status_code != 200:
            raise ValueError(f"费用类型查询失败 HTTP {response.status_code}")
        payload = response.json()
    except requests.RequestException:
        raise ValueError("费用类型查询失败，请检查网络和 DPS 配置") from None
    if not isinstance(payload, dict) or str(payload.get("code")) != "200":
        raise ValueError("DPS 未确认费用类型查询成功")
    entries = payload.get("data")
    if not isinstance(entries, list) or not entries:
        raise ValueError("费用类型列表为空或格式错误，已保留原码表")
    rows = {}
    for item in entries:
        if not isinstance(item, dict):
            raise ValueError("费用类型格式错误")
        code = str(item.get("id") or "").strip()
        name = str(item.get("expenseNameCh") or "").strip()
        if not code or not name or code in rows:
            raise ValueError("费用类型缺少 ID、中文名或 ID 重复，已保留原码表")
        rows[code] = (name, str(item.get("expenseNameEn") or "").strip(), str(item.get("remark") or "").strip())
    return rows


def sync_expense_types(database: Database, path: Path, *, force: bool = False) -> dict | None:
    if not _sync_lock.acquire(blocking=False):
        raise ValueError("费用类型正在同步，请稍后再试")
    try:
        conn = database.conn
        with database.lock:
            if not force and not is_due(get_setting(conn, LAST_SYNC), datetime.now()):
                return None
        rows = _fetch(path)
        with database.lock, conn:
            stamp = now_str()
            conn.executemany("""
                INSERT INTO expense_type_codes
                    (code, name_zh, name_en, note, sort_order, created_time, updated_time)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(code) DO UPDATE SET
                    name_zh=excluded.name_zh, name_en=excluded.name_en, note=excluded.note,
                    sort_order=excluded.sort_order, is_active=1, updated_time=excluded.updated_time
                """, [(code, *values, i, stamp, stamp) for i, (code, values) in enumerate(rows.items())])
            # 保留历史费用关联，重新出现的 ID 随上面的写入恢复启用。
            missing = [(stamp, r[0]) for r in conn.execute(
                "SELECT code FROM expense_type_codes WHERE is_active=1"
            ) if r[0] not in rows]
            conn.executemany("UPDATE expense_type_codes SET is_active=0, updated_time=? WHERE code=?",
                             missing)
            set_setting(conn, LAST_SYNC, stamp)
        return {"count": len(rows), "lastSyncTime": stamp}
    finally:
        _sync_lock.release()
