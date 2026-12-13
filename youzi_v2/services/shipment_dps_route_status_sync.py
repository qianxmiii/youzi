"""按 waybillId 拉取 DPS 节点，同步内部轨迹和明细状态。"""

from __future__ import annotations
from .sync_coordination import (
    serialized_sync, pending_rows, checkpointed_rows, retry_item, DpsAuthorizationExpired,
)

from pathlib import Path
from typing import Any, Callable

from ..db.datetime_util import normalize_tracking_time
from ..db.shipment_order_status import DPS_ROUTE_SYNC_EXCLUDED_STATUSES
from ..db.shipment_route_status import map_dps_route_status
from ..db.shipment_sla import (
    SLA_DELIVERED_ROUTE_STATUS,
    SLA_FIELD_ARRIVED_POD_TIME,
    SLA_FIELD_DEST_TRANSIT_TIME,
    SLA_FIELD_LAST_MILE_HANDOVER_TIME,
    SLA_FIELD_TRACK_SIGNED_TIME,
    SLA_FIELD_WAREHOUSE_IN_TIME,
)
from ..db.shipments_repository import ShipmentsRepository
from ..db.shipment_tracking_time_candidates_repository import ShipmentTrackingTimeCandidatesRepository
from ..db.tracking_logs_repository import TrackingLogsRepository
from .dps_waybill_route_info import query_waybill_route_info
from .bills_of_lading import record_bill_route_nodes
from .logistics_tracking import latest_from_logs
from .shipment_route_status_exception import apply_customs_exception_from_route_status
from .shipment_sla_scan import maybe_resolve_alerts_after_delivery
from .tracking_time_writeback import recalculate_for_shipment

LogFn = Callable[[str], None]

# 异常跟踪阶段卡点起算：取各明细状态首次出现的 nodeTime
_ROUTE_MILESTONE_TIME_FIELDS: dict[str, str] = {
    "WAREHOUSE_IN": SLA_FIELD_WAREHOUSE_IN_TIME,
    "ARRIVED_POD": SLA_FIELD_ARRIVED_POD_TIME,
    "DEST_TRANSIT_WAREHOUSE": SLA_FIELD_DEST_TRANSIT_TIME,
    "LAST_MILE_HANDOVER": SLA_FIELD_LAST_MILE_HANDOVER_TIME,
    "TRACK_SIGNED": SLA_FIELD_TRACK_SIGNED_TIME,
}


def _opt_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def pick_latest_milestone_from_nodes(
    nodes: list[dict[str, Any]],
) -> tuple[str | None, dict[str, Any] | None]:
    """按 nodeTime 倒序取首个可映射的关键明细状态；返回 (route_status, 该节点)。"""
    ranked = sorted(
        nodes,
        key=lambda n: normalize_tracking_time(str(n.get("nodeTime") or ""))
        or str(n.get("nodeTime") or ""),
        reverse=True,
    )
    for node in ranked:
        code = map_dps_route_status(node.get("status"))
        if code:
            return code, node
    return None, ranked[0] if ranked else None


def pick_latest_node(nodes: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not nodes:
        return None
    return max(
        nodes,
        key=lambda n: normalize_tracking_time(str(n.get("nodeTime") or ""))
        or str(n.get("nodeTime") or ""),
    )


def extract_atd_ata_from_nodes(nodes: list[dict[str, Any]]) -> dict[str, str]:
    """明细 301/306 节点最早 nodeTime → atd / ata（供空字段回写）。"""
    atd: str | None = None
    ata: str | None = None
    for node in nodes:
        code = map_dps_route_status(node.get("status"))
        raw_time = normalize_tracking_time(str(node.get("nodeTime") or ""))
        if not raw_time:
            continue
        if code == "DEPARTED_POL":
            if atd is None or raw_time < atd:
                atd = raw_time
        elif code == "ARRIVED_POD":
            if ata is None or raw_time < ata:
                ata = raw_time
    out: dict[str, str] = {}
    if atd:
        out["atd"] = atd
    if ata:
        out["ata"] = ata
    return out


def extract_route_milestone_times(nodes: list[dict[str, Any]]) -> dict[str, str]:
    """从节点列表提取 202/306/502 等关键节点的最早时间 → 本地字段。"""
    earliest: dict[str, str] = {}
    for node in nodes:
        code = map_dps_route_status(node.get("status"))
        if not code or code not in _ROUTE_MILESTONE_TIME_FIELDS:
            continue
        raw_time = normalize_tracking_time(str(node.get("nodeTime") or ""))
        if not raw_time:
            continue
        prev = earliest.get(code)
        if prev is None or raw_time < prev:
            earliest[code] = raw_time
    return {
        _ROUTE_MILESTONE_TIME_FIELDS[code]: time
        for code, time in earliest.items()
    }


@serialized_sync
def sync_route_status_by_waybill_ids(
    shipments_repo: ShipmentsRepository,
    config_path: Path,
    shipment_nos: list[str] | None = None,
    *,
    log: LogFn | None = None,
    removed_node: tuple[str, str | None, str] | None = None,
) -> dict[str, Any]:
    """
    对本地已有 waybill_id 的运单拉取明细节点，同步完整轨迹、明细状态和阶段时间。

    shipment_nos 为 None / 空时，跳过已签收和已取消运单。
    """

    def out(msg: str) -> None:
        if log:
            log(msg)

    if shipment_nos:
        nos = list(dict.fromkeys(n.strip() for n in shipment_nos if n and n.strip()))
    else:
        nos = shipments_repo.list_shipment_nos_for_dps_route_sync()
    nos = pending_rows(lambda ids: ids if ids is not None else nos, lambda sn: sn)
    total = len(nos)
    updated = 0
    unchanged = 0
    skipped_no_waybill = 0
    skipped_no_waybill_nos: list[str] = []
    empty = 0
    failed = 0
    customs_opened = 0
    customs_closed = 0
    errors: list[str] = []
    not_local = 0
    database = shipments_repo._database
    tracking_repo = TrackingLogsRepository(database)
    candidates_repo = ShipmentTrackingTimeCandidatesRepository(database)

    out(f"[DPS明细状态] 开始，共 {total} 单")

    for sn in checkpointed_rows(nos, lambda sn: sn):
        ship = shipments_repo.get_by_shipment_no(sn)
        if ship is None:
            retry_item()
            not_local += 1
            failed += 1
            if len(errors) < 20:
                errors.append(f"{sn}: 本地无此运单")
            continue

        status = (ship.get("statusCode") or "").strip().upper()
        if not shipment_nos and status in DPS_ROUTE_SYNC_EXCLUDED_STATUSES:
            unchanged += 1
            continue

        waybill_id = _opt_str(ship.get("waybillId"))
        if not waybill_id:
            skipped_no_waybill += 1
            skipped_no_waybill_nos.append(sn)
            continue

        try:
            nodes = query_waybill_route_info(config_path, waybill_id)
            if removed_node and any(str(node.get("id") or "").strip() == removed_node[0] for node in nodes):
                raise ValueError("DPS 轨迹仍在刷新，请稍后核对删除结果")
        except DpsAuthorizationExpired:
            raise
        except Exception as exc:  # noqa: BLE001
            retry_item()
            failed += 1
            if len(errors) < 20:
                errors.append(f"{sn}: {exc}")
            out(f"[DPS明细状态] 失败 {sn}: {exc}")
            continue

        if not nodes and not removed_node:
            empty += 1
            out(f"[DPS明细状态] {sn} 接口无节点")
            continue

        tracking_changed = tracking_repo.reconcile_dps_nodes(sn, nodes, waybill_id=waybill_id)
        logs = tracking_repo.list_tracking_pairs(sn)
        latest_time, latest_desc = latest_from_logs(logs)
        if logs and not latest_desc and any(not _opt_str(node.get("id")) for node in nodes):
            # 只有入库占位文案且缺少节点 ID，不能据此清空已有摘要。
            latest_time = ship.get("latestTrackingTime") or ""
            latest_desc = ship.get("latestTrackingDesc") or ""
        summary_changed = bool(logs) and (
            len(logs) != ship.get("trackingLogCount")
            or latest_time != (ship.get("latestTrackingTime") or "")
            or latest_desc != (ship.get("latestTrackingDesc") or "")
        )
        if tracking_changed or summary_changed:
            recalculate_for_shipment(database, shipment_no=sn, candidates_repo=candidates_repo, log=out)
            shipments_repo.update_internal_tracking_summary(
                sn, latest_time, latest_desc, log_count=len(logs),
            )
            ship = shipments_repo.get_by_shipment_no(sn) or ship

        route_status, milestone_node = pick_latest_milestone_from_nodes(nodes)
        latest = pick_latest_node(nodes) or {}
        prev_route = _opt_str(ship.get("routeStatus"))
        patch: dict[str, Any] = {}

        if route_status and route_status != prev_route:
            patch["route_status"] = route_status
        elif removed_node and not route_status and prev_route and prev_route == removed_node[1]:
            patch["route_status"] = None

        if removed_node:
            _, removed_status, removed_time = removed_node
            if removed_status and removed_time:
                with database.lock, database.conn:
                    database.conn.execute(
                        """DELETE FROM shipment_bill_milestones
                           WHERE shipment_no = ? AND route_status = ? AND node_time = ?""",
                        (sn, removed_status, removed_time),
                    )
                    customs = {
                        "EXPORT_CUSTOMS_EXCEPTION": ("export", "inspection"),
                        "EXPORT_CUSTOMS_RELEASE": ("export", "released"),
                        "IMPORT_CUSTOMS_EXCEPTION": ("import", "inspection"),
                        "IMPORT_CUSTOMS_RELEASE": ("import", "released"),
                    }.get(removed_status)
                    if customs:
                        database.conn.execute(
                            """DELETE FROM shipment_customs_nodes
                               WHERE shipment_no = ? AND phase = ? AND status = ? AND node_time = ?""",
                            (sn, *customs, removed_time),
                        )

        record_bill_route_nodes(database, sn, nodes)
        milestone_times: dict[str, str | None] = dict(extract_route_milestone_times(nodes))
        if removed_node:
            removed_field = _ROUTE_MILESTONE_TIME_FIELDS.get(removed_node[1] or "")
            if removed_field and removed_field not in milestone_times:
                milestone_times[removed_field] = None

        for field, time_val in milestone_times.items():
            camel = {
                SLA_FIELD_WAREHOUSE_IN_TIME: "routeWarehouseInTime",
                SLA_FIELD_ARRIVED_POD_TIME: "routeArrivedPodTime",
                SLA_FIELD_DEST_TRANSIT_TIME: "routeDestTransitWarehouseTime",
                SLA_FIELD_LAST_MILE_HANDOVER_TIME: "routeLastMileHandoverTime",
                SLA_FIELD_TRACK_SIGNED_TIME: "routeTrackSignedTime",
            }[field]
            previous_time = _opt_str(ship.get(camel))
            if time_val != previous_time and (time_val is not None or (removed_node and previous_time == removed_node[2])):
                patch[field] = time_val

        for field, time_val in extract_atd_ata_from_nodes(nodes).items():
            api_key = "atd" if field == "atd" else "ata"
            if _opt_str(ship.get(api_key)):
                continue
            if time_val != _opt_str(ship.get(api_key)):
                patch[field] = time_val

        node_expected = _opt_str(
            (milestone_node or {}).get("estimatedDeliveryDate")
        ) or _opt_str(latest.get("estimatedDeliveryDate"))
        expected_from_tracking = next(
            (candidate["candidateValue"] for candidate in candidates_repo.list_for_shipment(ship["id"])
             if candidate["fieldName"] == "expected_delivery_time"),
            None,
        )
        expected = expected_from_tracking or node_expected
        if expected and expected != _opt_str(ship.get("expectedDeliveryTime")):
            patch["expected_delivery_time"] = expected

        if patch:
            shipments_repo.update_row(ship["id"], patch)
        if patch or tracking_changed or summary_changed:
            updated += 1
            out(
                f"[DPS明细状态] {sn} waybillId={waybill_id} "
                f"route_status={route_status or prev_route or '—'}"
            )
        else:
            unchanged += 1

        route_for_exc = patch.get("route_status", route_status or prev_route)
        exc_result = apply_customs_exception_from_route_status(
            shipments_repo._database,
            sn,
            route_for_exc,
        )
        if exc_result.get("action") == "opened":
            customs_opened += 1
        elif exc_result.get("action") == "closed":
            customs_closed += 1

        if (route_for_exc or "").strip().upper() == SLA_DELIVERED_ROUTE_STATUS:
            maybe_resolve_alerts_after_delivery(
                shipments_repo._database,
                ship["id"],
                shipment_no=sn,
                log=out,
            )

    out(
        f"[DPS明细状态] 结束：更新 {updated}，无变化 {unchanged}，"
        f"无 waybillId {skipped_no_waybill}，空轨迹 {empty}，失败 {failed}"
    )

    return {
        "total": total,
        "updated": updated,
        "unchanged": unchanged,
        "empty": empty,
        "failed": failed,
        "notLocal": not_local,
        "missingWaybillId": skipped_no_waybill,
        "missingWaybillIdNos": skipped_no_waybill_nos[:50],
        "customsExceptionOpened": customs_opened,
        "customsExceptionClosed": customs_closed,
        "errors": errors,
    }
