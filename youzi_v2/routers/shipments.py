import json
import re

from fastapi import APIRouter, Header
from pydantic import BaseModel, Field

from ..context import *
from ..db.app_settings_table import get_setting, set_setting
from .shipment_list_query import ShipmentListFilters
from ..schemas.delivery_window import DeliveryWindowIn
from ..schemas.shipments import ShipmentExportTemplateIn, ShipmentRouteAddIn, ShipmentRoutePresetsIn, ShipmentSignIn
from ..services import shipment_export_templates
from ..services.shipment_dps_sync import create_missing_shipments
from ..services.shipment_excel import read_shipment_export_preview, shipment_export_fields, shipment_export_formats
from ..services.delivery_window import calculate_delivery_window
from ..db.delivery_windows_table import load_window, save_window
from ..db.datetime_util import now_str
from ..services.delivery_window_history import load_delivery_history
from typing import Literal

router = APIRouter()


def _batch_create_nos(body: ShipmentDpsSyncByOrderRequest, limit: int) -> list[str]:
    nos = list(dict.fromkeys(no.strip().upper() for no in body.shipment_nos))
    if not 1 <= len(nos) <= limit or any(not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{0,63}", no) for no in nos):
        raise HTTPException(400, f"请检查运单号格式，每批最多 {limit} 票")
    return nos


@router.post("/api/v1/shipments/batch-create-preview")
def batch_create_preview(body: ShipmentDpsSyncByOrderRequest):
    return sorted(shipments_repo.existing_shipment_nos(_batch_create_nos(body, 200)))


@router.post("/api/v1/shipments/batch-create")
def batch_create_shipments(body: ShipmentDpsSyncByOrderRequest):
    nos = _batch_create_nos(body, 50)
    try:
        return create_missing_shipments(shipments_repo, LOGISTICS_CONFIG_PATH, nos)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(400, "DPS 查询失败，请检查配置与登录状态后重试") from exc


class MarkRenameRule(BaseModel):
    name: str = Field(min_length=1, max_length=48)
    fields: list[str]
    separator: Literal["-", "_", " "]
    folder: str
    countryLang: Literal["en", "zh"]


class MarkRenameRules(BaseModel):
    revision: int
    rules: list[MarkRenameRule]


_MARK_RULES_KEY = "shipments.mark_rename.rules"


def _read_mark_rules(conn):
    raw = get_setting(conn, _MARK_RULES_KEY)
    return json.loads(raw) if raw else {"revision": 0, "rules": []}


@router.get("/api/v1/shipments/mark-rename-rules")
def mark_rename_rules():
    db = shipments_repo._database
    with db.lock:
        return _read_mark_rules(db.conn)


@router.put("/api/v1/shipments/mark-rename-rules")
def save_mark_rename_rules(body: MarkRenameRules):
    from ..services.mark_rename import normalize_mark_rename_fields, normalize_mark_rename_folder
    names = set()
    for rule in body.rules:
        rule.name = rule.name.strip()
        if not rule.name or rule.name in names:
            raise HTTPException(400, "规则名称不能为空或重复")
        names.add(rule.name)
        try:
            rule.fields = normalize_mark_rename_fields(rule.fields)
            rule.folder = normalize_mark_rename_folder(rule.folder) or ""
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    db = shipments_repo._database
    with db.lock, db.conn:
        if body.revision != _read_mark_rules(db.conn)["revision"]:
            raise HTTPException(409, "规则已变化，请重新打开后再保存")
        body.revision += 1
        set_setting(db.conn, _MARK_RULES_KEY, body.model_dump_json())
    return body


@router.post('/api/v1/shipments/sign')
def shipment_sign(body: ShipmentSignIn):
    from ..services.shipment_sign import sign_orders
    try:
        return sign_orders(shipments_repo, LOGISTICS_CONFIG_PATH, body.ids, signed_route=body.signedRoute)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get('/api/v1/shipment-routes/options')
def shipment_route_add_options():
    from ..services.shipment_route_add import route_options, route_presets
    statuses = route_options(shipments_repo)
    return {'statuses': statuses, 'presets': route_presets(shipments_repo, LOGISTICS_CONFIG_PATH)}


@router.put('/api/v1/shipment-routes/presets')
def shipment_route_save_presets(body: ShipmentRoutePresetsIn):
    from ..services.shipment_route_add import save_route_presets
    try:
        presets = save_route_presets(shipments_repo, LOGISTICS_CONFIG_PATH,
                                     [item.model_dump() for item in body.presets])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {'presets': presets}


@router.post('/api/v1/shipment-routes')
def shipment_route_add(body: ShipmentRouteAddIn):
    from ..services.shipment_route_add import add_routes
    try:
        return add_routes(shipments_repo, LOGISTICS_CONFIG_PATH, body.ids, body.nodeTime,
                          body.estimatedDeliveryDate, body.nodeDesc, body.status)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

class ExpressFillPreviewIn(BaseModel):
    text: str = Field(min_length=1, max_length=10000)


@router.post("/api/v1/shipment-routes/express-fill-preview")
def express_fill_preview(body: ExpressFillPreviewIn):
    from ..services.tracking_number_route import preview_fills
    try:
        return preview_fills(shipments_repo, body.text)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


class MissingExpressNumberIn(BaseModel):
    shipmentNo: str | None = None
    trackingNumber: str = Field(min_length=5, max_length=80)


@router.post("/api/v1/shipments/{item_id}/fill-express-number")
def fill_express_number(item_id: str, body: MissingExpressNumberIn):
    from ..services.tracking_number_route import parse_express_number
    try:
        number, express = parse_express_number(body.trackingNumber)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    with shipments_repo._database.lock:
        row = shipments_repo.get_by_id(item_id)
        if body.shipmentNo is not None and (not row or row["shipmentNo"] != body.shipmentNo):
            raise HTTPException(409, "运单号已变化，请重新核对")
        if not row or not row.get("missingExpressNumber") or not shipments_repo.set_tracking_number_if_empty(
            row["shipmentNo"], number, express_code=express
        ):
            raise HTTPException(409, "运单状态或转单号已变化，请刷新后核对")
    return {"updated": True}


class TrackingRoutePreview(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=50)


class TrackingRoutePublish(BaseModel):
    previewText: str | None = Field(None, min_length=1, max_length=2000)
    id: str
    shipmentNo: str
    text: str = Field(min_length=1, max_length=2000)
    nodeTime: str | None = None


@router.post("/api/v1/shipment-routes/tracking-preview")
def tracking_route_preview(body: TrackingRoutePreview):
    from ..services.tracking_number_route import preview
    rows = [shipments_repo.get_by_id(i) for i in dict.fromkeys(body.ids)]
    if not all(rows):
        raise HTTPException(400, "部分运单已不存在，请刷新列表")
    return [preview(shipments_repo._database, row) for row in rows]


@router.post("/api/v1/shipment-routes/tracking-publish")
def tracking_route_publish(body: TrackingRoutePublish):
    from ..services.tracking_number_route import publish
    try:
        return publish(shipments_repo, LOGISTICS_CONFIG_PATH, body.id, body.shipmentNo, body.text, body.nodeTime, body.previewText)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


_SHIPMENT_EXPORT_MAX = 10_000
_SHIPMENT_PRODUCT_EXPORT_MAX = 100
_SHIPMENT_EXPORT_PREVIEW_ROWS = 5


def _delivery_window(shipment_id: str, preferences: dict | None = None):
    with shipments_repo._database.lock:
        shipment = shipments_repo.get_by_id(shipment_id)
        if shipment is None:
            raise HTTPException(status_code=404, detail="运单不存在")
        rules = channel_sla_rules_repo.list_by_channel(shipment.get('channelCode') or '')
        stored = load_window(shipments_repo._conn, shipment_id)
        return calculate_delivery_window(shipment, rules, stored if preferences is None else preferences)


@router.get('/api/v1/shipments/{shipment_id}/delivery-window')
def get_delivery_window(shipment_id: str):
    return _delivery_window(shipment_id)


@router.get('/api/v1/shipments/{shipment_id}/delivery-window/history')
def get_delivery_window_history(shipment_id: str, mode: Literal['auto', 'range', 'amazon'] = 'auto'):
    with shipments_repo._database.lock:
        shipment = shipments_repo.get_by_id(shipment_id)
        if shipment is None:
            raise HTTPException(status_code=404, detail='运单不存在')
        return load_delivery_history(shipments_repo._conn, shipment, mode=mode)


@router.post('/api/v1/shipments/{shipment_id}/delivery-window/preview')
def preview_delivery_window(shipment_id: str, body: DeliveryWindowIn):
    return _delivery_window(shipment_id, body.model_dump(mode='json'))


@router.put('/api/v1/shipments/{shipment_id}/delivery-window')
def update_delivery_window(shipment_id: str, body: DeliveryWindowIn):
    preferences = body.model_dump(mode='json')
    preferences['updated_time'] = now_str()
    with shipments_repo._database.lock:
        result = _delivery_window(shipment_id, preferences)
        if preferences['manual_start'] and result['mode'] == 'amazon' and result['source'] == 'unavailable':
            raise HTTPException(status_code=422, detail=result['reason'])
        save_window(shipments_repo._conn, shipment_id, preferences)
        shipments_repo._conn.commit()
    return result

@router.get("/api/v1/shipments/filter-options")
def list_shipment_filter_options():
    return shipments_repo.list_filter_options()

@router.get("/api/v1/shipments/tracking-freshness-stats", response_model=TrackingFreshnessStats)
def get_shipment_tracking_freshness_stats():
    """全库轨迹新鲜度：内部/承运商分别统计今日、三日内（含今日）、更早、无。"""
    from ..services.tracking_number_route import pending_ids
    return TrackingFreshnessStats(pendingTrackingRoute=len(pending_ids(shipments_repo._database)),
                                  **shipments_repo.tracking_freshness_stats())

@router.post("/api/v1/shipments/exceptions/open")
def open_shipment_exceptions(payload: ShipmentExceptionOpenIn):
    """批量标记异常（写入事件表并更新 exception_code）。"""
    nos = [n.strip() for n in payload.shipment_nos if n and n.strip()]
    if len(nos) > 200:
        raise HTTPException(status_code=400, detail="单次最多 200 个运单号")
    try:
        return shipment_exceptions_repo.open_for_shipment_nos(
            nos,
            payload.exception_code,
            note=payload.note,
            opened_time=payload.opened_time,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.post("/api/v1/shipments/exceptions/close")
def close_shipment_exceptions(payload: ShipmentExceptionCloseIn):
    """批量解除当前异常。"""
    nos = [n.strip() for n in payload.shipment_nos if n and n.strip()]
    if len(nos) > 200:
        raise HTTPException(status_code=400, detail="单次最多 200 个运单号")
    try:
        result = shipment_exceptions_repo.close_for_shipment_nos(
            nos,
            note=payload.note,
            closed_time=payload.closed_time,
        )
        for sn in nos:
            shipment_exception_followup_repo.resolve_all_pending_for_shipment(sn)
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/v1/shipments")
def list_shipments(
    filters: ShipmentListFilters,
    limit: int = 100,
    offset: int = 0,
):
    shipment_nos = filters.get("shipment_nos")
    if shipment_nos:
        cleaned = [n.strip() for n in shipment_nos if n and n.strip()]
        if len(cleaned) > 200:
            raise HTTPException(status_code=400, detail="单次最多查询 200 个单号")
        filters = {**filters, "shipment_nos": cleaned}
    try:
        result = shipments_repo.list_rows(**filters, limit=limit, offset=offset)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    from ..services.tracking_number_route import preview
    for row in result["items"]:
        if row.get("trackingNumber") and row.get("statusCode") in ("2", "IN_TRANSIT"):
            row["trackingRouteState"] = preview(shipments_repo._database, row)["status"]
    _apply_vip_flags(result.get("items") or [])
    return result

@router.post("/api/v1/shipments/{item_id}/subscribe")
def subscribe_shipment(item_id: str):
    try:
        return shipment_subscriptions_repo.subscribe(item_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="运单不存在")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.delete("/api/v1/shipments/{item_id}/subscribe")
def unsubscribe_shipment(item_id: str):
    shipment_subscriptions_repo.unsubscribe(item_id)
    return {"subscribed": False}

@router.get("/api/v1/shipment-subscriptions/notifications")
def list_shipment_subscription_notifications(limit: int = 20):
    """未读运单轨迹订阅通知（顶栏铃铛）。"""
    lim = max(1, min(limit, 200))
    return {
        "items": shipment_subscriptions_repo.list_unread_notifications(limit=lim),
        "unreadCount": shipment_subscriptions_repo.count_unread_notifications(),
    }

@router.post("/api/v1/shipment-subscriptions/notifications/read-batch")
def mark_shipment_subscription_notifications_read(body: ShipmentBatchIdsIn):
    return {"count": shipment_subscriptions_repo.mark_notifications_read(body.ids)}


@router.post("/api/v1/shipment-subscriptions/notifications/read-all")
def mark_all_shipment_subscription_notifications_read():
    count = shipment_subscriptions_repo.mark_all_notifications_read()
    return {"count": count}

@router.post(
    "/api/v1/shipments/batch-subscribe",
    response_model=ShipmentSubscribeBatchResult,
)
def batch_subscribe_shipments(body: ShipmentBatchIdsIn):
    """批量订阅运单轨迹更新通知（内部/承运商最新轨迹变更时提醒）。"""
    return shipment_subscriptions_repo.subscribe_many(body.ids)

@router.post(
    "/api/v1/shipments/batch-unsubscribe",
    response_model=ShipmentUnsubscribeBatchResult,
)
def batch_unsubscribe_shipments(body: ShipmentBatchIdsIn):
    """批量取消运单轨迹订阅。"""
    return shipment_subscriptions_repo.unsubscribe_many(body.ids)

@router.get("/api/v1/shipments/export-templates")
def list_shipment_export_templates():
    return {
        "fields": [
            {"field": field, "label": label, "formats": shipment_export_formats(field)}
            for field, label in shipment_export_fields().items()
        ],
        "templates": shipment_export_templates.list_templates(_database),
        "channels": shipment_export_templates.list_channel_options(_database),
    }


@router.post("/api/v1/shipments/export-templates")
def save_shipment_export_template(body: ShipmentExportTemplateIn):
    try:
        return shipment_export_templates.save_template(
            _database, body.name, [column.model_dump() for column in body.columns], body.id,
            channel_mappings=None if body.channelMappings is None else [row.model_dump() for row in body.channelMappings],
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="导出模板不存在，请重新选择") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/v1/shipments/export")
def export_shipments_excel(
    filters: ShipmentListFilters,
    limit: int = Query(_SHIPMENT_EXPORT_MAX, le=_SHIPMENT_EXPORT_MAX),
    offset: int = 0,
    templateId: str | None = None,
    allowUnmappedChannels: bool = False,
    preview: bool = False,
):
    """按当前筛选条件及所选模板导出运单。"""
    columns = None
    template_name = "标准模板"
    channel_mapping = {}
    if templateId:
        try:
            template = shipment_export_templates.get_template(_database, templateId)
        except KeyError:
            raise HTTPException(status_code=404, detail="导出模板不存在，请重新选择") from None
        columns = template["columns"]
        template_name = template["name"]
        if any(column["field"] == "channel_code" for column in columns):
            channel_mapping = {row["channelCode"]: row["value"] for row in template.get("channelMappings", [])}
    shipment_nos = filters.get("shipment_nos")
    if shipment_nos:
        cleaned = [n.strip() for n in shipment_nos if n and n.strip()]
        if len(cleaned) > 200:
            raise HTTPException(status_code=400, detail="单次最多查询 200 个单号")
        filters = {**filters, "shipment_nos": cleaned}
    try:
        result = shipments_repo.list_rows(**filters, limit=limit, offset=offset)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    total = int(result.get("total") or 0)
    if total > _SHIPMENT_EXPORT_MAX:
        raise HTTPException(
            status_code=400,
            detail=(
                f"当前筛选共 {total} 条，超过导出上限 {_SHIPMENT_EXPORT_MAX}，请缩小筛选范围"
            ),
        )
    items = result.get("items") or []
    unmapped = shipment_export_templates.unmapped_channels(items, channel_mapping) if channel_mapping else []
    if unmapped and not (preview or allowUnmappedChannels):
        raise HTTPException(status_code=409, detail={"code": "unmapped_export_channels", "channels": unmapped})
    export_items = items[:_SHIPMENT_EXPORT_PREVIEW_ROWS] if preview else items
    country_rows = None
    if columns and any(column.get("format") in ("country_name", "country_code") for column in columns):
        country_rows = code_tables_repo.list_rows("country_codes", limit=500)["items"]
    product_names = None
    block_reason = None
    if columns and any(column["field"] == "product_name" for column in columns):
        from ..services.dps_order_product import query_export_product_names

        waybill_ids = list(dict.fromkeys(
            waybill_id for item in items if (waybill_id := str(item.get("waybillId") or "").strip())
        ))
        if len(waybill_ids) > _SHIPMENT_PRODUCT_EXPORT_MAX:
            block_reason = f"含产品明细的模板每次最多查询 {_SHIPMENT_PRODUCT_EXPORT_MAX} 票，请缩小筛选范围"
            if not preview:
                raise HTTPException(status_code=400, detail=block_reason)
        if preview:
            waybill_ids = list(dict.fromkeys(
                waybill_id for item in export_items if (waybill_id := str(item.get("waybillId") or "").strip())
            ))
        try:
            product_names = query_export_product_names(LOGISTICS_CONFIG_PATH, waybill_ids)
        except ValueError:
            raise HTTPException(status_code=502, detail="读取 DPS 产品明细失败，请稍后重试") from None
    data = build_export_excel_bytes(
        export_items, columns=columns, channel_mapping=channel_mapping, country_rows=country_rows, product_names=product_names,
    )
    if preview:
        customers = {str(item.get("customer") or "").strip() for item in items}
        return {
            **read_shipment_export_preview(data),
            "templateName": template_name,
            "total": total,
            "customer": filters.get("customer") or (next(iter(customers)) if len(customers) == 1 else None),
            "unmappedChannels": unmapped,
            "blockReason": block_reason,
        }
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"运单导出_{ts}.xlsx"
    encoded = quote(filename)
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"},
    )

@router.get("/api/v1/shipments/{item_id}/exception-events")
def list_shipment_exception_events(item_id: str, limit: int = 50, offset: int = 0):
    """运单异常事件历史（含已关闭记录的持续时间）。"""
    row = shipments_repo.get_by_id(item_id)
    if row is None:
        raise HTTPException(status_code=404, detail="运单不存在")
    return shipment_exceptions_repo.list_by_shipment_no(
        row["shipmentNo"],
        limit=limit,
        offset=offset,
    )


@router.get("/api/v1/shipment-exception-followups/notifications")
def list_exception_followup_notifications(
    limit: int = 20,
    scope: str = Query("todo", pattern="^(todo)$"),
):
    """顶栏待办：标记异常运单的跟进提醒。"""
    lim = max(1, min(limit, 50))
    return {
        "items": shipment_exception_followup_repo.list_pending_notifications(limit=lim),
        "pendingCount": shipment_exception_followup_repo.count_pending(),
    }


@router.post("/api/v1/shipment-exception-followups/notifications/{notification_id}/read")
def mark_exception_followup_notification_read(notification_id: str):
    if not shipment_exception_followup_repo.mark_read(notification_id):
        raise HTTPException(status_code=404, detail="通知不存在或已读")
    return {"ok": True}


@router.post("/api/v1/shipment-exception-followups/notifications/{notification_id}/resolve")
def resolve_exception_followup_notification(notification_id: str):
    if not shipment_exception_followup_repo.mark_resolved(notification_id):
        raise HTTPException(status_code=404, detail="通知不存在或已处理")
    return {"ok": True}


@router.post("/api/v1/shipment-exception-followups/evaluate")
def evaluate_exception_followup_reminders():
    """手动触发异常跟进扫描（忽略 24 小时间隔）。"""
    return scan_exception_followup_reminders(
        shipment_exception_followup_repo,
        force=True,
        trigger="manual",
    )

@router.get("/api/v1/shipments/{item_id}/operations")
def shipment_operations_api(item_id: str):
    from ..db.task_history import shipment_operations
    row = shipments_repo.get_by_id(item_id)
    if row is None:
        raise HTTPException(status_code=404, detail="运单不存在")
    return {"items": shipment_operations(shipments_repo._database, item_id, row["shipmentNo"])}


@router.get("/api/v1/shipments/{item_id}/tracking-milestones")
def list_shipment_tracking_milestones(item_id: str):
    from ..services.bills_of_lading import get_shipment_milestones

    milestones = get_shipment_milestones(shipments_repo._database, item_id)
    if milestones is None:
        raise HTTPException(status_code=404, detail="运单不存在")
    return milestones


@router.get("/api/v1/shipments/{item_id}/tracking-logs")
def list_shipment_internal_tracking_logs(item_id: str, limit: int = 20, offset: int = 0):
    """查询 DPS 内部路由。"""
    row = shipments_repo.get_by_id(item_id)
    if row is None:
        raise HTTPException(status_code=404, detail="运单不存在")
    return internal_tracking_repo.list_by_shipment_no(
        row["shipmentNo"],
        limit=limit,
        offset=offset,
    )

@router.get("/api/v1/shipments/{item_id}/carrier-tracking-logs")
def list_shipment_carrier_tracking_logs(item_id: str, limit: int = 20, offset: int = 0):
    row = shipments_repo.get_by_id(item_id)
    if row is None:
        raise HTTPException(status_code=404, detail="运单不存在")
    return carrier_tracking_repo.list_by_shipment_no(
        row["shipmentNo"],
        limit=limit,
        offset=offset,
    )


@router.delete("/api/v1/shipments/{item_id}/tracking-logs/{log_id}")
def delete_shipment_internal_tracking_log(item_id: str, log_id: str):
    from ..services.shipment_route_delete import delete_route
    from ..services.sync_coordination import DpsAuthorizationExpired

    try:
        return delete_route(shipments_repo, internal_tracking_repo, LOGISTICS_CONFIG_PATH, item_id, log_id)
    except DpsAuthorizationExpired as exc:
        raise HTTPException(401, str(exc)) from exc
    except (ValueError, TypeError, FileNotFoundError) as exc:
        raise HTTPException(503, str(exc)) from exc


@router.get("/api/v1/shipments/{item_id}/tracking-time-candidates")
def list_shipment_tracking_time_candidates(item_id: str):
    """运单轨迹时间候选（含审批状态）。"""
    row = shipments_repo.get_by_id(item_id)
    if row is None:
        raise HTTPException(status_code=404, detail="运单不存在")
    items = tracking_time_candidates_repo.list_for_shipment(item_id)
    return {"items": items}


@router.post("/api/v1/shipments/recalculate-tracking-times")
def recalculate_all_shipment_tracking_times():
    """对有内部轨迹的运单批量重算时间候选并回写正式字段。"""
    from ..services.tracking_time_writeback import recalculate_all_with_internal_tracks

    return recalculate_all_with_internal_tracks(shipments_repo._database)


@router.post("/api/v1/shipments/{item_id}/recalculate-tracking-times")
def recalculate_shipment_tracking_times(item_id: str):
    """根据内部轨迹重算时间候选并回写正式字段。"""
    row = shipments_repo.get_by_id(item_id)
    if row is None:
        raise HTTPException(status_code=404, detail="运单不存在")
    from ..services.tracking_time_writeback import recalculate_for_shipment

    return recalculate_for_shipment(shipments_repo._database, shipment_id=item_id)


@router.get("/api/v1/shipment-tracking-time-candidates/pending")
def list_pending_tracking_time_reviews(
    shipment_no: str | None = Query(None, alias="shipmentNo"),
    limit: int = 50,
    offset: int = 0,
    carrier_code: str | None = Query(None, alias="carrierCode"),
    date_direction: Literal["earlier", "same", "later"] | None = Query(None, alias="dateDirection"),
    min_difference_days: int | None = Query(None, alias="minDifferenceDays", ge=0),
    max_difference_days: int | None = Query(None, alias="maxDifferenceDays", ge=0),
):
    """待审批的签收时间候选列表（分页）。"""
    if min_difference_days is not None and max_difference_days is not None and min_difference_days > max_difference_days:
        raise HTTPException(status_code=400, detail="最少相差天数不能大于最多相差天数")
    return tracking_time_candidates_repo.list_pending_reviews(
        shipment_no=shipment_no,
        limit=limit,
        offset=offset,
        carrier_code=carrier_code,
        date_direction=date_direction,
        min_difference_days=min_difference_days,
        max_difference_days=max_difference_days,
    )


@router.post("/api/v1/shipment-tracking-time-candidates/recalculate-carrier-deliveries")
def recalculate_pending_carrier_deliveries_route():
    from ..services.tracking_time_writeback import recalculate_pending_carrier_deliveries

    return recalculate_pending_carrier_deliveries(shipments_repo._database)


@router.post("/api/v1/shipment-tracking-time-candidates/batch-review")
def review_tracking_time_candidates_batch(body: TrackingTimeBatchReviewIn):
    """批量审批签收时间。手动填写仍走单条接口。"""
    from ..services.tracking_time_writeback import approve_signed_time_candidate

    action = body.action.strip().lower()
    if action not in {"use_expected_delivery", "approve", "use_signed_track", "reject"}:
        raise HTTPException(status_code=400, detail="批量仅支持采用推荐、签收节点或保留当前签收")
    ids = [item.strip() for item in body.ids if item and item.strip()]
    if not ids:
        raise HTTPException(status_code=400, detail="请选择待审批记录")
    ok = 0
    errors: list[str] = []
    for candidate_id in ids:
        try:
            approve_signed_time_candidate(
                shipments_repo._database,
                candidate_id,
                action=action,
            )
            ok += 1
        except KeyError:
            errors.append("记录不存在或已处理")
        except ValueError as exc:
            errors.append(str(exc))
    return {"ok": ok, "failed": len(ids) - ok, "errors": errors[:8]}


@router.post("/api/v1/shipment-tracking-time-candidates/{candidate_id}/review")
def review_tracking_time_candidate(candidate_id: str, body: TrackingTimeReviewIn):
    from ..services.tracking_time_writeback import approve_signed_time_candidate

    try:
        return approve_signed_time_candidate(
            shipments_repo._database,
            candidate_id,
            action=body.action.strip().lower(),
            manual_value=body.manual_value,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="候选不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/v1/shipments/tracking-sync/daily-stats")
def get_tracking_sync_daily_stats(source: str = Query("carrier")):
    src = source.strip().lower()
    if src not in ("internal", "carrier"):
        raise HTTPException(status_code=400, detail="source 须为 internal 或 carrier")
    return TrackingSyncDailyStats(**tracking_jobs_repo.today_stats(src))

@router.post("/api/v1/shipments/check-order-product-ctns")
def check_order_product_ctns(body: ShipmentBatchIdsIn):
    """核对勾选运单的产品箱数合计与运单件数。单次最多 50 票。"""
    from ..services.dps_order_product import MAX_PRODUCT_CTNS_CHECK, check_shipment_product_ctns

    if len(body.ids) > MAX_PRODUCT_CTNS_CHECK:
        raise HTTPException(
            status_code=400,
            detail=f"单次最多核对 {MAX_PRODUCT_CTNS_CHECK} 票",
        )
    try:
        return check_shipment_product_ctns(shipments_repo, LOGISTICS_CONFIG_PATH, body.ids)
    except ValueError as exc:
        detail = str(exc)
        if "dps_getOrderProduct" in detail or "dps_authorization" in detail:
            detail = f"{detail}。请在 config/config.json 配置 dps_getOrderProduct。"
        raise HTTPException(status_code=400, detail=detail) from exc


@router.get("/api/v1/shipments/{item_id}")
def get_shipment(item_id: str):
    row = shipments_repo.get_by_id(item_id)
    if row is None:
        raise HTTPException(status_code=404, detail="运单不存在")
    from ..services.carrier_pod import pod_vendors

    _apply_vip_flags([row])
    row["podSupported"] = bool(pod_vendors(shipments_repo._database, LOGISTICS_CONFIG_PATH, row))
    return row


def _shipment_pod(item_id: str, *, check_only: bool):
    from ..services.carrier_pod import fetch_pod, pod_route_eligible, pod_vendors

    row = shipments_repo.get_by_id(item_id)
    if not row:
        raise HTTPException(404, "运单不存在")
    if not pod_route_eligible(row.get("routeStatus")):
        raise HTTPException(400, "仅卡派已约仓或轨迹签收时可查询 POD")
    vendors = pod_vendors(shipments_repo._database, LOGISTICS_CONFIG_PATH, row)
    try:
        data = fetch_pod(row["shipmentNo"], vendors, check_only=check_only)
    except HTTPException as exc:
        status = "unsupported" if not vendors else "missing" if exc.status_code == 404 else "failed"
        shipments_repo.record_pod_status(row["shipmentNo"], row.get("carrierCode"), status)
        if check_only and exc.status_code == 404:
            return {"podStatus": status}
        raise
    shipments_repo.record_pod_status(row["shipmentNo"], row.get("carrierCode"), "available")
    return {"podStatus": "available"} if check_only else data


@router.post("/api/v1/shipments/{item_id}/pod/check")
def check_shipment_pod(item_id: str):
    return _shipment_pod(item_id, check_only=True)


@router.get("/api/v1/shipments/{item_id}/pod")
def download_shipment_pod(item_id: str):
    from fastapi import Response

    data = _shipment_pod(item_id, check_only=False)
    return Response(data, media_type="application/pdf", headers={
        "Content-Disposition": "attachment", "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
    })


@router.get("/api/v1/shipments/{item_id}/order-products")
def get_shipment_order_products(item_id: str):
    """按本地 waybillId 调 config.dps_getOrderProduct，只返回中文品名、英文品名、箱数。"""
    from ..services.dps_order_product import query_order_products

    row = shipments_repo.get_by_id(item_id)
    if row is None:
        raise HTTPException(status_code=404, detail="运单不存在")
    waybill_id = str(row.get("waybillId") or "").strip()
    if not waybill_id:
        raise HTTPException(status_code=400, detail="无 DPS 运单 ID，请先更新运单")
    try:
        return query_order_products(LOGISTICS_CONFIG_PATH, waybill_id)
    except ValueError as exc:
        detail = str(exc)
        if "dps_getOrderProduct" in detail or "dps_authorization" in detail:
            detail = f"{detail}。请在 config/config.json 配置 dps_getOrderProduct。"
        raise HTTPException(status_code=400, detail=detail) from exc

@router.post("/api/v1/shipments")
def create_shipment(payload: ShipmentRecordIn):
    try:
        return shipments_repo.insert_row(payload.model_dump(by_alias=False))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=409, detail="运单号已存在") from exc

@router.get("/api/v1/shipments/{item_id}/amz-push-preview")
def preview_shipment_amz_push(item_id: str, destPort: str | None = None):
    row = shipments_repo.get_by_id(item_id)
    if row is None:
        raise HTTPException(status_code=404, detail="运单不存在")
    from ..services.dps_update_amz import preview_amz_push

    if destPort is not None:
        row = {**row, "amzPushDestPort": destPort}
    return preview_amz_push(shipments_repo._database, row, selected_dest_port=destPort)


@router.put("/api/v1/shipments/{item_id}")
def update_shipment(item_id: str, payload: ShipmentUpdateIn):
    try:
        data = payload.to_payload()
        row = shipments_repo.update_row(item_id, data, edit_action="编辑运单")
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="运单不存在") from exc
    if "delivered_time" in data and (data.get("delivered_time") or "").strip():
        from ..services.shipment_sla_scan import maybe_resolve_alerts_after_delivery

        maybe_resolve_alerts_after_delivery(
            shipments_repo._database,
            item_id,
            shipment_no=row.get("shipmentNo"),
        )
    if payload.push_amz_update:
        from ..services.dps_update_amz import push_amz_update

        fresh = shipments_repo.get_by_id(item_id) or row
        row = {**fresh, "amzPush": push_amz_update(
            shipments_repo._database,
            shipments_repo,
            LOGISTICS_CONFIG_PATH,
            fresh,
        )}
        from ..services.dps_update_amz import record_amz_push_result
        record_amz_push_result(shipments_repo._database, fresh, row["amzPush"])
        refreshed = shipments_repo.get_by_id(item_id)
        if refreshed is not None:
            row = {**refreshed, "amzPush": row["amzPush"]}
    return row


@router.post("/api/v1/shipment-remarks")
def update_shipment_remarks_api(
    body: ShipmentRemarkUpdateIn,
    task_id: str = Header(default="", alias="X-Youzi-Task-Id"),
):
    """覆盖或追加 DPS 内部备注。"""
    del task_id  # 任务生命周期由中间件记录；不持久化备注正文。
    from ..services.shipment_remarks import update_shipment_remarks

    try:
        return update_shipment_remarks(
            shipments_repo,
            LOGISTICS_CONFIG_PATH,
            body.ids,
            body.remark,
            mode=body.mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

@router.delete("/api/v1/shipments/{item_id}")
def delete_shipment(item_id: str):
    row = shipments_repo.get_by_id(item_id)
    if row is None:
        raise HTTPException(status_code=404, detail="运单不存在")
    internal_tracking_repo.delete_by_shipment_no(row["shipmentNo"])
    carrier_tracking_repo.delete_by_shipment_no(row["shipmentNo"])
    shipments_repo.delete_row(item_id)
    return {"deleted": True}

@router.post("/api/v1/shipments/batch-delete", response_model=ShipmentBatchResult)
def batch_delete_shipments(body: ShipmentBatchIdsIn):
    """批量删除运单（含内部/承运商轨迹）；单次最多 200 条。"""
    ids = [i.strip() for i in body.ids if i and i.strip()]
    if not ids:
        raise HTTPException(status_code=400, detail="ids 不能为空")
    deleted = 0
    skipped: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []
    for item_id in ids:
        row = shipments_repo.get_by_id(item_id)
        if row is None:
            skipped.append({"id": item_id, "shipmentNo": "", "message": "运单不存在"})
            continue
        sn = row["shipmentNo"]
        try:
            internal_tracking_repo.delete_by_shipment_no(sn)
            carrier_tracking_repo.delete_by_shipment_no(sn)
            if shipments_repo.delete_row(item_id):
                deleted += 1
            else:
                errors.append({"id": item_id, "shipmentNo": sn, "message": "删除失败"})
        except Exception as exc:
            errors.append({"id": item_id, "shipmentNo": sn, "message": str(exc)})
    return ShipmentBatchResult(
        total=len(ids),
        deleted=deleted,
        skipped=skipped,
        errors=errors,
    )

@router.patch("/api/v1/shipments/batch-update", response_model=ShipmentBatchResult)
def batch_update_shipments(body: ShipmentBatchUpdateIn):
    """批量修改运单字段（运单号不可改）；仅更新 updates 中提供的字段。"""
    ids = [i.strip() for i in body.ids if i and i.strip()]
    if not ids:
        raise HTTPException(status_code=400, detail="ids 不能为空")
    payload = body.updates.to_payload()
    if not payload:
        raise HTTPException(status_code=400, detail="请至少填写一项要修改的字段")
    updated = 0
    skipped: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []
    for item_id in ids:
        row = shipments_repo.get_by_id(item_id)
        if row is None:
            skipped.append({"id": item_id, "shipmentNo": "", "message": "运单不存在"})
            continue
        try:
            updated_row = shipments_repo.update_row(item_id, payload, edit_action="批量修改")
            updated += 1
            if "delivered_time" in payload and (payload.get("delivered_time") or "").strip():
                from ..services.shipment_sla_scan import maybe_resolve_alerts_after_delivery

                maybe_resolve_alerts_after_delivery(
                    shipments_repo._database,
                    item_id,
                    shipment_no=updated_row.get("shipmentNo"),
                )
        except KeyError:
            skipped.append(
                {
                    "id": item_id,
                    "shipmentNo": row.get("shipmentNo", ""),
                    "message": "运单不存在",
                }
            )
        except ValueError as exc:
            errors.append(
                {
                    "id": item_id,
                    "shipmentNo": row.get("shipmentNo", ""),
                    "message": str(exc),
                }
            )
    return ShipmentBatchResult(
        total=len(ids),
        updated=updated,
        skipped=skipped,
        errors=errors,
    )

@router.post("/api/v1/shipments/sync-tracking", response_model=TrackingSyncResult)
def sync_shipments_internal_tracking(body: TrackingSyncRequest | None = Body(None)):
    """
    从物流接口同步运单大状态，不写入轨迹或修改内部路由。
    """
    shipment_nos: list[str] | None = None
    after_route_add = bool(body and body.after_route_add)
    if body and body.shipment_nos:
        shipment_nos = [n.strip() for n in body.shipment_nos if n and n.strip()]
        if not shipment_nos:
            raise HTTPException(status_code=400, detail="运单号列表不能为空")
    if after_route_add and not shipment_nos:
        raise HTTPException(status_code=400, detail="新增路由后的轨迹更新必须指定运单号")
    try:
        return sync_all_tracking(
            shipments_repo,
            internal_tracking_repo,
            LOGISTICS_CONFIG_PATH,
            shipment_nos=shipment_nos,
            jobs_repo=tracking_jobs_repo,
            trigger="manual",
            after_route_add=after_route_add,
        )
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"{exc}。请在仓库根目录 config/config.json 配置 base_url。",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc).lower():
            raise HTTPException(
                status_code=503,
                detail="数据库繁忙（可能正在同步或迁移），请稍后重试。",
            ) from exc
        raise HTTPException(status_code=500, detail=str(exc)) from exc

@router.post("/api/v1/shipments/sync-carrier-tracking", response_model=TrackingSyncResult)
def sync_shipments_carrier_tracking(body: TrackingSyncRequest | None = Body(None)):
    """
    按 config.vendors 匹配承运商并写入 carrier_tracking_logs。
    全库仅转运中；body.shipmentNos 指定单号时可含已签收。
    """
    shipment_nos: list[str] | None = None
    if body and body.shipment_nos:
        shipment_nos = [n.strip() for n in body.shipment_nos if n and n.strip()]
        if not shipment_nos:
            raise HTTPException(status_code=400, detail="运单号列表不能为空")
    try:
        return sync_carrier_tracking(
            shipments_repo,
            carrier_tracking_repo,
            tracking_jobs_repo,
            LOGISTICS_CONFIG_PATH,
            trigger="manual",
            shipment_nos=shipment_nos,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc).lower():
            raise HTTPException(
                status_code=503,
                detail="数据库繁忙（可能正在同步或迁移），请稍后重试。",
            ) from exc
        raise HTTPException(status_code=500, detail=str(exc)) from exc

@router.post(
    "/api/v1/shipments/sync-from-dps",
    response_model=ShipmentDpsSyncByOrderResult,
)
def sync_shipments_from_dps(body: ShipmentDpsSyncByOrderRequest):
    """
    按运单号从 config.json shipment_queryByOrder 拉取 DPS 数据并 upsert。
    单次最多 200 个运单号；字段策略见 shipment_dps_sync_fields.json。
    """
    nos = [n.strip() for n in body.shipment_nos if n and n.strip()]
    if not nos:
        raise HTTPException(status_code=400, detail="运单号列表不能为空")
    if len(nos) > 200:
        raise HTTPException(status_code=400, detail="单次最多 200 个运单号")
    try:
        result = run_shipment_dps_sync_by_order(
            shipments_repo,
            LOGISTICS_CONFIG_PATH,
            nos,
        )
        try:
            return ShipmentDpsSyncByOrderResult(**result)
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail=f"DPS 同步结果解析失败：{exc}",
            ) from exc
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"{exc}。请在 config/config.json 配置 shipment_queryByOrder。",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post(
    "/api/v1/shipments/sync-preport-from-dps",
    response_model=ShipmentDpsSyncByOrderResult,
)
def sync_preport_shipments_from_dps():
    """
    港前全部更新：已下单、提货中、已入仓（不含已取消）。
    与「更新选中运单」相同，按运单号走 shipment_queryByOrder。
    """
    from ..services.shipment_dps_sync import run_shipment_dps_sync_preport_active

    try:
        result = run_shipment_dps_sync_preport_active(
            shipments_repo,
            LOGISTICS_CONFIG_PATH,
        )
        try:
            return ShipmentDpsSyncByOrderResult(**result)
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail=f"DPS 同步结果解析失败：{exc}",
            ) from exc
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"{exc}。请在 config/config.json 配置 shipment_queryByOrder。",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/api/v1/shipments/sync-today-from-dps")
def sync_today_shipments_from_dps():
    """
    港前「同步今天」：当天时间范围内依次同步提货中、已入仓。
    两步均用 orderTimeStart / orderTimeEnd；一步失败仍继续下一步。
    """
    from ..services.shipment_dps_sync import (
        run_shipment_dps_sync_today_pickup_and_warehoused,
    )
    from ..schemas.scheduled_tasks import ShipmentDpsSyncAllRunResult

    try:
        result = run_shipment_dps_sync_today_pickup_and_warehoused(
            shipments_repo,
            LOGISTICS_CONFIG_PATH,
        )
        return ShipmentDpsSyncAllRunResult(**result)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                f"{exc}。请在 config/config.json 配置 "
                "shipment_queryByPerson_pickup / shipment_queryByPerson_warehoused。"
            ),
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/api/v1/shipments/sync-today-transit-from-dps")
def sync_today_transit_shipments_from_dps():
    """在途/港后「同步今天」：当天 transitTimeDateRange，仅 shipment_queryByPerson 在途。"""
    from ..services.shipment_dps_sync import run_shipment_dps_sync_today_transit
    from ..schemas.scheduled_tasks import ShipmentDpsSyncRunResult

    try:
        result = run_shipment_dps_sync_today_transit(
            shipments_repo,
            LOGISTICS_CONFIG_PATH,
        )
        return ShipmentDpsSyncRunResult(**result)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"{exc}。请在 config/config.json 配置 shipment_queryByPerson。",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/api/v1/shipments/download-dps-cargo-data")
def download_shipments_dps_cargo_data(body: ShipmentBatchIdsIn):
    """
    按勾选运单从 DPS 下载货箱重量尺寸数据（config.dps_data_download，参数 ids=waybill_id）。
    单票 {运单号}_data.ext；多票 zip 内文件夹 + {N}票数据_{时间}.zip。
    """
    from ..services.shipment_dps_cargo_download import build_dps_cargo_data_download

    try:
        content, media_type, filename = build_dps_cargo_data_download(
            shipments_repo,
            LOGISTICS_CONFIG_PATH,
            body.ids,
        )
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"{exc}。请在 config/config.json 配置 dps_data_download。",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    encoded = quote(filename)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"},
    )


@router.post("/api/v1/shipments/dps-export-jobs")
def create_dps_export_job(body: DpsExportJobCreateIn):
    """异步 DPS 导出（前端轮询进度，完成后 GET …/download）。"""
    from ..services.dps_export_job import build_export_runner, start_dps_export_job

    try:
        runner = build_export_runner(
            body.export_type,
            shipments_repo,
            LOGISTICS_CONFIG_PATH,
            body.ids,
            split_spec=body.split_spec,
            rename_fields=body.rename_fields,
            rename_separator=body.rename_separator,
            rename_folder=body.rename_folder,
            rename_country_lang=body.rename_country_lang,
        )
        job_id = start_dps_export_job(runner)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"jobId": job_id}


@router.get("/api/v1/shipments/dps-export-jobs/{job_id}")
def get_dps_export_job_status(job_id: str):
    from ..services.dps_export_job import get_job

    job = get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="导出任务不存在或已过期")
    return job.to_public_dict()


@router.get("/api/v1/shipments/dps-export-jobs/{job_id}/download")
def download_dps_export_job_file(job_id: str):
    from ..services.dps_export_job import get_job

    job = get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="导出任务不存在或已过期")
    if job.status == "failed":
        raise HTTPException(status_code=400, detail=job.error or "导出失败")
    if job.status != "done" or not job.content or not job.filename:
        raise HTTPException(status_code=409, detail="导出尚未完成")
    encoded = quote(job.filename)
    return Response(
        content=job.content,
        media_type=job.media_type or "application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"},
    )


@router.post("/api/v1/shipments/download-dps-mark-data")
def download_shipments_dps_mark_data(body: ShipmentBatchIdsIn):
    """
    按勾选运单从 DPS 下载唛头（单票 dps_mark_download ?id=&type=；多票 dps_batchmark_download JSON 数组）。
    """
    from ..services.shipment_dps_mark_download import build_dps_mark_data_download

    try:
        content, media_type, filename = build_dps_mark_data_download(
            shipments_repo,
            LOGISTICS_CONFIG_PATH,
            body.ids,
        )
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"{exc}。请在 config/config.json 配置 dps_mark_download / dps_batchmark_download。",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    encoded = quote(filename)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"},
    )


@router.post("/api/v1/shipments/download-dps-mark-data-split")
def download_shipments_dps_mark_data_split(body: ShipmentMarkSplitDownloadIn):
    """
    单票唛头按工厂件数拆分（仅 1 票；PDF 每页一件）。
    拆分文件：{运单号}_{开始-结束}_{件数}ctns.pdf（单页仅写序号）；压缩包：{运单号}_{总件数}ctns.zip
    """
    from ..services.shipment_dps_mark_split_download import build_dps_mark_split_download

    try:
        segments = body.resolved_segments()
        content, media_type, filename = build_dps_mark_split_download(
            shipments_repo,
            LOGISTICS_CONFIG_PATH,
            body.ids[0],
            segments,
        )
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"{exc}。请在 config/config.json 配置 dps_mark_download。",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    encoded = quote(filename)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"},
    )


@router.post("/api/v1/shipments/download-dps-packinglist")
def download_shipments_dps_packinglist(body: ShipmentBatchIdsIn):
    """按勾选运单从 DPS 下载箱单发票（config.dps_packinglist_download）。"""
    from ..services.shipment_dps_packinglist_download import build_dps_packinglist_download

    try:
        content, media_type, filename = build_dps_packinglist_download(
            shipments_repo,
            LOGISTICS_CONFIG_PATH,
            body.ids,
        )
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"{exc}。请在 config/config.json 配置 dps_packinglist_download。",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    encoded = quote(filename)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"},
    )


@router.post("/api/v1/shipments/receive-warehouse-entry-preview")
def preview_shipments_receive_warehouse_entry(body: ShipmentBatchIdsIn):
    """进仓单下载前预览：收货仓键、config.dps_warehouse 收货地址文案。"""
    from ..services.shipment_dps_warehouse_entry_download import (
        preview_receive_warehouse_for_shipments,
    )

    try:
        return preview_receive_warehouse_for_shipments(
            shipments_repo,
            LOGISTICS_CONFIG_PATH,
            body.ids,
        )
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"{exc}。请在 config/config.json 配置 dps_warehouse。",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/api/v1/shipments/download-dps-warehouse-entry")
def download_shipments_dps_warehouse_entry(body: ShipmentBatchIdsIn):
    """按勾选运单下载进仓单（收货地址写入表头；文件名 {N}票进仓单_{YYYYMMDD}）。"""
    from ..services.shipment_dps_warehouse_entry_download import (
        build_dps_warehouse_entry_download,
    )

    try:
        content, media_type, filename = build_dps_warehouse_entry_download(
            shipments_repo,
            LOGISTICS_CONFIG_PATH,
            body.ids,
        )
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"{exc}。请放置 youzi_v2/config/templates/warehouse_entry_template.xlsx 并配置 dps_warehouse。",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    encoded = quote(filename)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"},
    )


@router.post("/api/v1/shipments/download-dps-warehouse-entry-pdf")
def download_shipments_dps_warehouse_entry_pdf(body: ShipmentBatchIdsIn):
    """按勾选运单下载进仓单 PDF（明细与 Excel 版一致；文件名 {N}票进仓单_{YYYYMMDD}.pdf）。"""
    from ..services.shipment_dps_warehouse_entry_download import (
        build_dps_warehouse_entry_pdf_download,
    )

    try:
        content, media_type, filename = build_dps_warehouse_entry_pdf_download(
            shipments_repo,
            LOGISTICS_CONFIG_PATH,
            body.ids,
        )
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"{exc}。请配置 dps_warehouse / 进仓单模板，并安装 Excel+pywin32 或 LibreOffice（见 docs/deployment.md）。",
        ) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    encoded = quote(filename)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"},
    )


@router.post("/api/v1/shipments/download-dps-warehouseform")
def download_shipments_dps_warehouseform(body: ShipmentBatchIdsIn):
    """按勾选运单从 DPS 下载排仓单（config.dps_warehouseform_download，?ids= 逗号拼接，超 50 分批）。"""
    from ..services.shipment_dps_warehouseform_download import build_dps_warehouseform_download

    try:
        content, media_type, filename = build_dps_warehouseform_download(
            shipments_repo,
            LOGISTICS_CONFIG_PATH,
            body.ids,
        )
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"{exc}。请在 config/config.json 配置 dps_warehouseform_download。",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    encoded = quote(filename)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"},
    )


@router.post(
    "/api/v1/shipments/sync-route-status-from-dps",
    response_model=ShipmentDpsRouteStatusSyncResult,
)
def sync_shipments_route_status_from_dps(
    body: ShipmentDpsRouteStatusSyncRequest | None = Body(None),
):
    """
    按本地 waybillId 调用 config.dps_route_status_query 明细状态接口，
    只回写 route_status（及预计送仓/最新轨迹摘要），联动清关异常。
    - 传入 shipmentNos：最多 200 个（勾选更新）
    - 不传 / 空列表：同步有 waybillId 的未签收运单
    """
    from ..services.shipment_dps_route_status_sync import sync_route_status_by_waybill_ids
    from ..services.sync_coordination import DpsAuthorizationExpired

    raw = (body.shipment_nos if body else None) or []
    nos = [n.strip() for n in raw if n and n.strip()]
    if nos and len(nos) > 200:
        raise HTTPException(status_code=400, detail="单次最多 200 个运单号；全量请勿传 shipmentNos")
    try:
        result = sync_route_status_by_waybill_ids(
            shipments_repo,
            LOGISTICS_CONFIG_PATH,
            nos or None,
        )
        return ShipmentDpsRouteStatusSyncResult(**result)
    except DpsAuthorizationExpired as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except HTTPException:
        raise
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"{exc}。请在 config/config.json 配置 dps_route_status_query。",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

@router.post("/api/v1/shipments/import")
async def import_shipments_excel(file: UploadFile = File(...)):
    """
    上传运单 Excel（表头与「运单数据」导出模板一致）。
    按运单号 upsert：已存在则更新，否则新增。
    """
    filename = (file.filename or "").lower()
    if not (filename.endswith(".xlsx") or filename.endswith(".xls")):
        raise HTTPException(status_code=400, detail="请上传 .xlsx 或 .xls 文件")

    task_id = str(uuid.uuid4())
    extension = Path(filename).suffix if Path(filename).suffix else ".xlsx"
    upload_path = UPLOAD_DIR / f"shipment_{task_id}{extension}"

    with upload_path.open("wb") as f:
        shutil.copyfileobj(file.file, f)

    try:
        return import_excel_file(shipments_repo, upload_path, shipment_groups_repo)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        if upload_path.exists():
            upload_path.unlink(missing_ok=True)


class BatchAmazonRefsIn(BaseModel):
    taskId: str = Field(default="", max_length=100, pattern=r"^[a-zA-Z0-9-]*$")
    force: bool = False
    text: str = Field(min_length=1, max_length=20000)
    lineIndex: int = Field(ge=0, le=199)


@router.post("/api/v1/shipment-amazon-refs/batch-row")
def update_batch_amazon_refs(body: BatchAmazonRefsIn):
    from ..services.batch_amazon_refs import parse_lines, process_row
    rows = parse_lines(body.text)
    if len(rows) > 200 or body.lineIndex >= len(rows):
        raise HTTPException(status_code=400, detail="批次最多 200 票，或行号无效")
    try:
        return process_row(shipments_repo, LOGISTICS_CONFIG_PATH, rows[body.lineIndex], force=body.force, task_id=body.taskId)
    except Exception:
        return {**rows[body.lineIndex], "status": "failed", "message": "处理失败，请核对本地保存及推送记录后重试"}
