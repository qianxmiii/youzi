from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from ..context import *
from ..services.module_settings import list_modules, save_module_enabled
from ..services.shipment_data_issues import shipment_data_issues
from ..schemas.wecom_webhook import WecomWebhookTestBody, WecomWebhookTestResult
from ..services.wecom_webhook import send_wecom_text

router = APIRouter()


@router.get("/api/v1/admin/shipment-data-issues")
def list_shipment_data_issues(
    kind: Literal["channel", "carrier"] = "channel",
    issue: Literal["empty", "missing_code", "missing_name", "missing_vendor"] | None = None,
    code: str = "",
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    return shipment_data_issues(_database, LOGISTICS_CONFIG_PATH, kind, issue=issue, code=code, limit=limit, offset=offset)


class ModuleSettingsUpdate(BaseModel):
    enabled: bool


@router.get("/api/v1/settings/modules")
def get_modules():
    return {"items": list_modules(_database)}


@router.put("/api/v1/settings/modules/{module_id}")
def update_module(module_id: str, body: ModuleSettingsUpdate):
    try:
        return save_module_enabled(_database, module_id, body.enabled)
    except KeyError:
        raise HTTPException(status_code=404, detail="模块不存在") from None


@router.get("/api/v1/settings/world-clocks")
def get_world_clocks_settings_api():
    """顶栏世界时间全局配置。"""
    return get_world_clocks_settings(_database).to_api_dict()

@router.put("/api/v1/settings/world-clocks")
def update_world_clocks_settings_api(body: WorldClocksSettingsUpdate):
    try:
        saved = save_world_clocks_settings(
            _database,
            enabled=body.enabled,
            use24h=body.use24h,
            zones=[{"tz": z.tz, "label": z.label} for z in body.zones],
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return saved.to_api_dict()

@router.get("/api/v1/scheduled-tasks/overview", response_model=ScheduledTaskOverview)
def get_scheduled_tasks_overview():
    settings = get_scheduled_sync_settings(_database)
    return ScheduledTaskOverview(
        config=ScheduledTaskConfig(**build_scheduled_task_config(_database)),
        internalToday=tracking_jobs_repo.today_stats("internal"),
        carrierToday=tracking_jobs_repo.today_stats("carrier"),
        tasks=builtin_scheduled_tasks(settings, _database),
    )

@router.put("/api/v1/scheduled-tasks/settings", response_model=ScheduledTaskConfig)
def update_scheduled_tasks_settings(body: ScheduledSyncSettingsUpdate):
    save_scheduled_sync_settings(
        _database,
        internal_enabled=body.internal_enabled,
        internal_interval_hours=body.internal_interval_hours,
        carrier_enabled=body.carrier_enabled,
        carrier_interval_hours=body.carrier_interval_hours,
        initial_delay_sec=body.initial_delay_sec,
    )
    if body.group_auto_archive_enabled is not None:
        save_group_auto_archive_enabled(
            _database,
            enabled=body.group_auto_archive_enabled,
        )
    if body.zipcode_backfill_enabled is not None:
        save_zipcode_backfill_enabled(
            _database,
            enabled=body.zipcode_backfill_enabled,
        )
    if body.dps_shipment_sync_enabled is not None:
        save_shipment_dps_sync_enabled(
            _database,
            enabled=body.dps_shipment_sync_enabled,
        )
    if body.dps_shipment_sync_pickup_enabled is not None:
        save_shipment_dps_sync_pickup_enabled(
            _database,
            enabled=body.dps_shipment_sync_pickup_enabled,
        )
    if body.dps_shipment_sync_warehoused_enabled is not None:
        save_shipment_dps_sync_warehoused_enabled(
            _database,
            enabled=body.dps_shipment_sync_warehoused_enabled,
        )
    if (
        body.dps_shipment_sync_transit_time_start is not None
        or body.dps_shipment_sync_transit_time_end is not None
    ):
        save_shipment_dps_sync_transit_time_range(
            _database,
            transit_time_start=body.dps_shipment_sync_transit_time_start,
            transit_time_end=body.dps_shipment_sync_transit_time_end,
        )
    if body.exception_followup_enabled is not None:
        save_exception_followup_enabled(
            _database,
            enabled=body.exception_followup_enabled,
        )
    if body.sla_scan_enabled is not None:
        save_sla_scan_enabled(
            _database,
            enabled=body.sla_scan_enabled,
        )
    return ScheduledTaskConfig(**build_scheduled_task_config(_database))

@router.get("/api/v1/scheduled-tasks/jobs", response_model=TrackingSyncJobListResponse)
def list_scheduled_task_jobs(
    source: str | None = Query(None, description="carrier / internal，默认全部"),
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    src = source.strip().lower() if source else None
    if src and src not in ("internal", "carrier"):
        raise HTTPException(status_code=400, detail="source 须为 internal 或 carrier")
    data = tracking_jobs_repo.list_jobs(source=src, limit=limit, offset=offset)
    return TrackingSyncJobListResponse(**data)

@router.get("/api/v1/scheduled-tasks/jobs/{job_id}/errors")
def scheduled_job_errors(job_id: str):
    result = tracking_jobs_repo.job_errors(job_id)
    if result is None:
        raise HTTPException(status_code=404, detail="该执行记录已不存在，请刷新列表")
    return result


@router.post("/api/v1/scheduled-tasks/run-internal-sync", response_model=ScheduledSyncRunResult)
def run_scheduled_tasks_internal_sync():
    result = run_scheduled_internal_sync(
        shipments_repo,
        internal_tracking_repo,
        tracking_jobs_repo,
        LOGISTICS_CONFIG_PATH,
        force=True,
    )
    return ScheduledSyncRunResult(**result)

@router.post("/api/v1/scheduled-tasks/run-carrier-sync", response_model=ScheduledSyncRunResult)
def run_scheduled_tasks_carrier_sync():
    result = run_scheduled_carrier_sync(
        shipments_repo,
        carrier_tracking_repo,
        tracking_jobs_repo,
        LOGISTICS_CONFIG_PATH,
        force=True,
    )
    return ScheduledSyncRunResult(**result)

@router.post(
    "/api/v1/scheduled-tasks/run-group-auto-archive",
    response_model=GroupAutoArchiveRunResult,
)
def run_scheduled_tasks_group_auto_archive():
    result = run_group_auto_archive_batch(
        shipment_groups_repo,
        force=True,
        trigger="manual",
    )
    return GroupAutoArchiveRunResult(**result)

@router.post(
    "/api/v1/scheduled-tasks/run-zipcode-backfill",
    response_model=ZipcodeBackfillRunResult,
)
def run_scheduled_tasks_zipcode_backfill():
    result = run_zipcode_backfill_batch(
        shipments_repo,
        force=True,
        trigger="manual",
    )
    return ZipcodeBackfillRunResult(**result)

@router.post(
    "/api/v1/scheduled-tasks/run-dps-shipment-sync",
    response_model=ShipmentDpsSyncRunResult,
)
def run_scheduled_tasks_dps_shipment_sync(
    body: ShipmentDpsSyncRunRequest | None = Body(None),
):
    result = run_shipment_dps_sync_batch(
        shipments_repo,
        LOGISTICS_CONFIG_PATH,
        transit_time_start=body.transit_time_start if body else None,
        transit_time_end=body.transit_time_end if body else None,
        force=True,
        trigger="manual",
    )
    return ShipmentDpsSyncRunResult(**result)


@router.post(
    "/api/v1/scheduled-tasks/run-dps-shipment-sync-pickup",
    response_model=ShipmentDpsSyncRunResult,
)
def run_scheduled_tasks_dps_shipment_sync_pickup(
    body: ShipmentDpsSyncRunRequest | None = Body(None),
):
    result = run_shipment_dps_sync_batch_pickup(
        shipments_repo,
        LOGISTICS_CONFIG_PATH,
        transit_time_start=body.transit_time_start if body else None,
        transit_time_end=body.transit_time_end if body else None,
        force=True,
        trigger="manual",
    )
    return ShipmentDpsSyncRunResult(**result)


@router.post(
    "/api/v1/scheduled-tasks/run-dps-shipment-sync-warehoused",
    response_model=ShipmentDpsSyncRunResult,
)
def run_scheduled_tasks_dps_shipment_sync_warehoused(
    body: ShipmentDpsSyncRunRequest | None = Body(None),
):
    result = run_shipment_dps_sync_batch_warehoused(
        shipments_repo,
        LOGISTICS_CONFIG_PATH,
        transit_time_start=body.transit_time_start if body else None,
        transit_time_end=body.transit_time_end if body else None,
        force=True,
        trigger="manual",
    )
    return ShipmentDpsSyncRunResult(**result)


@router.post(
    "/api/v1/scheduled-tasks/run-dps-shipment-sync-all",
    response_model=ShipmentDpsSyncAllRunResult,
)
def run_scheduled_tasks_dps_shipment_sync_all(
    body: ShipmentDpsSyncRunRequest | None = Body(None),
):
    """依次执行提货中、已入仓、在途 DPS 运单同步。"""
    result = run_shipment_dps_sync_all(
        shipments_repo,
        LOGISTICS_CONFIG_PATH,
        transit_time_start=body.transit_time_start if body else None,
        transit_time_end=body.transit_time_end if body else None,
    )
    return ShipmentDpsSyncAllRunResult(**result)


@router.post(
    "/api/v1/scheduled-tasks/run-dps-route-status-sync",
    response_model=ShipmentDpsRouteStatusSyncResult,
)
def run_scheduled_tasks_dps_route_status_sync():
    """批处理：更新有 waybillId 的未签收运单明细状态。"""
    from ..services.shipment_dps_route_status_sync import sync_route_status_by_waybill_ids

    try:
        result = sync_route_status_by_waybill_ids(
            shipments_repo,
            LOGISTICS_CONFIG_PATH,
            None,
        )
        return ShipmentDpsRouteStatusSyncResult(**result)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"{exc}。请在 config/config.json 配置 dps_route_status_query。",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

@router.post(
    "/api/v1/scheduled-tasks/run-exception-followup",
    response_model=ExceptionFollowupRunResult,
)
def run_scheduled_tasks_exception_followup():
    result = scan_exception_followup_reminders(
        shipment_exception_followup_repo,
        force=True,
        trigger="manual",
    )
    return ExceptionFollowupRunResult(**result)

@router.post(
    "/api/v1/scheduled-tasks/run-sla-scan",
    response_model=ShipmentSlaScanResult,
)
def run_scheduled_tasks_sla_scan():
    result = scan_shipment_sla_alerts(
        shipment_sla_alerts_repo,
        channel_sla_rules_repo,
        shipment_exception_followup_repo,
        force=True,
        trigger="manual",
    )
    return ShipmentSlaScanResult(**result)

@router.post(
    "/api/v1/notifications/wecom/test",
    response_model=WecomWebhookTestResult,
)
def test_wecom_webhook(body: WecomWebhookTestBody | None = None):
    """向 config.json 配置的企业微信通道发送测试消息（Webhook 或智能机器人长连接）。"""
    content = (body.content if body and body.content else None) or "Youzi 企业微信机器人连通测试"
    try:
        result = send_wecom_text(LOGISTICS_CONFIG_PATH, content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not result["ok"]:
        raise HTTPException(
            status_code=502,
            detail=f"企业微信返回 errcode={result['errcode']} errmsg={result['errmsg']}",
        )
    return WecomWebhookTestResult(**result)


@router.post("/api/v1/scheduled-tasks/run-tracking-sync", response_model=ScheduledSyncRunResult)
def run_scheduled_tasks_tracking_sync():
    """立即执行内部 + 承运商（忽略间隔，仍受页面开关影响时可 force）。"""
    result = run_scheduled_tracking_sync(
        shipments_repo,
        internal_tracking_repo,
        carrier_tracking_repo,
        tracking_jobs_repo,
        LOGISTICS_CONFIG_PATH,
        force=True,
    )
    return ScheduledSyncRunResult(**result)
