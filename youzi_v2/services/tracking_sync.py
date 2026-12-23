"""物流接口仅用于更新运单大状态，不保存轨迹内容。"""

from __future__ import annotations
from .sync_coordination import serialized_sync, pending_rows, checkpointed_rows, retry_item

from pathlib import Path
from typing import Any, Callable

from ..db.shipment_order_status import PRE_PORT_STATUSES
from ..db.shipments_repository import ShipmentsRepository
from ..db.tracking_logs_repository import TrackingLogsRepository
from ..db.tracking_sync_jobs_repository import TrackingSyncJobsRepository
from .internal_batch_schedule import (
    is_internal_full_batch,
    record_internal_batch_finished,
    should_run_scheduled_internal_batch,
)
from .shipment_group_alerts import evaluate_groups_after_tracking_sync
from .shipment_sla_scan import evaluate_sla_after_tracking_sync
from .sync_log import make_sync_logger
from .logistics_tracking import (
    BATCH_SIZE,
    load_logistics_config,
    query_logistics_api,
    shipment_no_from_api_item,
    status_code_from_api_item,
)

LogFn = Callable[[str], None]


def _tracking_api_status_for_row(
    stored_status: str | None,
    api_status: str | None,
) -> str | None:
    """港前 Status（0/01/1/4）不被内部轨迹报文覆盖。"""
    stored = (stored_status or "").strip()
    if stored in PRE_PORT_STATUSES:
        return None
    return api_status


@serialized_sync
def sync_all_tracking(
    shipments_repo: ShipmentsRepository,
    tracking_repo: TrackingLogsRepository,
    config_path: Path,
    *,
    shipment_nos: list[str] | None = None,
    batch_size: int = BATCH_SIZE,
    jobs_repo: TrackingSyncJobsRepository | None = None,
    trigger: str = "manual",
    log: LogFn | None = None,
    after_route_add: bool = False,
) -> dict[str, Any]:
    if after_route_add and not any(no.strip() for no in shipment_nos or []):
        raise ValueError("新增路由后的轨迹更新必须指定运单号")
    log_lines, out_log = make_sync_logger(log)

    if trigger == "scheduled" and is_internal_full_batch(shipment_nos):
        ok, skip_reason = should_run_scheduled_internal_batch(shipments_repo._database)
        if not ok:
            out_log(f"[大状态同步] 跳过全库同步：{skip_reason}")
            return _skipped_internal_batch_result(log_lines, skip_reason or "")

    job_id: str | None = None
    if jobs_repo is not None:
        job_id = jobs_repo.create_job("internal", trigger)

    try:
        return _sync_all_tracking_body(
            shipments_repo,
            tracking_repo,
            config_path,
            shipment_nos=shipment_nos,
            batch_size=batch_size,
            jobs_repo=jobs_repo,
            job_id=job_id,
            trigger=trigger,
            log_lines=log_lines,
            out_log=out_log,
            after_route_add=after_route_add,
        )
    except Exception as exc:
        if jobs_repo is not None and job_id:
            jobs_repo.finish_job(
                job_id,
                status="failed",
                total_shipments=0,
                updated_shipments=0,
                new_log_count=0,
                errors=[str(exc)],
            )
        raise


def _sync_all_tracking_body(
    shipments_repo: ShipmentsRepository,
    tracking_repo: TrackingLogsRepository,
    config_path: Path,
    *,
    shipment_nos: list[str] | None,
    batch_size: int,
    jobs_repo: TrackingSyncJobsRepository | None,
    job_id: str | None,
    trigger: str,
    log_lines: list[str],
    out_log: LogFn,
    after_route_add: bool,
) -> dict[str, Any]:
    config = load_logistics_config(config_path)
    base_url = config["base_url"]
    batch_size = BATCH_SIZE

    manual_scope = bool(shipment_nos)
    requested_nos = (
        len([s for s in shipment_nos if s and s.strip()]) if manual_scope else 0
    )
    tracking_list = pending_rows(
        lambda ids: shipments_repo.list_for_tracking_sync(
            ids if ids is not None else shipment_nos,
            include_delivered=manual_scope or ids is not None,
            **({"include_preport": True} if after_route_add else {}),
        ), lambda row: row['tracking_number'],
    )
    total = len(tracking_list)
    excluded_not_in_transit = max(0, requested_nos - total) if manual_scope else 0
    if manual_scope:
        out_log(
            f"[大状态同步] 指定 {requested_nos} 单，可同步 {total} 单（含已签收）"
            + (
                f"，未匹配 {excluded_not_in_transit} 单"
                if excluded_not_in_transit
                else ""
            )
        )
    if total == 0:
        out_log("[大状态同步] 无待同步运单（已签收不参与），跳过")
        if jobs_repo is not None and job_id:
            jobs_repo.finish_job(
                job_id,
                status="success",
                total_shipments=0,
                updated_shipments=0,
                new_log_count=0,
            )
        return _empty_result(
            batch_size,
            log_lines,
            excluded_not_in_transit=excluded_not_in_transit,
            job_id=job_id,
        )

    out_log("[大状态同步] 开始查询")

    api_items, query_errors = query_logistics_api(
        tracking_list,
        base_url,
        batch_size=batch_size,
        log=out_log,
    )

    by_odd = {shipment_no_from_api_item(item): item for item in api_items}
    by_odd = {k: v for k, v in by_odd.items() if k}

    updated = 0
    skipped = 0
    empty = 0
    log_count = 0
    not_found = 0
    updated_shipment_nos: list[str] = []

    for idx, row in enumerate(checkpointed_rows(tracking_list, lambda row: row['tracking_number']), start=1):
        sn = row["tracking_number"]
        item = by_odd.get(sn)
        if item is None:
            retry_item()
            not_found += 1
            continue

        raw_api_status = status_code_from_api_item(item)
        stored_status = (row.get("status_code") or "").strip()
        api_status = _tracking_api_status_for_row(stored_status, raw_api_status)
        if not api_status:
            empty += 1
            continue
        if api_status == stored_status:
            skipped += 1
            continue
        if shipments_repo.update_tracking_status(sn, stored_status, api_status):
            updated += 1
            updated_shipment_nos.append(sn)
        else:
            skipped += 1

    unique_errors = list(dict.fromkeys(query_errors))[:20]
    total_batches = (total + batch_size - 1) // batch_size

    out_log(
        f"[大状态同步] 完成：共 {total} 单，{total_batches} 批；"
        f"更新 {updated} 单，跳过 {skipped} 单，"
        f"无可用状态 {empty} 单，API 未返回 {not_found} 单"
    )
    if unique_errors:
        out_log(f"[大状态同步] 接口错误 {len(unique_errors)} 条（详见响应 errors）")

    status = "failed" if unique_errors and updated == 0 else ("partial" if unique_errors else "success")
    if jobs_repo is not None and job_id:
        jobs_repo.finish_job(
            job_id,
            status=status,
            total_shipments=total,
            updated_shipments=updated,
            new_log_count=log_count,
            skipped=skipped,
            empty_count=empty,
            not_found=not_found,
            errors=unique_errors,
        )
    if (
        is_internal_full_batch(shipment_nos)
        and trigger == "scheduled"
        and status in ("success", "partial")
    ):
        record_internal_batch_finished(shipments_repo._database)

    group_alerts = evaluate_groups_after_tracking_sync(
        shipments_repo._database,
        updated_shipment_nos,
        out_log,
    )

    sla_alerts = evaluate_sla_after_tracking_sync(
        shipments_repo._database,
        updated_shipment_nos,
        out_log,
    )

    return {
        "jobId": job_id,
        "total": total,
        "updated": updated,
        "skipped": skipped,
        "empty": empty,
        "notFound": not_found,
        "logCount": log_count,
        "excludedNotInTransit": excluded_not_in_transit,
        "errors": unique_errors,
        "batchSize": batch_size,
        "batches": total_batches,
        "logs": log_lines[-200:],
        **group_alerts,
        **sla_alerts,
    }


def _empty_result(
    batch_size: int,
    log_lines: list[str] | None = None,
    *,
    excluded_not_in_transit: int = 0,
    job_id: str | None = None,
) -> dict[str, Any]:
    return {
        "jobId": job_id,
        "total": 0,
        "updated": 0,
        "skipped": 0,
        "empty": 0,
        "notFound": 0,
        "logCount": 0,
        "excludedNotInTransit": excluded_not_in_transit,
        "errors": [],
        "batchSize": batch_size,
        "batches": 0,
        "logs": (log_lines or [])[-200:],
    }


def _skipped_internal_batch_result(
    log_lines: list[str],
    reason: str,
) -> dict[str, Any]:
    return {
        "jobId": None,
        "total": 0,
        "updated": 0,
        "skipped": 0,
        "empty": 0,
        "notFound": 0,
        "logCount": 0,
        "errors": [],
        "batchSize": BATCH_SIZE,
        "batches": 0,
        "intervalSkipped": True,
        "skipReason": reason,
        "logs": log_lines[-200:],
    }
