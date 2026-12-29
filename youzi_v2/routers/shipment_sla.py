from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ..context import *
from ..services.exception_export import exception_country_names, exception_workbook
from ..db.exception_followup import exception_days_open, followup_today, manual_followup_date

router = APIRouter()


@router.get("/api/v1/shipment-sla-alerts/manual-exceptions")
def list_manual_exceptions():
    from ..db.shipment_sla import days_since_start
    rows = shipment_exception_followup_repo.list_active_exception_shipments()
    result = []
    today = followup_today()
    for row in rows:
        opened = row.get("exception_opened_time") or ""
        anchor = shipment_exception_followup_repo.last_followup_anchor(row["shipment_no"])
        pending = shipment_exception_followup_repo.has_pending_followup(row["shipment_no"])
        due = manual_followup_date(row, anchor, pending=pending)
        result.append({**row, "daysOpen": exception_days_open(opened),
                       "transportDays": days_since_start(row.get("atd")),
                       "trackingDays": days_since_start(row.get("latest_tracking_time")),
                       "followupStatus": row.get("followup_status") or "processing",
                       "waitingFor": row.get("waiting_for") or "",
                       "nextFollowup": due.isoformat() if due else None,
                       "followupDue": (pending and not row.get("followup_status")) or bool(due and today >= due)})
    result.sort(key=lambda item: (not item["followupDue"], item["nextFollowup"] or "9999"))
    return {"items": result}


@router.post("/api/v1/shipment-sla-alerts/manual-exceptions/export")
def export_manual_exceptions(ids: list[str]):
    """人工异常由页面筛选，按传入顺序导出仍在跟进的运单。"""
    by_id = {r["id"]: r for r in list_manual_exceptions()["items"]}
    return exception_workbook([by_id[k] for k in dict.fromkeys(ids) if k in by_id], manual=True,
                              country_names=exception_country_names(dict_repo, code_tables_repo))


class ManualFollowupPlanIn(BaseModel):
    status: Literal["processing", "needs_action", "waiting_customer"]
    waitingFor: str = Field(default="", max_length=500)
    nextFollowup: date | None = None


@router.put("/api/v1/shipment-sla-alerts/manual-exceptions/{shipment_id}/follow-up")
def set_manual_exception_followup(shipment_id: str, body: ManualFollowupPlanIn):
    if not shipment_exception_followup_repo.set_manual_followup_plan(
        shipment_id, status=body.status, waiting_for=body.waitingFor.strip(), next_date=body.nextFollowup,
    ):
        raise HTTPException(status_code=404, detail="运单不存在或异常已关闭")
    return {"ok": True}


@router.post("/api/v1/shipment-sla-alerts/manual-exceptions/{shipment_id}/follow-up")
def follow_up_manual_exception(shipment_id: str):
    if not shipment_exception_followup_repo.record_manual_followup(shipment_id):
        raise HTTPException(status_code=404, detail="运单不存在或异常已关闭")
    return {"ok": True}


@router.get("/api/v1/shipment-sla-alerts/attention-rules")
def get_attention_rules():
    from ..services.transport_attention_settings import load_thresholds
    return load_thresholds(_database)


@router.put("/api/v1/shipment-sla-alerts/attention-rules")
def put_attention_rules(body: dict):
    from ..services.transport_attention_settings import save_thresholds
    try:
        rules = save_thresholds(_database, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    result = scan_shipment_sla_alerts(
        shipment_sla_alerts_repo, channel_sla_rules_repo,
        shipment_exception_followup_repo, force=True, trigger="manual",
    )
    return {"rules": rules, "scan": result}


@router.get("/api/v1/channels/{code}/sla-rules")
def list_channel_sla_rules(code: str):
    if channels_repo.get_row(code) is None:
        raise HTTPException(status_code=404, detail="渠道不存在")
    return {"items": channel_sla_rules_repo.list_by_channel(code)}


@router.put("/api/v1/channels/{code}/sla-rules")
def upsert_channel_sla_rule(code: str, body: ChannelSlaRuleIn):
    if channels_repo.get_row(code) is None:
        raise HTTPException(status_code=404, detail="渠道不存在")
    try:
        row = channel_sla_rules_repo.upsert_rule(
            channel_code=code,
            estimated_days=body.estimated_days,
            estimated_days_min=body.estimated_days_min,
            post_arrival_days_min=body.post_arrival_days_min,
            post_arrival_days_max=body.post_arrival_days_max,
            dw_early_days=body.dw_early_days,
            dw_late_days=body.dw_late_days,
            carrier_code=body.carrier_code,
            start_field=body.start_field,
            warning_days=body.warning_days,
            severe_overdue_days=body.severe_overdue_days,
            enabled=body.enabled,
            note=body.note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return row


@router.delete("/api/v1/channels/{code}/sla-rules/{rule_id}", status_code=204)
def delete_channel_sla_rule(code: str, rule_id: str):
    rules = channel_sla_rules_repo.list_by_channel(code)
    if not any(r["id"] == rule_id for r in rules):
        raise HTTPException(status_code=404, detail="规则不存在")
    channel_sla_rules_repo.delete_rule(rule_id)
    return Response(status_code=204)


@router.get("/api/v1/shipment-sla-alerts")
def list_shipment_sla_alerts(
    scope: str = Query("todo", description="todo=默认待办（未签收且 open/acknowledged）；all=含历史"),
    risk_level: str | None = Query(None, alias="riskLevel"),
    alert_type: str | None = Query(None, alias="alertType"),
    status: str | None = None,
    has_exception: bool | None = Query(None, alias="hasException"),
    exception_code: str | None = Query(None, alias="exceptionCode"),
    exception_phase: str | None = Query(
        None,
        alias="exceptionPhase",
        description="pre_port 港前 / post_port 港后（默认列表不过滤）",
    ),
    channel_codes: list[str] | None = Query(None, alias="channelCode"),
    country_code: str | None = Query(None, alias="countryCode"),
    export: bool = False,
    carrier_code: str | None = Query(None, alias="carrierCode"),
    customer: str | None = None,
    search: str | None = None,
    limit: int = 50,
    offset: int = 0,
):
    result = shipment_sla_alerts_repo.list_alerts(
        scope=scope,
        risk_level=risk_level,
        alert_type=alert_type,
        status=status,
        has_exception=has_exception,
        exception_code=exception_code,
        exception_phase=exception_phase,
        channel_codes=channel_codes,
        country_code=country_code,
        export_all=export,
        carrier_code=carrier_code,
        customer=customer,
        search=search,
        limit=limit,
        offset=offset,
    )
    if export:
        return exception_workbook(result["items"], country_names=exception_country_names(dict_repo, code_tables_repo))
    return result


@router.get("/api/v1/shipment-sla-alerts/summary")
def get_shipment_sla_alerts_summary():
    return shipment_sla_alerts_repo.summary_counts()


@router.get("/api/v1/shipment-sla-alerts/todo-notifications")
def list_shipment_sla_todo_notifications(limit: int = 20):
    lim = max(1, min(limit, 50))
    return {
        "items": shipment_sla_alerts_repo.list_todo_notifications(limit=lim),
        "pendingCount": shipment_sla_alerts_repo.count_todo(),
    }


@router.post("/api/v1/shipment-sla-alerts/evaluate", response_model=ShipmentSlaScanResult)
def evaluate_shipment_sla_alerts():
    result = scan_shipment_sla_alerts(
        shipment_sla_alerts_repo,
        channel_sla_rules_repo,
        shipment_exception_followup_repo,
        force=True,
        trigger="manual",
    )
    return ShipmentSlaScanResult(**result)


@router.post("/api/v1/shipment-sla-alerts/batch-follow-up")
def batch_follow_up_shipment_sla_alerts(body: ShipmentSlaAlertBatchIn):
    ids = [i.strip() for i in body.ids if i and i.strip()]
    if not ids:
        raise HTTPException(status_code=400, detail="ids 不能为空")
    if len(ids) > 200:
        raise HTTPException(status_code=400, detail="单次最多 200 条")
    return shipment_sla_alerts_repo.batch_follow_up(ids)


@router.post("/api/v1/shipment-sla-alerts/batch-resolve")
def batch_resolve_shipment_sla_alerts(body: ShipmentSlaAlertBatchIn):
    ids = [i.strip() for i in body.ids if i and i.strip()]
    if not ids:
        raise HTTPException(status_code=400, detail="ids 不能为空")
    if len(ids) > 200:
        raise HTTPException(status_code=400, detail="单次最多 200 条")
    return shipment_sla_alerts_repo.batch_resolve(ids)


@router.post("/api/v1/shipment-sla-alerts/{alert_id}/follow-up")
def follow_up_shipment_sla_alert(alert_id: str):
    if not shipment_sla_alerts_repo.follow_up(alert_id):
        raise HTTPException(status_code=404, detail="预警不存在或不可跟进")
    return {"ok": True}


@router.post("/api/v1/shipment-sla-alerts/{alert_id}/acknowledge")
def acknowledge_shipment_sla_alert(alert_id: str):
    if not shipment_sla_alerts_repo.follow_up(alert_id):
        raise HTTPException(status_code=404, detail="预警不存在或不可跟进")
    return {"ok": True}


@router.post("/api/v1/shipment-sla-alerts/{alert_id}/resolve")
def resolve_shipment_sla_alert(alert_id: str):
    if not shipment_sla_alerts_repo.resolve_alert(alert_id):
        raise HTTPException(status_code=404, detail="预警不存在或不可解决")
    return {"ok": True}


@router.post("/api/v1/shipment-sla-alerts/{alert_id}/ignore")
def ignore_shipment_sla_alert(alert_id: str):
    if not shipment_sla_alerts_repo.ignore(alert_id):
        raise HTTPException(status_code=404, detail="预警不存在或已结案")
    return {"ok": True}


@router.post("/api/v1/shipment-sla-alerts/{alert_id}/convert")
def convert_shipment_sla_alert(alert_id: str, body: ShipmentSlaAlertConvertIn):
    alert = shipment_sla_alerts_repo.get_alert(alert_id)
    if not alert:
        raise HTTPException(status_code=404, detail="预警不存在")
    if alert["status"] not in ("open", "acknowledged"):
        raise HTTPException(status_code=400, detail="该预警已不可转异常")

    shipment_no = alert["shipmentNo"]
    open_result = shipment_exceptions_repo.open_for_shipment_nos(
        [shipment_no],
        body.exception_code,
        note=body.note or None,
    )
    if open_result.get("errors"):
        err = open_result["errors"][0]
        raise HTTPException(status_code=400, detail=err.get("message", "转异常失败"))
    if not open_result.get("opened") and open_result.get("skipped"):
        pass

    events = shipment_exceptions_repo.list_by_shipment_no(shipment_no, limit=1)
    event_id = events["items"][0]["id"] if events.get("items") else ""

    if not shipment_sla_alerts_repo.mark_converted(
        alert_id,
        exception_code=body.exception_code,
        event_id=event_id,
    ):
        raise HTTPException(status_code=400, detail="更新预警状态失败")
    return {"ok": True, "eventId": event_id}


@router.patch("/api/v1/shipment-sla-alerts/{alert_id}/note")
def update_shipment_sla_alert_note(alert_id: str, body: ShipmentSlaAlertNoteIn):
    if not shipment_sla_alerts_repo.update_note(alert_id, body.note):
        raise HTTPException(status_code=404, detail="预警不存在")
    return {"ok": True}
