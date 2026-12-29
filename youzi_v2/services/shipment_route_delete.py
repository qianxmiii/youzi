"""Delete an identified DPS route node and refresh the shipment's internal tracking."""

import logging
from urllib.parse import quote, urlsplit, urlunsplit

import requests
from fastapi import HTTPException

from ..db.shipment_route_status import map_dps_route_status
from ..db.shipment_tracking_time_candidates_repository import ShipmentTrackingTimeCandidatesRepository
from .logistics_tracking import latest_from_logs
from .shipment_dps_route_status_sync import sync_route_status_by_waybill_ids
from .shipment_query_config import load_config_json, resolve_dps_authorization
from .sync_coordination import check_dps_response, serialized_sync
from .tracking_time_writeback import recalculate_for_shipment

logger = logging.getLogger(__name__)


def delete_dps_route_node(config_path, node_id: str):
    config = load_config_json(config_path)
    block = config.get("dps_deleteRouteByID")
    if not isinstance(block, dict) or not str(block.get("url") or "").strip():
        raise ValueError("请配置 dps_deleteRouteByID.url")
    if str(block.get("method") or "DELETE").strip().upper() != "DELETE":
        raise ValueError("dps_deleteRouteByID.method 必须为 DELETE")
    authorization = resolve_dps_authorization(config, block)
    if not authorization:
        raise ValueError("请配置 DPS 授权")
    timeout = min(60, max(1, int(block.get("timeout") or 30)))
    base = urlsplit(block["url"].strip())
    url = urlunsplit(base._replace(path=f"{base.path.rstrip('/')}/{quote(node_id, safe='')}"))

    try:
        response = requests.delete(url, headers={"Authorization": authorization}, timeout=timeout)
        check_dps_response(response)
        if not 200 <= response.status_code < 300:
            raise HTTPException(502, f"DPS 删除路由返回 HTTP {response.status_code}")
        if response.status_code != 204:
            body = response.json()
            check_dps_response(response, body)
            if (
                not isinstance(body, dict)
                or str(body.get("code")) not in {"0", "200"}
                or body.get("success") is False
                or body.get("data") is False
            ):
                raise HTTPException(502, "DPS 未确认删除成功，请刷新轨迹后核对")
    except (requests.RequestException, ValueError) as exc:
        raise HTTPException(502, "DPS 删除结果待核对，请刷新轨迹后再操作") from exc


@serialized_sync
def delete_route(shipments, tracking, config_path, shipment_id, log_id):
    shipment = shipments.get_by_id(shipment_id)
    if shipment is None:
        raise HTTPException(404, "运单不存在")
    shipment_no = shipment["shipmentNo"]
    node = tracking.get_dps_node(shipment_no, log_id)
    if node is None:
        raise HTTPException(404, "这条内部路由没有可删除的 DPS 路由 ID")

    node_id = node["dps_node_id"].strip()
    delete_dps_route_node(config_path, node_id)

    try:
        tracking.delete_dps_node(shipment_no, node_id)
        logs = tracking.list_tracking_pairs(shipment_no)
        latest_time, latest_desc = latest_from_logs(logs)
        shipments.update_internal_tracking_summary(shipment_no, latest_time, latest_desc, log_count=len(logs))
        database = shipments._database
        recalculate_for_shipment(
            database, shipment_no=shipment_no, candidates_repo=ShipmentTrackingTimeCandidatesRepository(database),
        )
        result = sync_route_status_by_waybill_ids(
            shipments, config_path, [shipment_no],
            removed_node=(node_id, map_dps_route_status(node["dps_status"]), node["tracking_time"]),
        )
        refreshed = not (result["failed"] or result["missingWaybillId"])
    except Exception:
        # The remote deletion already succeeded. A refresh failure must not trigger a second DELETE.
        logger.exception("Failed to refresh tracking after DPS route deletion")
        refreshed = False
    return {"refreshed": refreshed}
