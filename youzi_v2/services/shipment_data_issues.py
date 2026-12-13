"""按当前在途运单汇总渠道码表、承运商码表和轨迹配置缺项。"""

from collections import Counter
from pathlib import Path

from ..db.code_tables_repository import CodeTablesRepository
from ..db.connection import Database
from ..db.shipment_order_status import STATUS_IN_TRANSIT, status_code_filter_sql
from ..db.shipment_sla import sql_sla_not_delivered
from ..db.tracking_freshness import carrier_no_tracking_eligible_sql
from .carrier_vendors import build_vendor_maps, load_vendors_config, resolve_vendor_for_row

_FIELDS = {"channel": ("channel_code", "channel_codes"), "carrier": ("carrier_code", "carrier_codes")}


def shipment_data_issues(
    database: Database, config_path: Path, kind: str, *,
    code: str = "", issue: str | None = None, limit: int = 30, offset: int = 0,
) -> dict:
    field, table = _FIELDS[kind]
    code_sql = f"TRIM(COALESCE(s.{field}, ''))"
    status_sql, status_params = status_code_filter_sql(STATUS_IN_TRANSIT)
    where = f"{status_sql} AND {sql_sla_not_delivered('s.route_status')}"
    eligible_sql, eligible_params = carrier_no_tracking_eligible_sql()
    if kind == "channel":
        eligible_sql, eligible_params = "0", []

    vendors = None
    if kind == "carrier":
        try:
            vendors = build_vendor_maps(load_vendors_config(config_path))
        except (OSError, ValueError, AttributeError, TypeError):
            pass

    if issue is not None:
        where += f" AND {code_sql} = ?"
        status_params = [*status_params, code]
    with database.lock:
        table_rows = database.conn.execute(f"SELECT * FROM {table} ORDER BY code").fetchall()
        by_code = {row["code"].strip(): row for row in table_rows}
        if kind == "carrier":
            for row in table_rows:
                carrier_id = (row["carrier_id"] or "").strip()
                if carrier_id:
                    by_code.setdefault(carrier_id, row)
        groups = database.conn.execute(
            f"""SELECT {code_sql} AS code, ({eligible_sql}) AS trackable, COUNT(*) AS count
                FROM shipments s WHERE {where} GROUP BY 1, 2""",
            [*eligible_params, *status_params],
        ).fetchall()
        carrier_ids = CodeTablesRepository(database).carrier_code_vendor_id_lookup() if vendors is not None else {}

        counts = Counter()
        for group in groups:
            value = group["code"]
            entry = by_code.get(value)
            if not value:
                reason = "empty"
            elif entry is None:
                reason = "missing_code"
            elif not (entry["name_zh"] or "").strip():
                reason = "missing_name"
            elif group["trackable"] and vendors is not None and not resolve_vendor_for_row(
                {"carrier_code": value}, *vendors, code_to_carrier_id=carrier_ids,
            ):
                reason = "missing_vendor"
            else:
                continue
            counts[value, reason] += group["count"]

        if issue is not None:
            total = counts[code, issue]
            if not total:
                return {"items": [], "total": 0}
            if issue == "missing_vendor":
                where += f" AND ({eligible_sql})"
                status_params = [*status_params, *eligible_params]
            shipments = database.conn.execute(
                f"""SELECT s.shipment_no AS shipmentNo, s.customer FROM shipments s
                    WHERE {where} ORDER BY s.shipment_no LIMIT ? OFFSET ?""",
                [*status_params, limit, offset],
            ).fetchall()
            return {"items": [dict(row) for row in shipments], "total": total}

    return {
        "items": [
            {"code": value, "issue": reason, "count": count,
             "name": by_code[value]["name_zh"] if value in by_code else None}
            for (value, reason), count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        ],
        "vendorConfigAvailable": kind != "carrier" or vendors is not None,
    }
