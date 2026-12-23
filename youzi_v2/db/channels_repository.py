"""渠道管理（channel_codes 扩展字段）。"""

from __future__ import annotations

import sqlite3
from typing import Any

from .code_tables import delivery_method as parse_delivery_method
from .channel_seeds import CHANNEL_CATEGORIES, CHANNEL_SEEDS
from .channel_sla_rules_table import TABLE_NAME as SLA_TABLE
from .connection import Database
from .code_references import add_shipment_counts
from .datetime_util import now_str
from .shipments_table import TABLE_NAME as SHIPMENTS_TABLE

TABLE_NAME = "channel_codes"


def _row_to_api(row: sqlite3.Row) -> dict[str, Any]:
    sla_days: int | None = None
    sla_enabled: bool | None = None
    if "_sla_estimated_days" in row.keys() and row["_sla_estimated_days"] is not None:
        sla_days = int(row["_sla_estimated_days"])
        sla_enabled = bool(row["_sla_enabled"])
    return {
        "code": row["code"],
        "nameZh": row["name_zh"] or "",
        "nameEn": row["name_en"] or "",
        "country": row["country"] if "country" in row.keys() else "",
        "deliveryMethod": row["delivery_method"],
        "category": row["category"] if "category" in row.keys() else "",
        "note": row["note"] if "note" in row.keys() else "",
        "dpsChannelName": (
            row["dps_channel_name"] if "dps_channel_name" in row.keys() else ""
        )
        or "",
        "sortOrder": row["sort_order"],
        "isActive": bool(row["is_active"]),
        "slaEstimatedDays": sla_days,
        "slaEstimatedDaysMin": int(row["_sla_estimated_days_min"] or sla_days) if sla_days else None,
        "slaEstimatedDaysMax": sla_days,
        "slaEnabled": sla_enabled,
        "createdTime": row["created_time"],
        "updatedTime": row["updated_time"],
    }


_SLA_SELECT = """
    c.*,
    sla.estimated_days AS _sla_estimated_days,
    sla.estimated_days_min AS _sla_estimated_days_min,
    sla.enabled AS _sla_enabled
"""

_SLA_FROM = f"""
FROM {TABLE_NAME} c
LEFT JOIN channel_sla_rules sla ON sla.channel_code = c.code
    AND TRIM(COALESCE(sla.carrier_code, '')) = ''
    AND UPPER(COALESCE(sla.start_field, 'ATD')) = 'ATD'
"""


class ChannelsRepository:
    def __init__(self, database: Database) -> None:
        self._database = database

    @property
    def _conn(self) -> sqlite3.Connection:
        return self._database.conn

    @staticmethod
    def categories() -> list[str]:
        return list(CHANNEL_CATEGORIES)

    def list_rows(
        self,
        *,
        include_references: bool = False,
        search: str | None = None,
        country: str | None = None,
        category: str | None = None,
        delivery_method: str | None = None,
        active_only: bool | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> dict[str, Any]:
        limit = max(1, min(limit, 500))
        offset = max(0, offset)
        conditions: list[str] = []
        params: list[Any] = []
        if search and search.strip():
            q = f"%{search.strip()}%"
            conditions.append(
                "(c.code LIKE ? OR c.name_zh LIKE ? OR c.name_en LIKE ? OR c.country LIKE ?"
                " OR c.category LIKE ? OR c.note LIKE ? OR c.dps_channel_name LIKE ?)"
            )
            params.extend([q] * 7)
        if country and country.strip():
            conditions.append("c.country = ?")
            params.append(country.strip())
        if delivery_method:
            conditions.append("c.delivery_method = ?")
            params.append(parse_delivery_method({"delivery_method": delivery_method}))
        if category and category.strip():
            conditions.append("c.category = ?")
            params.append(category.strip())
        if active_only is True:
            conditions.append("c.is_active = 1")
        elif active_only is False:
            conditions.append("c.is_active = 0")
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        with self._database.lock:
            total = self._conn.execute(
                f"SELECT COUNT(*) AS c FROM {TABLE_NAME} c {where}",
                params,
            ).fetchone()["c"]
            rows = self._conn.execute(
                f"""
                SELECT {_SLA_SELECT}
                {_SLA_FROM}
                {where}
                ORDER BY c.sort_order ASC, c.code ASC
                LIMIT ? OFFSET ?
                """,
                [*params, limit, offset],
            ).fetchall()
            items = [_row_to_api(r) for r in rows]
            if include_references:
                add_shipment_counts(self._conn, TABLE_NAME, items)
        return {
            "items": items,
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    def get_row(self, code: str) -> dict[str, Any] | None:
        c = code.strip()
        with self._database.lock:
            row = self._conn.execute(
                f"""
                SELECT {_SLA_SELECT}
                {_SLA_FROM}
                WHERE c.code = ?
                """,
                (c,),
            ).fetchone()
        return _row_to_api(row) if row else None

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        payload = self._normalize_payload(data)
        code = payload["code"]
        if self.get_row(code):
            raise ValueError(f"渠道已存在: {code}")
        now = now_str()
        with self._database.lock:
            self._conn.execute(
                f"""
                INSERT INTO {TABLE_NAME} (
                    code, name_zh, name_en, country, category, delivery_method, note, dps_channel_name,
                    sort_order, is_active, created_time, updated_time
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    code,
                    payload["name_zh"],
                    payload["name_en"],
                    payload["country"],
                    payload["category"],
                    payload["delivery_method"] or "卡派/快递派",
                    payload["note"],
                    payload["dps_channel_name"],
                    payload["sort_order"],
                    payload["is_active"],
                    now,
                    now,
                ),
            )
            self._conn.commit()
        row = self.get_row(code)
        if row is None:
            raise RuntimeError("插入后读取失败")
        return row

    def update(self, code: str, data: dict[str, Any]) -> dict[str, Any]:
        old_code = code.strip()
        if data and data.keys() <= {"delivery_method", "deliveryMethod"}:
            method = parse_delivery_method(data)
            with self._database.lock, self._conn:
                if method is not None:
                    self._conn.execute(
                        f"UPDATE {TABLE_NAME} SET delivery_method = ?, updated_time = ? WHERE code = ?",
                        (method, now_str(), old_code),
                    )
                row = self.get_row(old_code)
                if row is None:
                    raise KeyError(old_code)
                return row
        payload = self._normalize_payload(data, for_update=True, existing_code=old_code)
        new_code = payload["code"]
        if new_code != old_code:
            if self.get_row(new_code):
                raise ValueError(f"渠道已存在: {new_code}")
        with self._database.lock:
            if new_code != old_code:
                self._conn.execute(
                    f"UPDATE {SHIPMENTS_TABLE} SET channel_code = ? WHERE channel_code = ?",
                    (new_code, old_code),
                )
            cur = self._conn.execute(
                f"""
                UPDATE {TABLE_NAME} SET
                    code = ?, name_zh = ?, name_en = ?, country = ?, category = ?, delivery_method = COALESCE(?, delivery_method), note = ?,
                    dps_channel_name = ?,
                    sort_order = ?, is_active = ?, updated_time = ?
                WHERE code = ?
                """,
                (
                    new_code,
                    payload["name_zh"],
                    payload["name_en"],
                    payload["country"],
                    payload["category"],
                    payload["delivery_method"],
                    payload["note"],
                    payload["dps_channel_name"],
                    payload["sort_order"],
                    payload["is_active"],
                    now_str(),
                    old_code,
                ),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                raise KeyError(old_code)
        row = self.get_row(new_code)
        if row is None:
            raise KeyError(old_code)
        return row

    def delete(self, code: str) -> bool:
        with self._database.lock:
            cur = self._conn.execute(
                f"DELETE FROM {TABLE_NAME} WHERE code = ?",
                (code.strip(),),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def seed_defaults(self) -> dict[str, int]:
        """清空渠道码表后按 CHANNEL_SEEDS 全量导入（不删运单，仅尽量把英文名映射到新 code）。"""
        now = now_str()
        with self._database.lock:
            deleted = self._conn.execute(f"SELECT COUNT(*) AS c FROM {TABLE_NAME}").fetchone()["c"]
            # 英文名 → 新 code（历史运单常存表格 name）
            for code, _zh, name_en, *_rest in CHANNEL_SEEDS:
                en = (name_en or "").strip()
                if en and en != code:
                    self._conn.execute(
                        f"""
                        UPDATE {SHIPMENTS_TABLE}
                        SET channel_code = ?, updated_time = ?
                        WHERE TRIM(COALESCE(channel_code, '')) = ?
                        """,
                        (code, now, en),
                    )
            self._conn.execute(f"DELETE FROM {SLA_TABLE}")
            self._conn.execute(f"DELETE FROM {TABLE_NAME}")
            self._conn.executemany(
                f"""
                INSERT INTO {TABLE_NAME} (
                    code, name_zh, name_en, country, category, note, dps_channel_name, delivery_method,
                    sort_order, is_active, created_time, updated_time
                ) VALUES (?, ?, ?, ?, ?, ?, ?, '卡派/快递派', ?, 1, ?, ?)
                """,
                [
                    (
                        code,
                        name_zh,
                        name_en or code,
                        country,
                        category,
                        note,
                        dps_channel_name,
                        sort_order,
                        now,
                        now,
                    )
                    for (
                        code,
                        name_zh,
                        name_en,
                        country,
                        category,
                        note,
                        dps_channel_name,
                        sort_order,
                    ) in CHANNEL_SEEDS
                ],
            )
            self._conn.commit()
        return {
            "inserted": len(CHANNEL_SEEDS),
            "updated": 0,
            "deleted": int(deleted or 0),
            "total": len(CHANNEL_SEEDS),
        }

    def _normalize_payload(
        self,
        data: dict[str, Any],
        *,
        for_update: bool = False,
        existing_code: str | None = None,
    ) -> dict[str, Any]:
        raw_code = data.get("code")
        if raw_code is not None:
            code = str(raw_code).strip()
        elif for_update and existing_code:
            code = existing_code.strip()
        else:
            code = ""
        if not for_update and not code:
            raise ValueError("渠道编码不能为空")
        if for_update and not code:
            raise ValueError("渠道编码不能为空")
        name_zh = (data.get("name_zh") or data.get("nameZh") or "").strip()
        name_en = (data.get("name_en") or data.get("nameEn") or code).strip()
        country = (data.get("country") or "").strip()
        category = (data.get("category") or "").strip()
        note = (data.get("note") or "").strip()
        dps_channel_name = (
            data.get("dps_channel_name")
            or data.get("dpsChannelName")
            or data.get("DPS_channelName")
            or ""
        ).strip()
        if category and category not in CHANNEL_CATEGORIES:
            raise ValueError(f"大类须为: {' / '.join(CHANNEL_CATEGORIES)}")
        sort_order = data.get("sort_order", data.get("sortOrder", 0))
        try:
            sort_order = int(sort_order)
        except (TypeError, ValueError):
            sort_order = 0
        is_active = data.get("is_active", data.get("isActive", True))
        if isinstance(is_active, str):
            is_active = is_active.strip().lower() in ("1", "true", "yes", "y", "是", "启用")
        return {
            "code": code,
            "name_zh": name_zh,
            "name_en": name_en,
            "country": country,
            "category": category,
            "delivery_method": parse_delivery_method(data),
            "note": note,
            "dps_channel_name": dps_channel_name,
            "sort_order": sort_order,
            "is_active": 1 if is_active else 0,
        }

    def lookup_code_by_dps_channel_name(self, dps_channel_name: str) -> str | None:
        """按 DPS 渠道名反查本地 channel_codes.code。"""
        name = (dps_channel_name or "").strip()
        if not name:
            return None
        with self._database.lock:
            row = self._conn.execute(
                f"""
                SELECT code FROM {TABLE_NAME}
                WHERE dps_channel_name = ? AND is_active = 1
                ORDER BY sort_order ASC, code ASC
                LIMIT 1
                """,
                (name,),
            ).fetchone()
        return str(row["code"]) if row else None
