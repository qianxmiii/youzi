"""运单 shipments 表 CRUD。"""

from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any

from .connection import Database
from .shipment_marks import load_many_locked, replace_locked, filter_sql
from ..internal_tracking import INTERNAL_WAREHOUSE_PLACEHOLDER, mask_internal_summary
from .datetime_util import now_str
from .carrier_tracking_logs_table import TABLE_NAME as CARRIER_TRACKING_TABLE
from .internal_tracking_logs_table import TABLE_NAME as INTERNAL_TRACKING_TABLE
from .shipment_tracking_time_candidates_table import PENDING_REVIEW_SQL
from .shipment_tracking_time_candidates_table import TABLE_NAME as CANDIDATES_TABLE
from .shipment_subscriptions_table import ShipmentSubscriptionsRepository
from .shipments_table import TABLE_NAME
from .shipment_list_filters import (
    append_bill_nos_exact,
    append_container_nos_exact,
    append_delivery_risk,
    append_exact_in_column,
    append_has_ata,
    EXPRESS_NUMBER_STATE_SQL,
    MISSING_EXPRESS_NUMBER_SQL,
    append_has_tracking_number,
    append_keyword_search,
    append_missing_field,
    append_missing_route_status,
    missing_amazon_refs_sql,
    append_not_delivered,
    append_time_range,
    append_unified_batch_number_search,
    tracking_search_like_pattern,
)
from .shipment_groups_table import GROUPS_TABLE, MEMBERS_TABLE, RULES_TABLE
from .channels_repository import TABLE_NAME as CHANNEL_CODES_TABLE
from .customers_table import TABLE_NAME as CUSTOMERS_TABLE
from .exception_duration import duration_seconds, format_duration
from ..last_mile_tracking import (
    is_conwest_tracking_number,
    normalize_express_code,
    normalize_tracking_field_value,
    resolve_conwest_writeback,
)
from ..services.vessel_voyage_fields import shipment_voyage_match_sql
from ..tracking_sync_eligibility import (
    carrier_tracking_sync_eligible_sql,
    internal_tracking_sync_eligible_sql,
)
from .tracking_freshness import (
    carrier_ahead_of_internal_sql,
    carrier_freshness_sql,
    carrier_no_tracking_eligible_sql,
    fcl_only_filter_sql,
    freshness_stats_sql,
    internal_freshness_sql,
    internal_stale_days_sql,
    validate_freshness,
)

# 与前端承运商筛选「（未填写）」选项值一致
CARRIER_CODE_FILTER_EMPTY = "__EMPTY__"
PAYMENT_STATUS_FILTER_EMPTY = "__EMPTY__"
CARRIER_CODES_TABLE = "carrier_codes"

_LIST_SORT_COLUMNS = {
    "shipmentNo": "s.shipment_no",
    "shipment_no": "s.shipment_no",
}


def _list_order_sql(sort_by: str | None, sort_order: str | None) -> str:
    key = (sort_by or "").strip()
    if not key:
        return (
            "ORDER BY datetime(s.latest_tracking_time) DESC, "
            "datetime(s.updated_time) DESC"
        )
    col = _LIST_SORT_COLUMNS.get(key)
    if not col:
        raise ValueError("sortBy 仅支持 shipmentNo")
    direction = (sort_order or "asc").strip().lower()
    if direction not in ("asc", "desc"):
        raise ValueError("sortOrder 须为 asc 或 desc")
    sql_dir = "ASC" if direction == "asc" else "DESC"
    return f"ORDER BY {col} {sql_dir}, datetime(s.updated_time) DESC"

_LIST_FROM = (
    f"{TABLE_NAME} s "
    f"LEFT JOIN {CHANNEL_CODES_TABLE} cc ON s.channel_code = cc.code "
    f"LEFT JOIN {CARRIER_CODES_TABLE} crc ON s.carrier_code = crc.code "
    f"LEFT JOIN {CARRIER_CODES_TABLE} crc_by_id ON crc.code IS NULL "
    f"AND TRIM(COALESCE(s.carrier_code, '')) != '' "
    f"AND s.carrier_code = crc_by_id.carrier_id "
    f"LEFT JOIN {CUSTOMERS_TABLE} cu ON TRIM(s.customer) = cu.customer_name"
)
_POD_STATUS_SQL = (
    "CASE WHEN s.pod_carrier_code = TRIM(COALESCE(s.carrier_code, '')) "
    "THEN COALESCE(s.pod_status, 'unknown') ELSE 'unknown' END"
)
_LIST_SELECT = (
    f"{_POD_STATUS_SQL} AS _pod_status, "
    f"{EXPRESS_NUMBER_STATE_SQL} AS _missing_express_number, "
    "s.*, cc.name_zh AS _channel_name_zh, cc.category AS _channel_category, "
    "COALESCE(NULLIF(TRIM(crc.name_zh), ''), NULLIF(TRIM(crc_by_id.name_zh), '')) "
    "AS _carrier_name_zh, "
    "cu.track_query_lang AS _customer_track_query_lang, "
    "cu.copy_ref_shipment_no AS _copy_ref_shipment_no, "
    f"EXISTS(SELECT 1 FROM {CANDIDATES_TABLE} c "
    f"WHERE c.shipment_id = s.id AND {PENDING_REVIEW_SQL}) "
    f"AS _has_pending_tracking_time_review"
)


# 可写字段（不含 id / shipment_no / created_time）
_UPDATABLE = (
    "commerce_mark_ids",
    "commerce_marks",
    "customer",
    "customer_no",
    "ref_shipment_no",
    "channel_code",
    "country_code",
    "address_type",
    "address_code",
    "delivery_address",
    "ctns",
    "charged_weight",
    "actual_weight",
    "volume_cbm",
    "dps_lnoff",
    "zipcode",
    "product_name",
    "origin_warehouse_code",
    "supplier_name",
    "carrier_code",
    "carrier_id",
    "waybill_id",
    "remark",
    "tracking_number",
    "express_code",
    "customer_shipment_id",
    "amazon_ref_id",
    "amz_push_dest_port",
    "amz_push_origin_port",
    "bill_of_lading_no",
    "container_no",
    "vessel_name",
    "voyage_no",
    "vessel_voyage",
    "etd",
    "eta",
    "atd",
    "ata",
    "origin_port_code",
    "destination_port_code",
    "expected_delivery_time",
    "warehouse_entry_time",
    "transit_time",
    "delivered_time",
    "status_code",
    "route_status",
    "route_warehouse_in_time",
    "route_arrived_pod_time",
    "route_dest_transit_warehouse_time",
    "route_last_mile_handover_time",
    "route_track_signed_time",
    "payment_status",
    "receivable_cny",
    "payable_cny",
    "profit_cny",
    "profit_rate",
    "latest_tracking_time",
    "latest_tracking_desc",
)


def _exception_duration_seconds(row: sqlite3.Row) -> int | None:
    code = (row["exception_code"] or "").strip()
    opened = (row["exception_opened_time"] or "").strip()
    if not code or not opened:
        return None
    return duration_seconds(opened, None)


def _exception_duration_label(row: sqlite3.Row) -> str | None:
    secs = _exception_duration_seconds(row)
    opened = (row["exception_opened_time"] or "").strip()
    if secs is None:
        return None
    return format_duration(secs, opened_time=opened or None)


def _opt_row_float(row: sqlite3.Row, column: str) -> float | None:
    if column not in row.keys() or row[column] is None:
        return None
    return float(row[column])


def _row_to_api(row: sqlite3.Row) -> dict[str, Any]:
    latest_time, latest_desc = mask_internal_summary(
        row["latest_tracking_time"], row["latest_tracking_desc"]
    )
    return {
        "id": row["id"],
        "shipmentNo": row["shipment_no"],
        "podStatus": row["_pod_status"] if "_pod_status" in row.keys() else "unknown",
        "commerceMarks": [],
        "commerceMarkIds": [],
        "customer": row["customer"],
        "customerNo": row["customer_no"],
        "refShipmentNo": (
            row["ref_shipment_no"] if "ref_shipment_no" in row.keys() else None
        ),
        "channelCode": row["channel_code"],
        "channelNameZh": (
            (row["_channel_name_zh"] or "").strip()
            if "_channel_name_zh" in row.keys()
            else ""
        )
        or None,
        "channelCategory": (
            (row["_channel_category"] or "").strip()
            if "_channel_category" in row.keys()
            else ""
        )
        or None,
        "countryCode": row["country_code"],
        "addressType": row["address_type"],
        "addressCode": row["address_code"],
        "deliveryAddress": row["delivery_address"],
        "ctns": row["ctns"],
        "chargedWeight": (
            float(row["charged_weight"])
            if "charged_weight" in row.keys() and row["charged_weight"] is not None
            else None
        ),
        "actualWeight": _opt_row_float(row, "actual_weight"),
        "dpsLnoff": _opt_row_float(row, "dps_lnoff"),
        "volumeCbm": _opt_row_float(row, "volume_cbm"),
        "receivableCny": _opt_row_float(row, "receivable_cny"),
        "payableCny": _opt_row_float(row, "payable_cny"),
        "profitCny": _opt_row_float(row, "profit_cny"),
        "profitRate": _opt_row_float(row, "profit_rate"),
        "zipcode": row["zipcode"],
        "productName": row["product_name"],
        "originWarehouseCode": row["origin_warehouse_code"],
        "supplierName": row["supplier_name"],
        "carrierCode": row["carrier_code"],
        "carrierNameZh": (
            (row["_carrier_name_zh"] or "").strip()
            if "_carrier_name_zh" in row.keys()
            else ""
        )
        or None,
        "carrierId": row["carrier_id"],
        "waybillId": row["waybill_id"] if "waybill_id" in row.keys() else None,
        "remark": row["remark"] if "remark" in row.keys() else None,
        "missingExpressNumber": row["_missing_express_number"] if "_missing_express_number" in row.keys() else None,
        "trackingNumber": row["tracking_number"],
        "expressCode": row["express_code"] if "express_code" in row.keys() else None,
        "copyRefShipmentNo": "_copy_ref_shipment_no" in row.keys() and bool(row["_copy_ref_shipment_no"]),
        "customerLang": (
            "en"
            if (
                "_customer_track_query_lang" in row.keys()
                and (row["_customer_track_query_lang"] or "").strip().lower() == "en"
            )
            else "zh"
        ),
        "customerShipmentId": row["customer_shipment_id"],
        "amazonRefId": row["amazon_ref_id"],
        "amzPushDestPort": (
            (row["amz_push_dest_port"] or "").strip()
            if "amz_push_dest_port" in row.keys()
            else ""
        )
        or None,
        "amzPushOriginPort": (
            (row["amz_push_origin_port"] or "").strip()
            if "amz_push_origin_port" in row.keys()
            else ""
        )
        or None,
        "amzPushResult": row["amz_push_result"] if "amz_push_result" in row.keys() else None,
        "amzPushSuccessPayload": row["amz_push_success_payload"] if "amz_push_success_payload" in row.keys() else None,
        "amzPushAt": (
            row["amz_push_at"] if "amz_push_at" in row.keys() else None
        ),
        "billOfLadingNo": (
            row["bill_of_lading_no"] if "bill_of_lading_no" in row.keys() else None
        ),
        "containerNo": (
            row["container_no"] if "container_no" in row.keys() else None
        ),
        "vesselName": row["vessel_name"],
        "voyageNo": row["voyage_no"],
        "vesselVoyage": row["vessel_voyage"],
        "etd": row["etd"],
        "eta": row["eta"],
        "atd": row["atd"],
        "ata": row["ata"],
        "originPortCode": row["origin_port_code"],
        "destinationPortCode": row["destination_port_code"],
        "expectedDeliveryTime": (
            row["expected_delivery_time"]
            if "expected_delivery_time" in row.keys()
            else None
        ),
        "warehouseEntryTime": (
            row["warehouse_entry_time"]
            if "warehouse_entry_time" in row.keys()
            else None
        ),
        "deliveredTime": row["delivered_time"],
        "statusCode": row["status_code"],
        "routeStatus": (
            row["route_status"] if "route_status" in row.keys() else None
        ),
        "routeWarehouseInTime": (
            row["route_warehouse_in_time"]
            if "route_warehouse_in_time" in row.keys()
            else None
        ),
        "routeArrivedPodTime": (
            row["route_arrived_pod_time"]
            if "route_arrived_pod_time" in row.keys()
            else None
        ),
        "routeDestTransitWarehouseTime": (
            row["route_dest_transit_warehouse_time"]
            if "route_dest_transit_warehouse_time" in row.keys()
            else None
        ),
        "routeLastMileHandoverTime": (
            row["route_last_mile_handover_time"]
            if "route_last_mile_handover_time" in row.keys()
            else None
        ),
        "routeTrackSignedTime": (
            row["route_track_signed_time"]
            if "route_track_signed_time" in row.keys()
            else None
        ),
        "paymentStatus": (
            row["payment_status"] if "payment_status" in row.keys() else None
        ),
        "exceptionCode": row["exception_code"],
        "exceptionOpenedTime": row["exception_opened_time"],
        "exceptionDurationSeconds": _exception_duration_seconds(row),
        "exceptionDurationLabel": _exception_duration_label(row),
        "latestTrackingTime": latest_time,
        "latestTrackingDesc": latest_desc,
        "trackingLogCount": row["tracking_log_count"],
        "latestCarrierTime": row["latest_carrier_time"],
        "latestCarrierDesc": row["latest_carrier_desc"],
        "carrierLogCount": row["carrier_log_count"],
        "createdTime": row["created_time"],
        "updatedTime": row["updated_time"],
        "hasPendingSignedTimeReview": bool(
            row["_has_pending_tracking_time_review"]
            if "_has_pending_tracking_time_review" in row.keys()
            else False
        ),
    }


def _normalize_payload(data: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    snake_map = {
        "shipmentNo": "shipment_no",
        "customerNo": "customer_no",
        "refShipmentNo": "ref_shipment_no",
        "channelCode": "channel_code",
        "countryCode": "country_code",
        "addressType": "address_type",
        "addressCode": "address_code",
        "deliveryAddress": "delivery_address",
        "ctns": "ctns",
        "chargedWeight": "charged_weight",
        "actualWeight": "actual_weight",
        "volumeCbm": "volume_cbm",
        "dpsLnoff": "dps_lnoff",
        "receivableCny": "receivable_cny",
        "payableCny": "payable_cny",
        "profitCny": "profit_cny",
        "profitRate": "profit_rate",
        "productName": "product_name",
        "originWarehouseCode": "origin_warehouse_code",
        "supplierName": "supplier_name",
        "carrierCode": "carrier_code",
        "carrierId": "carrier_id",
        "waybillId": "waybill_id",
        "remark": "remark",
        "trackingNumber": "tracking_number",
        "expressCode": "express_code",
        "customerShipmentId": "customer_shipment_id",
        "amazonRefId": "amazon_ref_id",
        "amzPushDestPort": "amz_push_dest_port",
        "amzPushOriginPort": "amz_push_origin_port",
        "billOfLadingNo": "bill_of_lading_no",
        "containerNo": "container_no",
        "vesselName": "vessel_name",
        "voyageNo": "voyage_no",
        "vesselVoyage": "vessel_voyage",
        "originPortCode": "origin_port_code",
        "destinationPortCode": "destination_port_code",
        "expectedDeliveryTime": "expected_delivery_time",
        "warehouseEntryTime": "warehouse_entry_time",
        "deliveredTime": "delivered_time",
        "statusCode": "status_code",
        "routeStatus": "route_status",
        "routeWarehouseInTime": "route_warehouse_in_time",
        "routeArrivedPodTime": "route_arrived_pod_time",
        "routeDestTransitWarehouseTime": "route_dest_transit_warehouse_time",
        "routeLastMileHandoverTime": "route_last_mile_handover_time",
        "routeTrackSignedTime": "route_track_signed_time",
        "paymentStatus": "payment_status",
        "latestTrackingTime": "latest_tracking_time",
        "latestTrackingDesc": "latest_tracking_desc",
        "createdTime": "created_time",
        "updatedTime": "updated_time",
    }
    for key, value in data.items():
        col = snake_map.get(key, key)
        if col in _UPDATABLE or col == "shipment_no":
            if col in ("carrier_id", "tracking_number") and value == "":
                out[col] = None
            elif col in ("carrier_id", "tracking_number") and isinstance(value, str):
                out[col] = normalize_tracking_field_value(value)
            elif col == "express_code":
                out[col] = normalize_express_code(value) if value is not None else None
            else:
                out[col] = value
    return out


class ShipmentsRepository:
    def __init__(self, database: Database) -> None:
        self._database = database

    @property
    def _conn(self) -> sqlite3.Connection:
        return self._database.conn

    def _subscribed_shipment_ids(self) -> set[str]:
        return ShipmentSubscriptionsRepository(self._database).subscribed_shipment_ids()

    def _enrich_marks(self,items):
        with self._database.lock:
            marks=load_many_locked(self._conn,[item['id'] for item in items])
        for item in items:
            item['commerceMarks']=marks.get(item['id'],[])
            item['commerceMarkIds']=[mark['id'] for mark in item['commerceMarks']]

    def _pop_marks_payload(self,payload):
        raw=payload.pop('commerce_marks',None)
        ids=payload.pop('commerce_mark_ids',None)
        if raw is not None:return json.loads(raw) if isinstance(raw,str) else raw
        if ids is not None:
            ids=json.loads(ids) if isinstance(ids,str) else ids
            with self._database.lock:
                catalog={r[0]:{'name':r[1],'color':r[2]} for r in self._conn.execute('SELECT code,name_zh,color FROM commerce_mark_codes')}
            return [{'id':key,'name':catalog.get(key,{}).get('name') or key.removeprefix('name:'),'color':catalog.get(key,{}).get('color') or '#7c3aed'} for key in ids]
        return None

    def _enrich_subscribed(self, item: dict[str, Any]) -> dict[str, Any]:
        self._enrich_marks([item])
        item["subscribed"] = item["id"] in self._subscribed_shipment_ids()
        return item

    def _enrich_subscribed_list(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        self._enrich_marks(items)
        sub_ids = self._subscribed_shipment_ids()
        for item in items:
            item["subscribed"] = item["id"] in sub_ids
        return items

    def _persist_conwest_tracking_numbers(
        self,
        shipment_no: str,
        tracking_number: str | None,
        ctns: int | None,
    ) -> int:
        """Conwest：按件数展开子单号写入 shipment_tracking_numbers。"""
        if not is_conwest_tracking_number(tracking_number):
            return 0
        main, nums = resolve_conwest_writeback(tracking_number, ctns)
        if not main or len(nums) <= 1:
            return 0
        from .shipment_tracking_numbers_repository import ShipmentTrackingNumbersRepository

        return ShipmentTrackingNumbersRepository(self._database).replace_for_shipment(
            shipment_no, main, nums
        )

    def _shipment_ctns(self, shipment_no: str) -> int | None:
        with self._database.lock:
            row = self._conn.execute(
                f"SELECT ctns FROM {TABLE_NAME} WHERE shipment_no = ?",
                (shipment_no.strip(),),
            ).fetchone()
        if not row or row["ctns"] is None:
            return None
        try:
            return int(row["ctns"])
        except (TypeError, ValueError):
            return None

    def list_rows(
        self,
        *,
        search: str | None = None,
        tracking_search: str | None = None,
        shipment_nos: list[str] | None = None,
        exact_shipment_nos: list[str] | None = None,
        container_nos: list[str] | None = None,
        bill_nos: list[str] | None = None,
        customer_shipment_ids: list[str] | None = None,
        customer_nos: list[str] | None = None,
        commerce_mark_ids: list[str] | None = None,
        status_code: str | None = None,
        route_status: str | None = None,
        payment_status: str | None = None,
        exception_code: str | None = None,
        has_exception: bool | None = None,
        customer: str | None = None,
        vip_only: bool | None = None,
        fcl_only: bool | None = None,
        carrier_code: str | None = None,
        supplier_name: str | None = None,
        country_code: str | None = None,
        channel_code: str | None = None,
        channel_name_zh: str | None = None,
        channel_category: str | None = None,
        vessel_voyage: str | None = None,
        vessel_name: str | None = None,
        voyage_no: str | None = None,
        vessel_voyage_flexible: bool = False,
        internal_freshness: str | None = None,
        carrier_freshness: str | None = None,
        carrier_ahead_of_internal: bool | None = None,
        pending_tracking_time_review: bool | None = None,
        min_stale_days: int | None = None,
        no_tracking: bool | None = None,
        pod_status: str | None = None,
        no_zipcode: bool | None = None,
        missing_amazon_refs: bool | None = None,
        missing_express_number: bool | None = None,
        pending_tracking_route: bool | None = None,
        has_tracking_number: bool | None = None,
        group_id: str | None = None,
        group_no: str | None = None,
        rule_type: str | None = None,
        has_rule: bool | None = None,
        has_group: bool | None = None,
        time_field: str | None = None,
        time_from: str | None = None,
        time_to: str | None = None,
        etd_from: str | None = None,
        etd_to: str | None = None,
        atd_from: str | None = None,
        atd_to: str | None = None,
        eta_from: str | None = None,
        eta_to: str | None = None,
        ata_from: str | None = None,
        ata_to: str | None = None,
        expected_delivery_from: str | None = None,
        expected_delivery_to: str | None = None,
        delivered_from: str | None = None,
        delivered_to: str | None = None,
        created_from: str | None = None,
        created_to: str | None = None,
        updated_from: str | None = None,
        updated_to: str | None = None,
        customer_no: str | None = None,
        destination_port_code: str | None = None,
        origin_warehouse_code: str | None = None,
        address_keyword: str | None = None,
        missing_etd: bool | None = None,
        missing_atd: bool | None = None,
        missing_eta: bool | None = None,
        missing_ata: bool | None = None,
        missing_expected_delivery: bool | None = None,
        missing_delivered: bool | None = None,
        missing_route_status: bool | None = None,
        not_delivered: bool | None = None,
        has_ata: bool | None = None,
        delivery_risk: str | None = None,
        sort_by: str | None = None,
        sort_order: str | None = None,
        workspace: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        limit = max(1, min(limit, 500))
        offset = max(0, offset)
        if workspace:
            from .shipment_order_status import validate_workspace

            workspace = validate_workspace(workspace)
        conditions: list[str] = []
        params: list[Any] = []
        if commerce_mark_ids:
            mark_sql,mark_params=filter_sql(commerce_mark_ids)
            conditions.append(mark_sql);params.extend(mark_params)
        cleaned_nos = list(
            dict.fromkeys(s.strip() for s in (shipment_nos or []) if s and s.strip())
        )
        append_unified_batch_number_search(conditions, params, cleaned_nos)
        append_exact_in_column(
            conditions, params, column="shipment_no", values=exact_shipment_nos
        )
        append_container_nos_exact(conditions, params, container_nos)
        append_bill_nos_exact(conditions, params, bill_nos)
        append_exact_in_column(
            conditions,
            params,
            column="customer_shipment_id",
            values=customer_shipment_ids,
        )
        cleaned_customer_nos = [
            s.strip() for s in (customer_nos or []) if s and str(s).strip()
        ]
        cleaned_customer_nos = list(dict.fromkeys(cleaned_customer_nos))
        if cleaned_customer_nos:
            placeholders = ", ".join("?" * len(cleaned_customer_nos))
            conditions.append(
                f"(s.customer_no IN ({placeholders}) OR s.ref_shipment_no IN ({placeholders}))"
            )
            params.extend(cleaned_customer_nos)
            params.extend(cleaned_customer_nos)
        if search and search.strip():
            append_keyword_search(conditions, params, search.strip())
        if tracking_search and tracking_search.strip():
            tq = tracking_search_like_pattern(tracking_search)
            if not tq:
                pass
            else:
                conditions.append(
                    f"""
                (
                  s.shipment_no IN (
                    SELECT shipment_no FROM {INTERNAL_TRACKING_TABLE}
                    WHERE tracking_desc LIKE ?
                    UNION
                    SELECT shipment_no FROM {CARRIER_TRACKING_TABLE}
                    WHERE tracking_desc LIKE ?
                  )
                  OR s.latest_tracking_desc LIKE ?
                  OR s.latest_carrier_desc LIKE ?
                )
                """
                )
                params.extend([tq, tq, tq, tq])
        if workspace:
            from .shipment_order_status import STATUS_CANCELLED, normalize_dps_order_status, workspace_status_filter_sql

            ws_frag, ws_params = workspace_status_filter_sql(
                workspace, alias="s",
                include_cancelled=normalize_dps_order_status(status_code) == STATUS_CANCELLED,
            )
            if ws_frag:
                conditions.append(ws_frag)
                params.extend(ws_params)
        if status_code and status_code.strip():
            from .shipment_order_status import status_code_filter_sql

            sc_frag, sc_params = status_code_filter_sql(status_code.strip(), alias="s")
            if sc_frag:
                conditions.append(sc_frag)
                params.extend(sc_params)
        if route_status and route_status.strip():
            conditions.append("s.route_status = ?")
            params.append(route_status.strip().upper())
        if payment_status and payment_status.strip():
            ps = payment_status.strip().upper()
            if ps == PAYMENT_STATUS_FILTER_EMPTY:
                conditions.append(
                    "(s.payment_status IS NULL OR TRIM(COALESCE(s.payment_status, '')) = '')"
                )
            elif ps in ("PAID", "UNPAID"):
                conditions.append("s.payment_status = ?")
                params.append(ps)
        if exception_code and exception_code.strip():
            conditions.append("s.exception_code = ?")
            params.append(exception_code.strip())
        if has_exception is True:
            conditions.append(
                "s.exception_code IS NOT NULL AND TRIM(s.exception_code) != ''"
            )
        elif has_exception is False:
            conditions.append(
                "(s.exception_code IS NULL OR TRIM(s.exception_code) = '')"
            )
        if customer and customer.strip():
            conditions.append("s.customer = ?")
            params.append(customer.strip())
        if customer_no and customer_no.strip() and not customer_nos:
            conditions.append("s.customer_no = ?")
            params.append(customer_no.strip())
        if destination_port_code and destination_port_code.strip():
            conditions.append("s.destination_port_code = ?")
            params.append(destination_port_code.strip())
        if origin_warehouse_code and origin_warehouse_code.strip():
            conditions.append("s.origin_warehouse_code = ?")
            params.append(origin_warehouse_code.strip())
        if address_keyword and address_keyword.strip():
            q = f"%{address_keyword.strip()}%"
            conditions.append(
                "(s.address_code LIKE ? OR s.delivery_address LIKE ?)"
            )
            params.extend([q, q])
        if vip_only is True:
            conditions.append("cu.is_vip = 1")
        elif vip_only is False:
            conditions.append("(cu.id IS NULL OR cu.is_vip = 0)")
        if fcl_only is True:
            frag, frag_params = fcl_only_filter_sql(include_fcl=True)
            conditions.append(frag)
            params.extend(frag_params)
        elif fcl_only is False:
            frag, frag_params = fcl_only_filter_sql(include_fcl=False)
            conditions.append(frag)
            params.extend(frag_params)
        if carrier_code and carrier_code.strip():
            cc = carrier_code.strip()
            if cc == CARRIER_CODE_FILTER_EMPTY:
                conditions.append(
                    "(s.carrier_code IS NULL OR TRIM(s.carrier_code) = '')"
                )
            else:
                conditions.append("s.carrier_code = ?")
                params.append(cc)
        if supplier_name and supplier_name.strip():
            conditions.append("s.supplier_name = ?")
            params.append(supplier_name.strip())
        if country_code and country_code.strip():
            conditions.append("s.country_code = ?")
            params.append(country_code.strip())
        if channel_code and channel_code.strip():
            conditions.append("s.channel_code = ?")
            params.append(channel_code.strip())
        if channel_name_zh and channel_name_zh.strip():
            conditions.append("cc.name_zh = ?")
            params.append(channel_name_zh.strip())
        if channel_category and channel_category.strip():
            conditions.append("cc.category = ?")
            params.append(channel_category.strip())
        if vessel_voyage_flexible and vessel_voyage and vessel_voyage.strip():
            match_sql, match_params = shipment_voyage_match_sql(
                vessel_voyage,
                vessel_name,
                voyage_no,
                table_alias="s",
            )
            conditions.append(match_sql)
            params.extend(match_params)
        elif vessel_voyage and vessel_voyage.strip():
            conditions.append("s.vessel_voyage = ? COLLATE NOCASE")
            params.append(vessel_voyage.strip())
        if internal_freshness:
            frag, frag_params = internal_freshness_sql(
                validate_freshness(internal_freshness) or ""
            )
            conditions.append(frag)
            params.extend(frag_params)
        if carrier_freshness:
            frag, frag_params = carrier_freshness_sql(
                validate_freshness(carrier_freshness) or ""
            )
            conditions.append(frag)
            params.extend(frag_params)
        if carrier_ahead_of_internal is True:
            frag, frag_params = carrier_ahead_of_internal_sql("s")
            conditions.append(frag)
            params.extend(frag_params)
        if pending_tracking_time_review is True:
            conditions.append(
                f"EXISTS (SELECT 1 FROM {CANDIDATES_TABLE} c "
                f"WHERE c.shipment_id = s.id AND {PENDING_REVIEW_SQL})"
            )
        if no_tracking:
            conditions.append(
                f"(s.latest_tracking_time IS NULL OR TRIM(s.latest_tracking_time) = '' "
                f"OR TRIM(s.latest_tracking_desc) = ?)"
            )
            params.append(INTERNAL_WAREHOUSE_PLACEHOLDER)
        elif min_stale_days is not None and min_stale_days > 0:
            frag, frag_params = internal_stale_days_sql(int(min_stale_days))
            conditions.append(frag)
            params.extend(frag_params)
        if pod_status:
            if pod_status not in {"unknown", "missing", "available", "failed", "unsupported"}:
                raise ValueError("无效的 POD 状态")
            conditions.append(
                "(s.status_code IN ('3', 'DELIVERED') OR (s.status_code IN ('2', 'IN_TRANSIT') "
                "AND s.route_status IN ('TRUCK_DISPATCH_APPOINTED', '509', '509.0', 'TRACK_SIGNED', '601', '601.0'))) "
                f"AND ({_POD_STATUS_SQL}) = ?"
            )
            params.append(pod_status)
        if no_zipcode:
            conditions.append("(s.zipcode IS NULL OR TRIM(s.zipcode) = '')")
        if missing_amazon_refs:
            conditions.append(missing_amazon_refs_sql(alias="s"))
        if missing_express_number:
            conditions.append(MISSING_EXPRESS_NUMBER_SQL)
        if pending_tracking_route:
            from ..services.tracking_number_route import pending_ids
            ids = pending_ids(self._database)
            conditions.append("s.id IN (" + ",".join("?" for _ in ids) + ")" if ids else "0")
            params.extend(ids)
        if has_tracking_number is True:
            append_has_tracking_number(conditions)
        if group_id and group_id.strip():
            conditions.append(
                f"""
                s.id IN (
                  SELECT shipment_id FROM {MEMBERS_TABLE}
                  WHERE group_id = ?
                )
                """
            )
            params.append(group_id.strip())
        elif group_no and group_no.strip():
            gn = group_no.strip()
            conditions.append(
                f"""
                s.id IN (
                  SELECT m.shipment_id FROM {MEMBERS_TABLE} m
                  INNER JOIN {GROUPS_TABLE} g ON g.id = m.group_id
                  WHERE g.group_no = ? COLLATE NOCASE
                )
                """
            )
            params.append(gn)
        if rule_type and rule_type.strip():
            from ..shipment_group_rules import normalize_rule_type

            rt = normalize_rule_type(rule_type)
            conditions.append(
                f"""
                s.id IN (
                  SELECT m.shipment_id FROM {MEMBERS_TABLE} m
                  INNER JOIN {RULES_TABLE} r ON r.group_id = m.group_id
                  WHERE r.rule_type = ? AND r.enabled = 1
                )
                """
            )
            params.append(rt)
        elif has_rule is True:
            conditions.append(
                f"""
                s.id IN (
                  SELECT m.shipment_id FROM {MEMBERS_TABLE} m
                  INNER JOIN {RULES_TABLE} r ON r.group_id = m.group_id
                  WHERE r.enabled = 1
                )
                """
            )
        elif has_rule is False:
            conditions.append(
                f"""
                s.id IN (
                  SELECT m.shipment_id FROM {MEMBERS_TABLE} m
                  WHERE m.group_id NOT IN (
                    SELECT DISTINCT group_id FROM {RULES_TABLE} WHERE enabled = 1
                  )
                )
                """
            )
        if has_group is True:
            conditions.append(
                f"""
                EXISTS (
                  SELECT 1 FROM {MEMBERS_TABLE} m
                  WHERE m.shipment_id = s.id
                )
                """
            )
        elif has_group is False:
            conditions.append(
                f"""
                NOT EXISTS (
                  SELECT 1 FROM {MEMBERS_TABLE} m
                  WHERE m.shipment_id = s.id
                )
                """
            )
        append_time_range(
            conditions,
            params,
            column=time_field or "",
            time_from=time_from,
            time_to=time_to,
        )
        for field_key, start, end in (
            ("etd", etd_from, etd_to),
            ("atd", atd_from, atd_to),
            ("eta", eta_from, eta_to),
            ("ata", ata_from, ata_to),
            ("expectedDeliveryTime", expected_delivery_from, expected_delivery_to),
            ("deliveredTime", delivered_from, delivered_to),
            ("createdTime", created_from, created_to),
            ("updatedTime", updated_from, updated_to),
        ):
            append_time_range(
                conditions,
                params,
                column=field_key,
                time_from=start,
                time_to=end,
            )
        for field_key, flag in (
            ("etd", missing_etd),
            ("atd", missing_atd),
            ("eta", missing_eta),
            ("ata", missing_ata),
            ("expectedDeliveryTime", missing_expected_delivery),
            ("deliveredTime", missing_delivered),
        ):
            if flag is True:
                append_missing_field(conditions, field=field_key, missing=True)
        if missing_route_status is True:
            append_missing_route_status(conditions)
        if not_delivered is True:
            append_not_delivered(conditions)
        if has_ata is True:
            append_has_ata(conditions)
        append_delivery_risk(conditions, params, delivery_risk)
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        order_sql = _list_order_sql(sort_by, sort_order)
        with self._database.lock:
            total = self._conn.execute(
                f"SELECT COUNT(*) AS c FROM {_LIST_FROM} {where}",
                params,
            ).fetchone()["c"]
            rows = self._conn.execute(
                f"""
                SELECT {_LIST_SELECT} FROM {_LIST_FROM} {where}
                {order_sql}
                LIMIT ? OFFSET ?
                """,
                [*params, limit, offset],
            ).fetchall()
        items = [_row_to_api(r) for r in rows]
        return {
            "items": self._enrich_groups_list(self._enrich_subscribed_list(items)),
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    def _enrich_groups_list(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not items:
            return items
        ids = [it["id"] for it in items]
        placeholders = ", ".join("?" * len(ids))
        with self._database.lock:
            rows = self._conn.execute(
                f"""
                SELECT m.shipment_id,
                       g.id AS group_id, g.group_no, g.group_name
                FROM {MEMBERS_TABLE} m
                INNER JOIN {GROUPS_TABLE} g ON g.id = m.group_id
                WHERE m.shipment_id IN ({placeholders})
                ORDER BY g.group_no
                """,
                ids,
            ).fetchall()
        by_shipment: dict[str, list[dict[str, Any]]] = {}
        group_ids: list[str] = []
        for row in rows:
            gid = str(row["group_id"])
            if gid not in group_ids:
                group_ids.append(gid)
        rules_map: dict[str, list[str]] = {gid: [] for gid in group_ids}
        if group_ids:
            g_placeholders = ", ".join("?" * len(group_ids))
            rule_rows = self._conn.execute(
                f"""
                SELECT group_id, rule_type FROM {RULES_TABLE}
                WHERE group_id IN ({g_placeholders}) AND enabled = 1
                ORDER BY rule_type
                """,
                group_ids,
            ).fetchall()
            for rrow in rule_rows:
                rules_map.setdefault(str(rrow["group_id"]), []).append(str(rrow["rule_type"]))
        for row in rows:
            sid = row["shipment_id"]
            gid = str(row["group_id"])
            by_shipment.setdefault(sid, []).append(
                {
                    "groupId": gid,
                    "groupNo": row["group_no"],
                    "groupName": row["group_name"] or "",
                    "enabledRules": rules_map.get(gid, []),
                }
            )
        for item in items:
            item["groups"] = by_shipment.get(item["id"], [])
        return items

    def tracking_freshness_stats(self) -> dict[str, Any]:
        sql, params = freshness_stats_sql()
        with self._database.lock:
            row = self._conn.execute(sql, params).fetchone()
            pending = self._conn.execute(
                f"""
                SELECT COUNT(*) AS c FROM {CANDIDATES_TABLE} c
                INNER JOIN {TABLE_NAME} s ON s.id = c.shipment_id
                WHERE {PENDING_REVIEW_SQL}
                """
            ).fetchone()["c"]
            missing_express = self._conn.execute(
                f"""SELECT COUNT(*) FROM {TABLE_NAME} s JOIN {CHANNEL_CODES_TABLE} cc
                    ON s.channel_code = cc.code WHERE {MISSING_EXPRESS_NUMBER_SQL}"""
            ).fetchone()[0]
            missing_amazon = self._conn.execute(
                f"""
                SELECT COUNT(*) AS c FROM {TABLE_NAME} s
                WHERE TRIM(COALESCE(s.status_code, '')) IN ('2', 'IN_TRANSIT')
                  AND {missing_amazon_refs_sql(alias="s")}
                """
            ).fetchone()["c"]
        return {
            "internal": {
                "today": int(row["internal_today"] or 0),
                "within3d": int(row["internal_within3d"] or 0),
                "older": int(row["internal_older"] or 0),
                "none": int(row["internal_none"] or 0),
            },
            "carrier": {
                "today": int(row["carrier_today"] or 0),
                "within3d": int(row["carrier_within3d"] or 0),
                "older": int(row["carrier_older"] or 0),
                "none": int(row["carrier_none"] or 0),
            },
            "carrierAheadOfInternal": int(row["carrier_ahead_of_internal"] or 0),
            "missingExpressNumber": missing_express,
            "pendingTrackingTimeReview": int(pending or 0),
            "internalStale7d": int(row["internal_stale_7d"] or 0),
            "internalStale14d": int(row["internal_stale_14d"] or 0),
            "missingAmazonRefs": int(missing_amazon or 0),
        }

    def list_filter_options(self) -> dict[str, Any]:
        """运单表中去重后的筛选选项。"""
        cols = (
            "customer",
            "carrier_code",
            "country_code",
            "channel_code",
            "status_code",
            "supplier_name",
        )
        out: dict[str, list[str]] = {}
        with self._database.lock:
            for col in cols:
                rows = self._conn.execute(
                    f"""
                    SELECT DISTINCT {col} AS v FROM {TABLE_NAME}
                    WHERE {col} IS NOT NULL AND TRIM({col}) != ''
                    ORDER BY {col}
                    """
                ).fetchall()
                out[col] = [str(r["v"]) for r in rows]
            exc_in_use = self._conn.execute(
                f"""
                SELECT DISTINCT exception_code AS v FROM {TABLE_NAME}
                WHERE exception_code IS NOT NULL AND TRIM(exception_code) != ''
                ORDER BY exception_code
                """
            ).fetchall()
            exception_defs = self._conn.execute(
                """
                SELECT code, name_zh, phase_category FROM shipment_exception_codes
                WHERE is_active = 1
                ORDER BY sort_order, code
                """
            ).fetchall()
            route_status_defs = self._conn.execute(
                """
                SELECT code, name_zh, dps_status FROM shipment_route_status_codes
                WHERE is_active = 1
                ORDER BY sort_order, code
                """
            ).fetchall()
            channel_rows = self._conn.execute(
                f"""
                SELECT TRIM(s.channel_code) AS code,
                       MAX(COALESCE(NULLIF(TRIM(cc.name_zh), ''), TRIM(s.channel_code))) AS name_zh
                FROM {TABLE_NAME} s
                LEFT JOIN {CHANNEL_CODES_TABLE} cc ON TRIM(s.channel_code) = TRIM(cc.code)
                WHERE s.channel_code IS NOT NULL AND TRIM(s.channel_code) != ''
                GROUP BY TRIM(s.channel_code)
                ORDER BY name_zh, code
                """
            ).fetchall()
            channel_name_rows = self._conn.execute(
                f"""
                SELECT DISTINCT cc.name_zh AS v
                FROM {TABLE_NAME} s
                INNER JOIN {CHANNEL_CODES_TABLE} cc ON s.channel_code = cc.code
                WHERE cc.name_zh IS NOT NULL AND TRIM(cc.name_zh) != ''
                ORDER BY cc.name_zh
                """
            ).fetchall()
            channel_category_rows = self._conn.execute(
                f"""
                SELECT DISTINCT cc.category AS v
                FROM {TABLE_NAME} s
                INNER JOIN {CHANNEL_CODES_TABLE} cc ON s.channel_code = cc.code
                WHERE cc.category IS NOT NULL AND TRIM(cc.category) != ''
                ORDER BY cc.category
                """
            ).fetchall()
            origin_wh_rows = self._conn.execute(
                f"""
                SELECT DISTINCT origin_warehouse_code AS v FROM {TABLE_NAME}
                WHERE origin_warehouse_code IS NOT NULL AND TRIM(origin_warehouse_code) != ''
                ORDER BY origin_warehouse_code
                """
            ).fetchall()
            group_rows = self._conn.execute(
                f"""
                SELECT id, group_no, group_name
                FROM {GROUPS_TABLE}
                ORDER BY group_no DESC
                LIMIT 500
                """
            ).fetchall()
            carrier_rows = self._conn.execute(
                f"""
                SELECT DISTINCT s.carrier_code AS code,
                       COALESCE(
                           NULLIF(TRIM(crc.name_zh), ''),
                           NULLIF(TRIM(crc_by_id.name_zh), ''),
                           s.carrier_code
                       ) AS name_zh
                FROM {TABLE_NAME} s
                LEFT JOIN {CARRIER_CODES_TABLE} crc ON s.carrier_code = crc.code
                LEFT JOIN {CARRIER_CODES_TABLE} crc_by_id ON crc.code IS NULL
                    AND TRIM(COALESCE(s.carrier_code, '')) != ''
                    AND s.carrier_code = crc_by_id.carrier_id
                WHERE s.carrier_code IS NOT NULL AND TRIM(s.carrier_code) != ''
                ORDER BY name_zh, code
                """
            ).fetchall()
        carriers = [
            {"code": str(r["code"]), "nameZh": str(r["name_zh"] or r["code"])}
            for r in carrier_rows
        ]
        channels = []
        seen_channel_codes: set[str] = set()
        for r in channel_rows:
            code = str(r["code"]).strip()
            if not code or code in seen_channel_codes:
                continue
            seen_channel_codes.add(code)
            channels.append(
                {"code": code, "nameZh": str(r["name_zh"] or code).strip() or code}
            )
        channels.sort(key=lambda c: (c["nameZh"].casefold(), c["code"]))
        return {
            "customers": out["customer"],
            "carriers": carriers,
            "carrierCodes": [c["code"] for c in carriers],
            "supplierNames": out["supplier_name"],
            "channels": channels,
            "countryCodes": out["country_code"],
            "channelCodes": [c["code"] for c in channels] or out["channel_code"],
            "channelNameZhs": [str(r["v"]) for r in channel_name_rows],
            "channelCategories": [str(r["v"]) for r in channel_category_rows],
            "originWarehouseCodes": [str(r["v"]) for r in origin_wh_rows],
            "statusCodes": out["status_code"],
            "routeStatuses": [
                {
                    "code": str(r["code"]),
                    "nameZh": str(r["name_zh"] or r["code"]),
                    "dpsStatus": str(r["dps_status"] or ""),
                }
                for r in route_status_defs
            ],
            "exceptionCodes": [str(r["v"]) for r in exc_in_use],
            "exceptionTypes": [
                {
                    "code": str(r["code"]),
                    "nameZh": str(r["name_zh"] or r["code"]),
                    "phaseCategory": str(
                        r["phase_category"] if "phase_category" in r.keys() else "post_port"
                    )
                    or "post_port",
                }
                for r in exception_defs
            ],
            "groups": [
                {
                    "id": str(r["id"]),
                    "groupNo": str(r["group_no"]),
                    "groupName": str(r["group_name"] or ""),
                }
                for r in group_rows
            ],
        }

    def update_internal_tracking_summary(
        self,
        shipment_no: str,
        latest_time: str,
        latest_desc: str,
        *,
        log_count: int | None = None,
        status_code: str | None = None,
        delivered_time: str | None = None,
    ) -> None:
        sn = shipment_no.strip()
        if not sn:
            return
        old_row: sqlite3.Row | None = None
        with self._database.lock:
            old_row = self._conn.execute(
                f"""
                SELECT id, shipment_no, vessel_voyage, destination_port_code,
                       latest_tracking_time, latest_tracking_desc
                FROM {TABLE_NAME} WHERE shipment_no = ?
                """,
                (sn,),
            ).fetchone()
        count = log_count
        with self._database.lock:
            if count is None:
                count = self._conn.execute(
                    f"SELECT COUNT(*) AS c FROM {INTERNAL_TRACKING_TABLE} WHERE shipment_no = ?",
                    (sn,),
                ).fetchone()["c"]
            sets = [
                "latest_tracking_time = ?",
                "latest_tracking_desc = ?",
                "tracking_log_count = ?",
                "updated_time = ?",
            ]
            params: list[Any] = [
                latest_time,
                latest_desc or "",
                int(count),
                now_str(),
            ]
            sc = (status_code or "").strip()
            if sc:
                sets.append("status_code = ?")
                params.append(sc)
            dt = (delivered_time or "").strip()
            if dt:
                sets.append("delivered_time = ?")
                params.append(dt)
            params.append(sn)
            self._conn.execute(
                f"UPDATE {TABLE_NAME} SET {', '.join(sets)} WHERE shipment_no = ?",
                params,
            )
            self._conn.commit()
        if old_row is not None:
            ShipmentSubscriptionsRepository(self._database).maybe_notify_tracking(
                shipment_id=str(old_row["id"]),
                shipment_no=str(old_row["shipment_no"]),
                vessel_voyage=old_row["vessel_voyage"] or "",
                destination_port_code=old_row["destination_port_code"] or "",
                source="internal",
                old_time=old_row["latest_tracking_time"],
                old_desc=old_row["latest_tracking_desc"],
                new_time=latest_time,
                new_desc=latest_desc,
            )

    def update_tracking_status(self, shipment_no: str, previous: str, status: str) -> bool:
        """只更新大状态，查询期间已发生变化的运单留待下次同步。"""
        with self._database.lock, self._conn:
            result = self._conn.execute(
                f"""UPDATE {TABLE_NAME} SET status_code = ?, updated_time = ?
                    WHERE shipment_no = ? AND TRIM(COALESCE(status_code, '')) = ?""",
                (status, now_str(), shipment_no, previous),
            )
            return result.rowcount == 1

    def update_tracking_summary(
        self,
        shipment_no: str,
        latest_time: str,
        latest_desc: str,
        *,
        log_count: int | None = None,
    ) -> None:
        """兼容别名：内部轨迹摘要。"""
        self.update_internal_tracking_summary(
            shipment_no, latest_time, latest_desc, log_count=log_count
        )

    def record_pod_status(self, shipment_no: str, carrier: str, status: str) -> None:
        code = (carrier or "").strip()
        with self._database.lock, self._conn:
            self._conn.execute(
                f"UPDATE {TABLE_NAME} SET pod_status = ?, pod_carrier_code = ? "
                "WHERE shipment_no = ? AND TRIM(COALESCE(carrier_code, '')) = ? "
                "AND (pod_status IS NOT ? OR pod_carrier_code IS NOT ?)",
                (status, code, shipment_no, code, status, code),
            )

    def set_carrier_id_if_empty(self, shipment_no: str, carrier_id: str) -> bool:
        """承运商侧单号/工作号：仅当库内为空时写入，返回是否新写入。"""
        sn = shipment_no.strip()
        cid = (carrier_id or "").strip()
        if not sn or not cid:
            return False
        with self._database.lock:
            cur = self._conn.execute(
                f"""
                UPDATE {TABLE_NAME}
                SET carrier_id = ?
                WHERE shipment_no = ?
                  AND (carrier_id IS NULL OR TRIM(carrier_id) = '')
                """,
                (cid, sn),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def set_carrier_id(self, shipment_no: str, carrier_id: str) -> bool:
        """写入承运商侧单号/工作号（覆盖已有值）。"""
        sn = shipment_no.strip()
        cid = (carrier_id or "").strip()
        if not sn or not cid:
            return False
        now = now_str()
        with self._database.lock:
            cur = self._conn.execute(
                f"""
                UPDATE {TABLE_NAME}
                SET carrier_id = ?, updated_time = ?
                WHERE shipment_no = ?
                """,
                (cid, now, sn),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def set_tracking_number(self, shipment_no: str, tracking_number: str) -> bool:
        """写入运单主追踪号（TOPDA 根 trackingNum 等）。"""
        sn = shipment_no.strip()
        tn = normalize_tracking_field_value(tracking_number)
        if not sn or not tn:
            return False
        with self._database.lock:
            cur = self._conn.execute(
                f"""
                UPDATE {TABLE_NAME}
                SET tracking_number = ?, updated_time = ?
                WHERE shipment_no = ?
                """,
                (tn, now_str(), sn),
            )
            self._conn.commit()
            wrote = cur.rowcount > 0
        if wrote:
            self._persist_conwest_tracking_numbers(sn, tn, self._shipment_ctns(sn))
        return wrote

    def set_tracking_number_if_empty(
        self,
        shipment_no: str,
        tracking_number: str,
        *,
        express_code: str | None = None,
    ) -> bool:
        """尾程快递单号（UPS/FedEx 等）：仅当库内为空时写入；可选顺带填空 express_code。"""
        sn = shipment_no.strip()
        tn = normalize_tracking_field_value(tracking_number)
        if not sn or not tn:
            return False
        ec = normalize_express_code(express_code) if express_code else None
        with self._database.lock:
            if ec:
                cur = self._conn.execute(
                    f"""
                    UPDATE {TABLE_NAME}
                    SET tracking_number = ?,
                        express_code = CASE
                            WHEN express_code IS NULL OR TRIM(express_code) = '' THEN ?
                            ELSE express_code
                        END,
                        updated_time = ?
                    WHERE shipment_no = ?
                      AND (tracking_number IS NULL OR TRIM(tracking_number) = '')
                    """,
                    (tn, ec, now_str(), sn),
                )
            else:
                cur = self._conn.execute(
                    f"""
                    UPDATE {TABLE_NAME}
                    SET tracking_number = ?, updated_time = ?
                    WHERE shipment_no = ?
                      AND (tracking_number IS NULL OR TRIM(tracking_number) = '')
                    """,
                    (tn, now_str(), sn),
                )
            self._conn.commit()
            wrote = cur.rowcount > 0
        if wrote:
            self._persist_conwest_tracking_numbers(sn, tn, self._shipment_ctns(sn))
        return wrote

    def update_carrier_tracking_summary(
        self,
        shipment_no: str,
        latest_time: str,
        latest_desc: str,
        *,
        log_count: int | None = None,
        carrier_id: str | None = None,
        tracking_number: str | None = None,
    ) -> None:
        sn = shipment_no.strip()
        if not sn:
            return
        old_row: sqlite3.Row | None = None
        with self._database.lock:
            old_row = self._conn.execute(
                f"""
                SELECT id, shipment_no, vessel_voyage, destination_port_code,
                       latest_carrier_time, latest_carrier_desc
                FROM {TABLE_NAME} WHERE shipment_no = ?
                """,
                (sn,),
            ).fetchone()
        count = log_count
        with self._database.lock:
            if count is None:
                count = self._conn.execute(
                    "SELECT COUNT(*) AS c FROM carrier_tracking_logs WHERE shipment_no = ?",
                    (sn,),
                ).fetchone()["c"]
            self._conn.execute(
                f"""
                UPDATE {TABLE_NAME}
                SET latest_carrier_time = ?,
                    latest_carrier_desc = ?,
                    carrier_log_count = ?
                WHERE shipment_no = ?
                """,
                (latest_time, latest_desc or "", int(count), sn),
            )
            cid = (carrier_id or "").strip()
            if cid:
                self._conn.execute(
                    f"""
                    UPDATE {TABLE_NAME}
                    SET carrier_id = ?
                    WHERE shipment_no = ?
                      AND (carrier_id IS NULL OR TRIM(carrier_id) = '')
                    """,
                    (cid, sn),
                )
            tn = normalize_tracking_field_value(tracking_number)
            if tn:
                self._conn.execute(
                    f"""
                    UPDATE {TABLE_NAME}
                    SET tracking_number = ?
                    WHERE shipment_no = ?
                      AND (tracking_number IS NULL OR TRIM(tracking_number) = '')
                    """,
                    (tn, sn),
                )
            self._conn.commit()
        if old_row is not None:
            ShipmentSubscriptionsRepository(self._database).maybe_notify_tracking(
                shipment_id=str(old_row["id"]),
                shipment_no=str(old_row["shipment_no"]),
                vessel_voyage=old_row["vessel_voyage"] or "",
                destination_port_code=old_row["destination_port_code"] or "",
                source="carrier",
                old_time=old_row["latest_carrier_time"],
                old_desc=old_row["latest_carrier_desc"],
                new_time=latest_time,
                new_desc=latest_desc,
            )

    def list_shipment_nos_by_status_codes(self, status_codes: list[str]) -> list[str]:
        """按 status_code 精确列出运单号（TRIM 后匹配，保留 0 与 01 的区别）。"""
        cleaned = list(dict.fromkeys(c.strip() for c in status_codes if c and str(c).strip()))
        if not cleaned:
            return []
        placeholders = ", ".join("?" * len(cleaned))
        with self._database.lock:
            rows = self._conn.execute(
                f"""
                SELECT shipment_no FROM {TABLE_NAME}
                WHERE TRIM(shipment_no) != ''
                  AND TRIM(COALESCE(status_code, '')) IN ({placeholders})
                ORDER BY shipment_no
                """,
                cleaned,
            ).fetchall()
        return [str(r["shipment_no"]) for r in rows]

    def list_for_carrier_sync(
        self,
        shipment_nos: list[str] | None = None,
        *,
        include_delivered: bool = False,
    ) -> list[dict[str, Any]]:
        """承运商轨迹：全库/批处理仅 IN_TRANSIT；指定单号时可含已签收。"""
        allow_delivered = bool(shipment_nos) and include_delivered
        status_sql = carrier_tracking_sync_eligible_sql(include_delivered=allow_delivered)
        carrier_eligible_sql, carrier_eligible_params = carrier_no_tracking_eligible_sql()
        with self._database.lock:
            if shipment_nos:
                cleaned = list(dict.fromkeys(s.strip() for s in shipment_nos if s and s.strip()))
                if not cleaned:
                    return []
                placeholders = ", ".join("?" * len(cleaned))
                rows = self._conn.execute(
                    f"""
                    SELECT shipment_no, customer, carrier_code, supplier_name, carrier_id, route_status,
                           tracking_number, ctns, latest_carrier_time, latest_carrier_desc,
                           NOT ({carrier_eligible_sql}) AS is_fcl_carrier
                    FROM {TABLE_NAME} AS s
                    WHERE TRIM(shipment_no) != ''
                      AND {status_sql}
                      AND shipment_no IN ({placeholders})
                    ORDER BY shipment_no
                    """,
                    [*carrier_eligible_params, *cleaned],
                ).fetchall()
            else:
                rows = self._conn.execute(
                    f"""
                    SELECT shipment_no, customer, carrier_code, supplier_name, carrier_id, route_status,
                           tracking_number, ctns, latest_carrier_time, latest_carrier_desc,
                           NOT ({carrier_eligible_sql}) AS is_fcl_carrier
                    FROM {TABLE_NAME} AS s
                    WHERE TRIM(shipment_no) != ''
                      AND {status_sql}
                    ORDER BY shipment_no
                    """,
                    carrier_eligible_params,
                ).fetchall()
        return [
            {
                "shipment_no": r["shipment_no"],
                "customer": r["customer"] or "",
                "carrier_code": r["carrier_code"] or "",
                "route_status": r["route_status"],
                "supplier_name": r["supplier_name"] or "",
                "carrier_id": r["carrier_id"] or "",
                "tracking_number": r["tracking_number"] or "",
                "ctns": r["ctns"],
                "latest_carrier_time": r["latest_carrier_time"] or "",
                "latest_carrier_desc": r["latest_carrier_desc"] or "",
                "is_fcl_carrier": bool(r["is_fcl_carrier"]),
            }
            for r in rows
        ]

    def touch_amz_push_at(self, item_id: str, pushed_at: str) -> None:
        with self._database.lock:
            self._conn.execute(
                f"""
                UPDATE {TABLE_NAME}
                SET amz_push_at = ?, updated_time = ?
                WHERE id = ?
                """,
                (pushed_at, pushed_at, item_id),
            )
            self._conn.commit()

    def mark_dps_delivered(self, orders: dict[str, str]) -> None:
        from .shipment_order_status import STATUS_DELIVERED, STATUS_IN_TRANSIT, LEGACY_IN_TRANSIT

        with self._database.lock, self._conn:
            now = now_str()
            for item_id, waybill_id in orders.items():
                result = self._conn.execute(
                    f"""UPDATE {TABLE_NAME} SET status_code = ?, updated_time = ?
                        WHERE id = ? AND waybill_id = ? AND status_code IN (?, ?)""",
                    (STATUS_DELIVERED, now, item_id, waybill_id, STATUS_IN_TRANSIT, LEGACY_IN_TRANSIT),
                )
                if result.rowcount != 1:
                    raise ValueError("运单已变化")

    def get_by_id(self, item_id: str) -> dict[str, Any] | None:
        with self._database.lock:
            row = self._conn.execute(
                f"""
                SELECT {_LIST_SELECT} FROM {_LIST_FROM}
                WHERE s.id = ?
                """,
                (item_id,),
            ).fetchone()
        if row is None:
            return None
        return self._enrich_subscribed(_row_to_api(row))

    def existing_shipment_nos(self, nos: list[str]) -> set[str]:
        if not nos:
            return set()
        placeholders = ",".join("?" for _ in nos)
        with self._database.lock:
            return {row[0] for row in self._conn.execute(
                f"SELECT UPPER(shipment_no) FROM {TABLE_NAME} WHERE UPPER(shipment_no) IN ({placeholders})",
                nos,
            )}

    def get_by_shipment_no(self, shipment_no: str) -> dict[str, Any] | None:
        with self._database.lock:
            row = self._conn.execute(
                f"""
                SELECT {_LIST_SELECT} FROM {_LIST_FROM}
                WHERE s.shipment_no = ?
                """,
                (shipment_no.strip(),),
            ).fetchone()
        if row is None:
            return None
        return self._enrich_subscribed(_row_to_api(row))

    def get_by_shipment_or_customer_no(self, no: str) -> dict[str, Any] | None:
        """运单号精确匹配；否则按客户订单号/关联单号匹配首条。"""
        key = no.strip()
        if not key:
            return None
        row = self.get_by_shipment_no(key)
        if row:
            return row
        with self._database.lock:
            found = self._conn.execute(
                f"""
                SELECT * FROM {TABLE_NAME}
                WHERE customer_no = ? OR ref_shipment_no = ?
                ORDER BY datetime(updated_time) DESC
                LIMIT 1
                """,
                (key, key),
            ).fetchone()
        if found is None:
            return None
        return self._enrich_subscribed(_row_to_api(found))

    def get_by_lookup_priority(self, key: str) -> dict[str, Any] | None:
        """同一关键字依次精确匹配：运单号 → 货件号 → 客户编号，命中即返回（同档多条取 updated_time 最新）。"""
        token = (key or "").strip()
        if not token:
            return None
        row = self.get_by_shipment_no(token)
        if row is not None:
            return row
        with self._database.lock:
            found = self._conn.execute(
                f"""
                SELECT * FROM {TABLE_NAME}
                WHERE customer_shipment_id = ?
                ORDER BY datetime(updated_time) DESC
                LIMIT 1
                """,
                (token,),
            ).fetchone()
        if found is not None:
            return self._enrich_subscribed(_row_to_api(found))
        with self._database.lock:
            found = self._conn.execute(
                f"""
                SELECT * FROM {TABLE_NAME}
                WHERE customer_no = ?
                ORDER BY datetime(updated_time) DESC
                LIMIT 1
                """,
                (token,),
            ).fetchone()
        if found is None:
            return None
        return self._enrich_subscribed(_row_to_api(found))

    def list_shipment_nos_for_dps_route_sync(self) -> list[str]:
        """选择有 DPS 运单 ID 且仍需批量更新明细的运单。"""
        from .shipment_order_status import DPS_ROUTE_SYNC_EXCLUDED_STATUSES

        excluded_codes = sorted(DPS_ROUTE_SYNC_EXCLUDED_STATUSES)
        placeholders = ", ".join("?" for _ in excluded_codes)
        with self._database.lock:
            rows = self._conn.execute(
                f"""
                SELECT shipment_no FROM {TABLE_NAME}
                WHERE TRIM(COALESCE(shipment_no, '')) != ''
                  AND waybill_id IS NOT NULL AND TRIM(waybill_id) != ''
                  AND UPPER(TRIM(COALESCE(status_code, ''))) NOT IN ({placeholders})
                ORDER BY shipment_no
                """,
                excluded_codes,
            ).fetchall()
        return [str(r["shipment_no"]) for r in rows]

    def list_for_tracking_sync(
        self,
        shipment_nos: list[str] | None = None,
        *,
        include_delivered: bool = False,
        include_preport: bool = False,
    ) -> list[dict[str, str]]:
        """内部轨迹：全库/批处理不含已签收；指定单号时可含已签收。"""
        allow_delivered = bool(shipment_nos) and include_delivered
        status_sql = internal_tracking_sync_eligible_sql(
            include_delivered=allow_delivered,
            include_preport=bool(shipment_nos) and include_preport,
        )
        with self._database.lock:
            if shipment_nos:
                cleaned = list(dict.fromkeys(s.strip() for s in shipment_nos if s and s.strip()))
                if not cleaned:
                    return []
                placeholders = ", ".join("?" * len(cleaned))
                rows = self._conn.execute(
                    f"""
                    SELECT shipment_no, customer, channel_code, carrier_code,
                           status_code, latest_tracking_time, latest_tracking_desc
                    FROM {TABLE_NAME}
                    WHERE TRIM(shipment_no) != ''
                      AND {status_sql}
                      AND shipment_no IN ({placeholders})
                    ORDER BY shipment_no
                    """,
                    cleaned,
                ).fetchall()
            else:
                rows = self._conn.execute(
                    f"""
                    SELECT shipment_no, customer, channel_code, carrier_code,
                           status_code, latest_tracking_time, latest_tracking_desc
                    FROM {TABLE_NAME}
                    WHERE TRIM(shipment_no) != ''
                      AND {status_sql}
                    ORDER BY shipment_no
                    """
                ).fetchall()
        return [
            {
                "tracking_number": r["shipment_no"],
                "customer": r["customer"] or "",
                "channel": r["channel_code"] or "",
                "carrier": r["carrier_code"] or "",
                "status_code": r["status_code"] or "",
                "latest_tracking_time": r["latest_tracking_time"] or "",
                "latest_tracking_desc": r["latest_tracking_desc"] or "",
            }
            for r in rows
        ]

    def list_ids_by_shipment_nos(self, shipment_nos: list[str]) -> list[str]:
        cleaned = list(dict.fromkeys(s.strip() for s in shipment_nos if s and s.strip()))
        if not cleaned:
            return []
        placeholders = ", ".join("?" * len(cleaned))
        with self._database.lock:
            rows = self._conn.execute(
                f"""
                SELECT id FROM {TABLE_NAME}
                WHERE shipment_no IN ({placeholders})
                """,
                cleaned,
            ).fetchall()
        return [str(r["id"]) for r in rows]

    def insert_row(self, data: dict[str, Any]) -> dict[str, Any]:
        payload = _normalize_payload(data)
        marks=self._pop_marks_payload(payload)
        shipment_no = (payload.get("shipment_no") or "").strip()
        if not shipment_no:
            raise ValueError("运单号不能为空")
        now = now_str()
        rid = str(uuid.uuid4())
        cols = ["id", "shipment_no", "created_time", "updated_time"]
        vals: list[Any] = [rid, shipment_no, now, now]
        for col in _UPDATABLE:
            if col in payload:
                cols.append(col)
                vals.append(payload[col])
        placeholders = ", ".join("?" for _ in cols)
        col_sql = ", ".join(cols)
        with self._database.lock:
            try:
                self._conn.execute(f"INSERT INTO {TABLE_NAME} ({col_sql}) VALUES ({placeholders})",vals)
                if marks is not None:replace_locked(self._conn,rid,marks)
                self._conn.commit()
            except Exception:
                self._conn.rollback();raise
        if payload.get("tracking_number"):
            self._persist_conwest_tracking_numbers(
                shipment_no,
                payload.get("tracking_number"),
                payload.get("ctns"),
            )
        row = self.get_by_id(rid)
        if row is None:
            raise RuntimeError("插入后读取失败")
        return row

    def update_row(
        self,
        item_id: str,
        data: dict[str, Any],
        *,
        edit_action: str | None = None,
    ) -> dict[str, Any]:
        existing = self.get_by_id(item_id)
        if existing is None:
            raise KeyError(item_id)
        payload = _normalize_payload(data)
        marks=self._pop_marks_payload(payload)
        payload.pop("shipment_no", None)
        if "dps_lnoff" not in payload and any(
            key in payload and payload[key] != existing.get(api_key)
            for key, api_key in (("actual_weight", "actualWeight"), ("volume_cbm", "volumeCbm"))
        ):
            payload["dps_lnoff"] = None
        if not payload and marks is None:
            return existing
        sets = [f"{col} = ?" for col in payload]
        sets.append("updated_time = ?")
        vals = list(payload.values()) + [now_str(), item_id]
        with self._database.lock:
            try:
                before = self._conn.execute("SELECT * FROM shipments WHERE id=?", (item_id,)).fetchone() if edit_action else None
                cur=self._conn.execute(f"UPDATE {TABLE_NAME} SET {', '.join(sets)} WHERE id = ?",vals)
                if cur.rowcount == 0:raise KeyError(item_id)
                if marks is not None:replace_locked(self._conn,item_id,marks)
                if before is not None:
                    changed = [key for key, value in payload.items() if before[key] != value]
                    if changed:
                        self._conn.execute(
                            "INSERT INTO shipment_edit_events(shipment_id, recorded_at, action, fields) VALUES (?,?,?,?)",
                            (item_id, vals[-2], edit_action, ",".join(changed)),
                        )
                self._conn.commit()
            except Exception:
                self._conn.rollback();raise
        row = self.get_by_id(item_id)
        if row is None:
            raise KeyError(item_id)
        if "tracking_number" in payload:
            self._persist_conwest_tracking_numbers(
                row["shipmentNo"],
                payload.get("tracking_number"),
                payload.get("ctns") if "ctns" in payload else row.get("ctns"),
            )
        return row

    def upsert_by_shipment_no(self, data: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        """返回 (记录, 是否新建)。"""
        payload = _normalize_payload(data)
        shipment_no = (payload.get("shipment_no") or "").strip()
        if not shipment_no:
            raise ValueError("运单号不能为空")
        existing = self.get_by_shipment_no(shipment_no)
        if existing is None:
            if not payload.get("status_code"):
                payload["status_code"] = "0"
            return self.insert_row(payload), True
        # 更新：仅覆盖 Excel 中填写的字段，空单元格不写入
        update_payload = {
            k: v for k, v in payload.items() if k != "shipment_no" and v is not None
        }
        if not update_payload:
            return existing, False
        return self.update_row(existing["id"], update_payload), False

    def list_shipments_missing_zipcode(self) -> list[sqlite3.Row]:
        with self._database.lock:
            return self._conn.execute(
                f"""
                SELECT id, shipment_no, address_code, address_type, delivery_address, country_code
                FROM {TABLE_NAME}
                WHERE zipcode IS NULL OR TRIM(zipcode) = ''
                ORDER BY datetime(updated_time) DESC, shipment_no
                """
            ).fetchall()

    def batch_apply_zipcodes(self, updates: list[tuple[str, str]]) -> int:
        if not updates:
            return 0
        now = now_str()
        count = 0
        with self._database.lock:
            for sid, zipcode in updates:
                pc = (zipcode or "").strip()
                if not pc:
                    continue
                cur = self._conn.execute(
                    f"""
                    UPDATE {TABLE_NAME}
                    SET zipcode = ?, updated_time = ?
                    WHERE id = ?
                      AND (zipcode IS NULL OR TRIM(zipcode) = '')
                    """,
                    (pc, now, sid),
                )
                count += cur.rowcount
            self._conn.commit()
        return count

    def replace_channel_code_matching_names(self, target_code: str, *names: str) -> int:
        """将 channel_code 等于给定中文名/别名的运单批量改为标准编码。"""
        code = (target_code or "").strip()
        labels: list[str] = []
        seen: set[str] = set()
        for raw in names:
            name = (raw or "").strip()
            if not name or name == code or name in seen:
                continue
            seen.add(name)
            labels.append(name)
        if not code or not labels:
            return 0
        now = now_str()
        total = 0
        with self._database.lock:
            for name in labels:
                cur = self._conn.execute(
                    f"""
                    UPDATE {TABLE_NAME}
                    SET channel_code = ?, updated_time = ?
                    WHERE TRIM(channel_code) = ?
                      AND TRIM(COALESCE(channel_code, '')) != ?
                    """,
                    (code, now, name, code),
                )
                total += cur.rowcount
            self._conn.commit()
        return total

    def replace_carrier_code_matching_names(self, target_code: str, *names: str) -> int:
        """将 carrier_code 等于给定中文名/别名的运单批量改为标准编码。"""
        code = (target_code or "").strip()
        labels: list[str] = []
        seen: set[str] = set()
        for raw in names:
            name = (raw or "").strip()
            if not name or name == code or name in seen:
                continue
            seen.add(name)
            labels.append(name)
        if not code or not labels:
            return 0
        now = now_str()
        total = 0
        with self._database.lock:
            for name in labels:
                cur = self._conn.execute(
                    f"""
                    UPDATE {TABLE_NAME}
                    SET carrier_code = ?, updated_time = ?
                    WHERE TRIM(carrier_code) = ?
                      AND TRIM(COALESCE(carrier_code, '')) != ?
                    """,
                    (code, now, name, code),
                )
                total += cur.rowcount
            self._conn.commit()
        return total

    def delete_row(self, item_id: str) -> bool:
        with self._database.lock:
            self._conn.execute("DELETE FROM shipment_edit_events WHERE shipment_id=?", (item_id,))
            self._conn.execute("DELETE FROM shipment_marks WHERE shipment_id=?",(item_id,))
            cur = self._conn.execute(
                f"DELETE FROM {TABLE_NAME} WHERE id = ?",
                (item_id,),
            )
            self._conn.commit()
        if cur.rowcount > 0:
            ShipmentSubscriptionsRepository(self._database).delete_for_shipment(item_id)
        return cur.rowcount > 0
