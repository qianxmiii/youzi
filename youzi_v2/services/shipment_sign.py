"""仅将转运中的 DPS 订单改为已签收，不推断签收时间。"""
import sqlite3
from threading import Lock

import requests

from ..db.shipment_order_status import STATUS_IN_TRANSIT, LEGACY_IN_TRANSIT, STATUS_DELIVERED
from .shipment_query_config import load_config_json, resolve_dps_authorization

_sign_lock = Lock()
_UNKNOWN = "签收结果未确认，请先在 DPS 核对，勿重复提交"


def sign_orders(repo, config_path, ids):
    if not _sign_lock.acquire(blocking=False):
        raise ValueError("正在处理签收，请等待完成后刷新列表")
    try:
        orders = {}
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
        return {"count": len(orders)}
    finally:
        _sign_lock.release()
