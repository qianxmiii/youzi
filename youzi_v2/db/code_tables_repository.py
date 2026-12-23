"""业务码表 CRUD（channel / country / address / carrier / port / status）。"""

from __future__ import annotations

import re
import sqlite3
from typing import Any

from .amz_update_port_rules import LEGS, RULE_KINDS, TRANSPORT_MODES
from .channel_seeds import CHANNEL_CATEGORIES
from .code_tables import delivery_method, list_code_tables
from .shipment_exception_phase import DEFAULT_EXCEPTION_PHASE, normalize_exception_phase
from .connection import Database
from .code_references import add_shipment_counts, shipment_references
from .datetime_util import now_str
from .shipments_repository import ShipmentsRepository

_ALLOWED_TABLES = frozenset(list_code_tables())

_TABLE_LABELS: dict[str, str] = {
    "expense_type_codes": "费用类型",
    "commerce_mark_codes": "港前运单标识",
    "channel_codes": "渠道",
    "country_codes": "国家",
    "address_codes": "地址代码",
    "carrier_codes": "承运商",
    "port_codes": "港口",
    "shipment_status_codes": "运单状态",
    "shipment_exception_codes": "运单异常",
    "shipment_route_status_codes": "轨迹明细状态",
    "amz_update_port_rules": "亚马逊推送港口",
}

_PORT_TYPES = frozenset({"origin", "destination", "both"})


def table_label(table: str) -> str:
    return _TABLE_LABELS.get(table, table)


def validate_table(table: str) -> str:
    name = table.strip()
    if name not in _ALLOWED_TABLES:
        raise ValueError(f"未知码表: {table}")
    return name


def _writable_table(table: str) -> str:
    name = validate_table(table)
    if name == "expense_type_codes":
        raise ValueError("费用类型由 DPS 同步，请在 DPS 维护")
    return name


def list_table_meta() -> list[dict[str, Any]]:
    return [
        {
            "table": name,
            "label": _TABLE_LABELS[name],
            "hasMarkFields": name == "commerce_mark_codes",
            "hasPortType": name == "port_codes",
            "hasChannelFields": name == "channel_codes",
            "hasCarrierFields": name == "carrier_codes",
            "hasRouteStatusFields": name == "shipment_route_status_codes",
            "hasExceptionPhaseFields": name == "shipment_exception_codes",
            "hasAmzPortRuleFields": name == "amz_update_port_rules",
        }
        for name in sorted(_ALLOWED_TABLES)
    ]


def _row_to_api(table: str, row: sqlite3.Row) -> dict[str, Any]:
    out: dict[str, Any] = {
        "code": row["code"],
        "nameZh": row["name_zh"],
        "nameEn": row["name_en"],
        "sortOrder": row["sort_order"],
        "isActive": bool(row["is_active"]),
        "createdTime": row["created_time"],
        "updatedTime": row["updated_time"],
    }
    if table == "expense_type_codes":
        out["note"] = row["note"]
    if table == "commerce_mark_codes":
        out["color"] = row["color"]
    if table == "port_codes":
        out["portType"] = row["port_type"]
    if table == "channel_codes":
        out["country"] = row["country"] if "country" in row.keys() else ""
        out["deliveryMethod"] = row["delivery_method"]
        out["category"] = row["category"] if "category" in row.keys() else ""
        out["note"] = row["note"] if "note" in row.keys() else ""
        out["dpsChannelName"] = (
            row["dps_channel_name"] if "dps_channel_name" in row.keys() else ""
        ) or ""
    if table == "carrier_codes":
        out["carrierId"] = row["carrier_id"] if "carrier_id" in row.keys() else ""
    if table == "shipment_route_status_codes":
        out["dpsStatus"] = row["dps_status"] if "dps_status" in row.keys() else ""
    if table == "shipment_exception_codes":
        out["phaseCategory"] = (
            row["phase_category"] if "phase_category" in row.keys() else DEFAULT_EXCEPTION_PHASE
        ) or DEFAULT_EXCEPTION_PHASE
    if table == "amz_update_port_rules":
        out["transportMode"] = row["transport_mode"] if "transport_mode" in row.keys() else ""
        out["countryCode"] = row["country_code"] if "country_code" in row.keys() else ""
        out["leg"] = row["leg"] if "leg" in row.keys() else ""
        out["portCode"] = row["port_code"] if "port_code" in row.keys() else ""
        out["ruleKind"] = row["rule_kind"] if "rule_kind" in row.keys() else ""
        out["matchText"] = row["match_text"] if "match_text" in row.keys() else ""
        out["isDefault"] = bool(row["is_default"]) if "is_default" in row.keys() else False
    return out


def _sync_shipments_channel_code(
    database: Database,
    code: str,
    name_zh: str,
    *extra_names: str,
) -> int:
    return ShipmentsRepository(database).replace_channel_code_matching_names(
        code,
        name_zh,
        *extra_names,
    )


def _sync_shipments_carrier_code(
    database: Database,
    code: str,
    name_zh: str,
    *extra_names: str,
) -> int:
    return ShipmentsRepository(database).replace_carrier_code_matching_names(
        code,
        name_zh,
        *extra_names,
    )


class CodeTablesRepository:
    def __init__(self, database: Database) -> None:
        self._database = database

    @property
    def _conn(self) -> sqlite3.Connection:
        return self._database.conn

    def list_rows(
        self,
        table: str,
        *,
        include_references: bool = False,
        search: str | None = None,
        active_only: bool | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> dict[str, Any]:
        t = validate_table(table)
        limit = max(1, min(limit, 500))
        offset = max(0, offset)
        conditions: list[str] = []
        params: list[Any] = []
        if active_only is not None:
            conditions.append("is_active = ?")
            params.append(int(active_only))
        if search and search.strip():
            q = f"%{search.strip()}%"
            extra_fields = {
                "expense_type_codes": ("note",),
                "carrier_codes": ("carrier_id",),
                "channel_codes": ("country", "category", "note", "dps_channel_name"),
                "shipment_route_status_codes": ("dps_status",),
                "port_codes": ("port_type",),
                "amz_update_port_rules": ("country_code", "port_code", "match_text", "transport_mode"),
            }
            fields = ("code", "name_zh", "name_en", *extra_fields.get(t, ()))
            conditions.append("(" + " OR ".join(f"{field} LIKE ?" for field in fields) + ")")
            params.extend([q] * len(fields))
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        with self._database.lock:
            total = self._conn.execute(
                f"SELECT COUNT(*) AS c FROM {t} {where}",
                params,
            ).fetchone()["c"]
            rows = self._conn.execute(
                f"""
                SELECT * FROM {t} {where}
                ORDER BY sort_order ASC, code ASC
                LIMIT ? OFFSET ?
                """,
                [*params, limit, offset],
            ).fetchall()
            items = [_row_to_api(t, r) for r in rows]
            if include_references:
                add_shipment_counts(self._conn, t, items)
        return {
            "table": t,
            "label": table_label(t),
            "items": items,
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    def references(self, table: str, code: str, ambiguous: bool = False,
                   limit: int = 20, offset: int = 0) -> dict[str, Any]:
        with self._database.lock:
            return shipment_references(self._conn, table, code, ambiguous, limit, offset)

    def set_active(self, table: str, code: str, active: bool) -> bool:
        t = _writable_table(table)
        with self._database.lock:
            cur = self._conn.execute(
                f"UPDATE {t} SET is_active = ?, updated_time = ? WHERE code = ?",
                (int(active), now_str(), code),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def get_row(self, table: str, code: str) -> dict[str, Any] | None:
        t = validate_table(table)
        c = code.strip()
        with self._database.lock:
            row = self._conn.execute(
                f"SELECT * FROM {t} WHERE code = ?",
                (c,),
            ).fetchone()
        return _row_to_api(t, row) if row else None

    def insert_row(self, table: str, data: dict[str, Any]) -> dict[str, Any]:
        t = _writable_table(table)
        payload = self._normalize_payload(t, data)
        code = payload["code"]
        now = now_str()
        with self._database.lock:
            if t == "port_codes":
                self._conn.execute(
                    f"""
                    INSERT INTO {t} (
                        code, name_zh, name_en, port_type,
                        sort_order, is_active, created_time, updated_time
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        code,
                        payload["name_zh"],
                        payload["name_en"],
                        payload["port_type"],
                        payload["sort_order"],
                        payload["is_active"],
                        now,
                        now,
                    ),
                )
            elif t == "channel_codes":
                self._conn.execute(
                    f"""
                    INSERT INTO {t} (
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
            elif t == "carrier_codes":
                self._conn.execute(
                    f"""
                    INSERT INTO {t} (
                        code, name_zh, name_en, carrier_id,
                        sort_order, is_active, created_time, updated_time
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        code,
                        payload["name_zh"],
                        payload["name_en"],
                        payload["carrier_id"],
                        payload["sort_order"],
                        payload["is_active"],
                        now,
                        now,
                    ),
                )
            elif t == "shipment_route_status_codes":
                self._conn.execute(
                    f"""
                    INSERT INTO {t} (
                        code, name_zh, name_en, dps_status,
                        sort_order, is_active, created_time, updated_time
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        code,
                        payload["name_zh"],
                        payload["name_en"],
                        payload["dps_status"],
                        payload["sort_order"],
                        payload["is_active"],
                        now,
                        now,
                    ),
                )
            elif t == "shipment_exception_codes":
                self._conn.execute(
                    f"""
                    INSERT INTO {t} (
                        code, name_zh, name_en, phase_category,
                        sort_order, is_active, created_time, updated_time
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        code,
                        payload["name_zh"],
                        payload["name_en"],
                        payload["phase_category"],
                        payload["sort_order"],
                        payload["is_active"],
                        now,
                        now,
                    ),
                )
            elif t == "amz_update_port_rules":
                self._conn.execute(
                    f"""
                    INSERT INTO {t} (
                        code, name_zh, name_en, transport_mode, country_code, leg,
                        port_code, rule_kind, match_text, is_default,
                        sort_order, is_active, created_time, updated_time
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        code,
                        payload["name_zh"],
                        payload["name_en"],
                        payload["transport_mode"],
                        payload["country_code"],
                        payload["leg"],
                        payload["port_code"],
                        payload["rule_kind"],
                        payload["match_text"],
                        payload["is_default"],
                        payload["sort_order"],
                        payload["is_active"],
                        now,
                        now,
                    ),
                )
            else:
                self._conn.execute(
                    f"""
                    INSERT INTO {t} (
                        code, name_zh, name_en, sort_order, is_active,
                        created_time, updated_time
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        code,
                        payload["name_zh"],
                        payload["name_en"],
                        payload["sort_order"],
                        payload["is_active"],
                        now,
                        now,
                    ),
                )
            if t == "commerce_mark_codes":
                self._conn.execute(f"UPDATE {t} SET color=? WHERE code=?",(payload["color"],code))
            self._conn.commit()
        replaced = 0
        if t == "channel_codes":
            replaced = _sync_shipments_channel_code(
                self._database,
                code,
                payload["name_zh"],
            )
        elif t == "carrier_codes":
            target = (payload["carrier_id"] or code).strip()
            extras: list[str] = []
            if payload["carrier_id"] and code != target:
                extras.append(code)
            replaced = _sync_shipments_carrier_code(
                self._database,
                target,
                payload["name_zh"],
                *extras,
            )
        row = self.get_row(t, code)
        if row is None:
            raise RuntimeError("插入后读取失败")
        if replaced and t == "channel_codes":
            row["shipmentsChannelCodeReplaced"] = replaced
        if replaced and t == "carrier_codes":
            row["shipmentsCarrierCodeReplaced"] = replaced
        return row

    def update_row(self, table: str, code: str, data: dict[str, Any]) -> dict[str, Any]:
        t = _writable_table(table)
        c = code.strip()
        payload = self._normalize_payload(t, data, for_update=True)
        sets = ["name_zh = ?", "name_en = ?", "sort_order = ?", "is_active = ?", "updated_time = ?"]
        vals: list[Any] = [
            payload["name_zh"],
            payload["name_en"],
            payload["sort_order"],
            payload["is_active"],
            now_str(),
        ]
        if t == "commerce_mark_codes":
            sets.append("color = ?")
            vals.append(payload["color"])
        if t == "port_codes":
            sets.insert(2, "port_type = ?")
            vals.insert(2, payload["port_type"])
        if t == "channel_codes":
            sets[1:1] = ["country = ?", "category = ?", "delivery_method = COALESCE(?, delivery_method)", "note = ?", "dps_channel_name = ?"]
            vals[1:1] = [
                payload["country"],
                payload["category"],
                payload["delivery_method"],
                payload["note"],
                payload["dps_channel_name"],
            ]
        if t == "carrier_codes":
            sets.insert(2, "carrier_id = ?")
            vals.insert(2, payload["carrier_id"])
        if t == "shipment_route_status_codes":
            sets.insert(2, "dps_status = ?")
            vals.insert(2, payload["dps_status"])
        if t == "shipment_exception_codes":
            sets.insert(2, "phase_category = ?")
            vals.insert(2, payload["phase_category"])
        if t == "amz_update_port_rules":
            sets[1:1] = [
                "transport_mode = ?",
                "country_code = ?",
                "leg = ?",
                "port_code = ?",
                "rule_kind = ?",
                "match_text = ?",
                "is_default = ?",
            ]
            vals[1:1] = [
                payload["transport_mode"],
                payload["country_code"],
                payload["leg"],
                payload["port_code"],
                payload["rule_kind"],
                payload["match_text"],
                payload["is_default"],
            ]
        vals.append(c)
        replaced = 0
        with self._database.lock:
            old_name_zh = ""
            if t in ("channel_codes", "carrier_codes"):
                old = self._conn.execute(
                    f"SELECT name_zh FROM {t} WHERE code = ?",
                    (c,),
                ).fetchone()
                if old:
                    old_name_zh = (old["name_zh"] or "").strip()
            cur = self._conn.execute(
                f"UPDATE {t} SET {', '.join(sets)} WHERE code = ?",
                vals,
            )
            if cur.rowcount == 0:
                self._conn.commit()
                raise KeyError(c)
            if t == "channel_codes":
                extra = [old_name_zh] if old_name_zh and old_name_zh != payload["name_zh"] else []
                replaced = _sync_shipments_channel_code(
                    self._database,
                    c,
                    payload["name_zh"],
                    *extra,
                )
            elif t == "carrier_codes":
                extra: list[str] = []
                if old_name_zh and old_name_zh != payload["name_zh"]:
                    extra.append(old_name_zh)
                target = (payload["carrier_id"] or c).strip()
                if payload["carrier_id"] and c != target:
                    extra.append(c)
                replaced = _sync_shipments_carrier_code(
                    self._database,
                    target,
                    payload["name_zh"],
                    *extra,
                )
            self._conn.commit()
        row = self.get_row(t, c)
        if row is None:
            raise KeyError(c)
        if replaced and t == "channel_codes":
            row["shipmentsChannelCodeReplaced"] = replaced
        if replaced and t == "carrier_codes":
            row["shipmentsCarrierCodeReplaced"] = replaced
        return row

    def upsert_row(self, table: str, data: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        t = _writable_table(table)
        payload = self._normalize_payload(t, data)
        code = payload["code"]
        existing = self.get_row(t, code)
        if existing is None:
            return self.insert_row(t, payload), True
        return self.update_row(t, code, payload), False

    def delete_row(self, table: str, code: str) -> bool:
        t = _writable_table(table)
        with self._database.lock:
            cur = self._conn.execute(f"DELETE FROM {t} WHERE code = ?", (code.strip(),))
            self._conn.commit()
            return cur.rowcount > 0

    def _normalize_payload(
        self,
        table: str,
        data: dict[str, Any],
        *,
        for_update: bool = False,
    ) -> dict[str, Any]:
        code = (data.get("code") or data.get("Code") or "").strip()
        if not for_update and not code:
            raise ValueError("编码 code 不能为空")
        name_zh = (data.get("name_zh") or data.get("nameZh") or "").strip()
        name_en = (data.get("name_en") or data.get("nameEn") or "").strip()
        sort_order = data.get("sort_order", data.get("sortOrder", 0))
        try:
            sort_order = int(sort_order)
        except (TypeError, ValueError):
            sort_order = 0
        is_active = data.get("is_active", data.get("isActive", True))
        if isinstance(is_active, str):
            is_active = is_active.strip().lower() in ("1", "true", "yes", "y", "是", "启用")
        is_active = 1 if is_active else 0
        out: dict[str, Any] = {
            "code": code,
            "name_zh": name_zh,
            "name_en": name_en,
            "sort_order": sort_order,
            "is_active": is_active,
        }
        if table == "commerce_mark_codes":
            if not name_zh: raise ValueError("标识名称不能为空")
            if not for_update and (code.startswith('name:') or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',code)):
                raise ValueError("请填写有效 DPS 标识 ID")
            color=str(data.get('color') or '#7c3aed').strip()
            if not re.fullmatch(r'#[0-9A-Fa-f]{6}',color): raise ValueError("颜色需为六位十六进制色值")
            out['color']=color
        if table == "port_codes":
            port_type = (data.get("port_type") or data.get("portType") or "both").strip().lower()
            if port_type not in _PORT_TYPES:
                raise ValueError("port_type 须为 origin / destination / both")
            out["port_type"] = port_type
        if table == "channel_codes":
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
            out["country"] = country
            out["category"] = category
            out["delivery_method"] = delivery_method(data)
            out["note"] = note
            out["dps_channel_name"] = dps_channel_name
        if table == "carrier_codes":
            out["carrier_id"] = (
                data.get("carrier_id") or data.get("carrierId") or ""
            ).strip()
        if table == "shipment_route_status_codes":
            dps = (
                data.get("dps_status") or data.get("dpsStatus") or ""
            ).strip()
            if not dps:
                raise ValueError("dpsStatus（DPS status 数字）不能为空")
            out["dps_status"] = dps
        if table == "shipment_exception_codes":
            phase_raw = data.get("phase_category") or data.get("phaseCategory")
            out["phase_category"] = normalize_exception_phase(
                phase_raw if phase_raw is not None else DEFAULT_EXCEPTION_PHASE
            )
        if table == "amz_update_port_rules":
            mode = (data.get("transport_mode") or data.get("transportMode") or "").strip().upper()
            country = (data.get("country_code") or data.get("countryCode") or "").strip().upper()
            leg = (data.get("leg") or "").strip().upper()
            port_code = (data.get("port_code") or data.get("portCode") or "").strip().upper()
            kind = (data.get("rule_kind") or data.get("ruleKind") or "").strip().upper()
            match_text = (data.get("match_text") or data.get("matchText") or "").strip()
            is_default = data.get("is_default", data.get("isDefault", False))
            if isinstance(is_default, str):
                is_default = is_default.strip().lower() in ("1", "true", "yes", "y", "是")
            if mode not in TRANSPORT_MODES:
                raise ValueError("transportMode 须为 AIR 或 SEA")
            if leg not in LEGS:
                raise ValueError("leg 须为 ORIGIN 或 DESTINATION")
            if kind not in RULE_KINDS:
                raise ValueError("ruleKind 无效")
            if not port_code:
                raise ValueError("portCode 不能为空")
            out["transport_mode"] = mode
            out["country_code"] = country
            out["leg"] = leg
            out["port_code"] = port_code
            out["rule_kind"] = kind
            out["match_text"] = match_text
            out["is_default"] = 1 if is_default else 0
        return out

    def lookup_carrier_code_by_id(self, carrier_id: str) -> str | None:
        """按 DPS/运单 carrier_id 反查 carrier_codes.code（carrier_code）。"""
        cid = (carrier_id or "").strip()
        if not cid:
            return None
        with self._database.lock:
            row = self._conn.execute(
                """
                SELECT code FROM carrier_codes
                WHERE carrier_id = ? AND is_active = 1
                ORDER BY sort_order ASC, code ASC
                LIMIT 1
                """,
                (cid,),
            ).fetchone()
        return str(row["code"]) if row else None

    def lookup_channel_code_by_dps_name(self, dps_channel_name: str) -> str | None:
        """按 DPS 渠道名反查 channel_codes.code。"""
        name = (dps_channel_name or "").strip()
        if not name:
            return None
        with self._database.lock:
            row = self._conn.execute(
                """
                SELECT code FROM channel_codes
                WHERE dps_channel_name = ? AND is_active = 1
                ORDER BY sort_order ASC, code ASC
                LIMIT 1
                """,
                (name,),
            ).fetchone()
        return str(row["code"]) if row else None

    def carrier_code_vendor_id_lookup(self) -> dict[str, str]:
        """码表 code / carrier_id → carrier_id，供轨迹同步按 vendors.id 匹配。"""
        out: dict[str, str] = {}
        with self._database.lock:
            rows = self._conn.execute(
                """
                SELECT code, carrier_id FROM carrier_codes
                WHERE is_active = 1
                """
            ).fetchall()
        for row in rows:
            code = (row["code"] or "").strip()
            cid = (row["carrier_id"] or "").strip()
            if cid:
                out[cid] = cid
            if code and cid:
                out[code] = cid
        return out
