"""按运单存储值汇总引用，列表分页和筛选不影响名称消歧。"""

import sqlite3
from collections import Counter, defaultdict
from typing import Any

from .shipments_table import TABLE_NAME as SHIPMENTS


def _reference_index(conn: sqlite3.Connection, table: str) -> tuple[str, dict[str, set[str]]]:
    if table == "channel_codes":
        field, extra = "channel_code", "dps_channel_name"
    elif table == "carrier_codes":
        field, extra = "carrier_code", "carrier_id"
    else:
        raise ValueError("仅支持渠道和承运商")

    # 编码优先，承运商 ID 其次，历史名称最后。相同票不能重复计入多行。
    codes = {}
    ids = defaultdict(set)
    names = defaultdict(set)
    for row in conn.execute(f"SELECT code, name_zh, name_en, {extra} FROM {table}"):
        code = row["code"]
        codes[code.strip()] = {code}
        for key in ("name_zh", "name_en", extra):
            value = (row[key] or "").strip()
            if value:
                index = ids if key == "carrier_id" else names
                index[value].add(code)

    return field, {**names, **ids, **codes}


def add_shipment_counts(conn: sqlite3.Connection, table: str, items: list[dict[str, Any]]) -> None:
    if not items or table not in ("channel_codes", "carrier_codes"):
        return
    field, index = _reference_index(conn, table)
    counts = Counter()
    uncertain = Counter()
    for value, total in conn.execute(
        f"SELECT TRIM({field}), COUNT(*) FROM {SHIPMENTS} WHERE {field} IS NOT NULL GROUP BY 1"
    ):
        if not value:
            continue
        matches = index.get(value)
        if matches:
            target = counts if len(matches) == 1 else uncertain
            for code in matches:
                target[code] += total
    for item in items:
        item["shipmentCount"] = counts[item["code"]]
        item["ambiguousShipmentCount"] = uncertain[item["code"]]


def shipment_references(conn: sqlite3.Connection, table: str, code: str, ambiguous: bool,
                        limit: int, offset: int) -> dict[str, Any]:
    field, index = _reference_index(conn, table)
    values = [value for value, matches in index.items()
              if value and code in matches and (len(matches) > 1) == ambiguous]
    if not values:
        return {"items": [], "total": 0}
    where = f"TRIM({field}) IN ({','.join('?' for _ in values)})"
    total = conn.execute(f"SELECT COUNT(*) FROM {SHIPMENTS} WHERE {where}", values).fetchone()[0]
    rows = conn.execute(
        f"""SELECT shipment_no AS shipmentNo, customer, status_code AS statusCode,
                   {field} AS matchedValue, created_time AS createdTime
            FROM {SHIPMENTS} WHERE {where}
            ORDER BY created_time DESC, shipment_no DESC LIMIT ? OFFSET ?""",
        [*values, limit, offset],
    )
    return {"items": [dict(row) for row in rows], "total": total}
