"""DPS 确认签收后拉取该批运单的内部路由，不自行生成签收节点。"""
import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from threading import Lock

import requests

from ..db.shipment_order_status import STATUS_IN_TRANSIT, LEGACY_IN_TRANSIT, STATUS_DELIVERED
from .dps_waybill_route_info import query_waybill_route_info
from .shipment_route_delete import delete_dps_route_node
from .shipment_query_config import load_config_json, resolve_dps_authorization
from .shipment_dps_route_status_sync import sync_route_status_by_waybill_ids

_sign_lock = Lock()
_UNKNOWN = "签收结果未确认，请先在 DPS 核对，勿重复提交"


_AUTO_DESC = "Your goods have been signed for"


def _route_snapshot(nodes, route):
    waybill = route.waybillId
    snapshot = {}
    for node in nodes:
        key = str(node.get("id") or "").strip()
        if not key or key in snapshot or str(node.get("commerceWaybillId")) != waybill:
            raise ValueError("DPS 路由标识不完整")
        snapshot[key] = node
    manual = {key for key, node in snapshot.items()
              if str(node.get("status")) == "601" and node.get("nodeTime") == route.nodeTime
              and str(node.get("nodeDesc") or "").strip() == route.nodeDesc.strip()}
    if not manual:
        raise ValueError("尚未回读新增的签收路由")
    return snapshot, manual


def _cleanup_signed_route(path, route, before, started):
    after, manual = _route_snapshot(query_waybill_route_info(path, route.waybillId), route)
    old, original = before
    if not old.keys() <= after.keys() or not original <= manual:
        return None
    added = [key for key in after.keys() - old.keys() if str(after[key].get("status")) == "601"]
    if len(added) != 1:
        return None
    key = added[0]
    node = after[key]
    if node.get("nodeDesc") != _AUTO_DESC or not key.isdecimal():
        return None
    # DPS 自动签收的节点时间与创建时间相同，且应在本次请求附近。
    created = node.get("createTime")
    if not created or created != node.get("nodeTime"):
        return None
    stamp = datetime.strptime(created, "%Y-%m-%d %H:%M:%S")
    tolerance = timedelta(minutes=2)
    if not started - tolerance <= stamp <= _dps_now() + tolerance:
        return None
    if any(str(n.get("createTime") or "") > created or str(n.get("nodeTime") or "") > created
           for n in after.values() if str(n.get("status")) == "601"):
        return None
    delete_dps_route_node(path, key)
    return key


def _dps_now():
    return datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)


def sign_orders(repo, config_path, ids, *, signed_route=None):
    if not _sign_lock.acquire(blocking=False):
        raise ValueError("正在处理签收，请等待完成后刷新列表")
    try:
        orders = {}
        shipment_nos = []
        for item_id in ids:
            row = repo.get_by_id(item_id)
            if not row or row["statusCode"] not in (STATUS_IN_TRANSIT, LEGACY_IN_TRANSIT):
                raise ValueError("仅支持转运中的订单，请刷新后重新选择")
            waybill_id = str(row.get("waybillId") or "").strip()
            if not waybill_id:
                raise ValueError(f"{row['shipmentNo']} 缺少 DPS 运单 ID，请先更新运单")
            if waybill_id in orders.values():
                raise ValueError("存在重复的 DPS 运单 ID，请核对所选订单")
            orders[item_id] = waybill_id
            shipment_nos.append(row["shipmentNo"])

        try:
            config = load_config_json(config_path)
        except (OSError, ValueError):
            raise ValueError("无法读取 DPS 配置，请检查配置文件") from None
        block = config.get("dps_updateOrderStatus")
        if not isinstance(block, dict) or not block.get("url"):
            raise ValueError("请配置 dps_updateOrderStatus.url")
        method = str(block.get("method") or "PUT").upper()
        if method not in ("PUT", "POST"):
            raise ValueError("请检查 dps_updateOrderStatus.method")
        auth = resolve_dps_authorization(config, block)
        if not auth:
            raise ValueError("请先配置 DPS 授权")
        cleanup = None
        before = None
        if signed_route is not None:
            if len(ids) != 1 or orders[ids[0]] != signed_route.waybillId:
                raise ValueError("签收路由与当前运单不匹配，请重新打开轨迹")
            try:
                before = _route_snapshot(query_waybill_route_info(config_path, signed_route.waybillId), signed_route)
            except Exception:
                raise ValueError("未能核实新增的签收路由，本次未签收，请刷新内部路由后核对") from None
            started = _dps_now()
        try:
            response = requests.request(
                method, block["url"], headers={"Authorization": auth},
                json={"status": STATUS_DELIVERED, "commerceWaybillIds": list(orders.values())},
                timeout=30, allow_redirects=False,
            )
            body = response.json() if 200 <= response.status_code < 300 else None
        except (requests.RequestException, ValueError):
            raise ValueError(_UNKNOWN) from None
        code = str(body.get("code")) if isinstance(body, dict) else ""
        if response.status_code in (401, 403) or code in ("401", "403"):
            raise ValueError("DPS 授权失效，请更新授权")
        if code not in ("200", "0") or body.get("success") is False or body.get("data") is False:
            raise ValueError(_UNKNOWN)
        try:
            repo.mark_dps_delivered(orders)
        except (sqlite3.Error, ValueError):
            raise ValueError("DPS 已确认签收，本地回写失败，请更新所选运单，勿重复提交") from None
        if before is not None:
            try:
                cleanup = _cleanup_signed_route(config_path, signed_route, before, started)
            except Exception:
                # 已签收，后续读取或删除失败均不得重试签收。
                cleanup = None
    finally:
        _sign_lock.release()

    def verify_cleanup(nodes):
        final, manual = _route_snapshot(nodes, signed_route)
        if cleanup in final or not before[1] <= manual:
            raise ValueError("DPS 路由变更尚未确认")

    # 签收已经提交成功，路由读取失败不能让客户端重试签收。
    count = len(orders)
    refreshed = 0
    try:
        if shipment_nos and all(sn and sn.strip() for sn in shipment_nos):
            checks = {"validate_nodes": verify_cleanup} if cleanup else {}
            result = sync_route_status_by_waybill_ids(repo, config_path, shipment_nos, **checks)
            refreshed = result["updated"] + result["unchanged"]
    except Exception:
        logging.getLogger(__name__).exception("DPS 已签收，内部路由刷新未完成")
    response_data = {"count": count, "routesRefreshed": refreshed}
    if signed_route is not None:
        response_data["autoRouteCleanup"] = "deleted" if cleanup and refreshed else "unverified"
    return response_data
