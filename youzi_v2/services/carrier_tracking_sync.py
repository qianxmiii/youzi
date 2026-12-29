"""承运商轨迹同步：仅转运中(IN_TRANSIT)、按 vendor 串行、每批 10 单。"""

from __future__ import annotations
from .sync_coordination import serialized_sync, pending_rows, checkpointed_rows, retry_item

from pathlib import Path
from typing import Any, Callable

from ..db.carrier_tracking_logs_repository import CarrierTrackingLogsRepository
from ..db.code_tables_repository import CodeTablesRepository
from ..db.shipment_tracking_numbers_repository import ShipmentTrackingNumbersRepository
from ..db.shipments_repository import ShipmentsRepository
from ..db.tracking_freshness import FCL_CARRIER_NAME_ZH
from ..db.tracking_sync_jobs_repository import TrackingSyncJobsRepository
from .carrier_batch_schedule import (
    is_carrier_full_batch,
    record_carrier_batch_finished,
    should_run_scheduled_carrier_batch,
)
from .shipment_group_alerts import evaluate_groups_after_tracking_sync
from .shipment_sla_scan import evaluate_sla_after_tracking_sync
from .sync_log import make_sync_logger
from .tracking_time_writeback import recalculate_for_shipment
from ..carrier_tracking_entry import latest_from_logs
from ..last_mile_tracking import is_conwest_tracking_number, resolve_conwest_writeback
from .carrier_pod import is_senlei, pod_route_eligible
from .carrier_vendors import (
    BATCH_SIZE,
    build_vendor_maps,
    carrier_vendor_unassigned_reason,
    detect_platform,
    fetch_carrier_tracking_for_shipment_row,
    fetch_tracking_batch,
    fetch_tracking_one,
    fetch_txfba_batch_for_rows,
    fetch_wy_batch_for_rows,
    fetch_juren_batch_for_rows,
    fetch_haojie_batch_for_rows,
    fetch_olt_batch_for_rows,
    fetch_qiyun_batch_for_rows,
    fetch_yorky_batch_for_rows,
    load_vendors_config,
    resolve_vendor_chain_for_row,
    unpack_carrier_fetch,
    wy_should_update_carrier_order_no,
)

LogFn = Callable[[str], None]


@serialized_sync
def sync_carrier_tracking(
    shipments_repo: ShipmentsRepository,
    carrier_repo: CarrierTrackingLogsRepository,
    jobs_repo: TrackingSyncJobsRepository,
    config_path: Path,
    *,
    trigger: str = "manual",
    shipment_nos: list[str] | None = None,
    log: LogFn | None = None,
    tracking_numbers_repo: ShipmentTrackingNumbersRepository | None = None,
) -> dict[str, Any]:
    log_lines, out_log = make_sync_logger(log)
    if tracking_numbers_repo is None:
        tracking_numbers_repo = ShipmentTrackingNumbersRepository(shipments_repo._database)

    if trigger == "scheduled" and is_carrier_full_batch(shipment_nos):
        ok, skip_reason = should_run_scheduled_carrier_batch(shipments_repo._database)
        if not ok:
            out_log(f"[承运商轨迹] 跳过全库同步：{skip_reason}")
            return _skipped_carrier_batch_result(log_lines, skip_reason or "")

    job_id = jobs_repo.create_job("carrier", trigger)

    try:
        vendors = load_vendors_config(config_path)
    except (FileNotFoundError, ValueError) as exc:
        jobs_repo.finish_job(
            job_id,
            status="failed",
            total_shipments=0,
            updated_shipments=0,
            new_log_count=0,
            errors=[str(exc)],
        )
        raise

    vendor_by_name, vendor_by_id = build_vendor_maps(vendors)
    code_to_carrier_id = CodeTablesRepository(
        shipments_repo._database
    ).carrier_code_vendor_id_lookup()
    requested_nos = (
        len([s for s in shipment_nos if s and s.strip()]) if shipment_nos else 0
    )
    manual_scope = bool(shipment_nos)
    rows = pending_rows(
        lambda ids: shipments_repo.list_for_carrier_sync(
            ids if ids is not None else shipment_nos,
            include_delivered=manual_scope or ids is not None,
        ), lambda row: row['shipment_no'],
    )
    total = len(rows)
    excluded_not_in_transit = max(0, requested_nos - total) if manual_scope else 0
    if manual_scope:
        out_log(
            f"[承运商轨迹] 指定 {requested_nos} 单，可同步 {total} 单（含已签收）"
            + (
                f"，未匹配 {excluded_not_in_transit} 单"
                if excluded_not_in_transit
                else ""
            )
        )

    by_vendor: dict[str, list[dict[str, Any]]] = {}
    unassigned = 0
    skipped_fcl = 0
    skipped_missing_carrier = 0
    errors: list[str] = []
    for row in rows:
        carrier = (row.get("carrier_code") or "").strip()
        if not carrier:
            for _ in checkpointed_rows((row,), lambda item: item["shipment_no"]):
                skipped_missing_carrier += 1
            continue
        if row.get("is_fcl_carrier") or carrier == FCL_CARRIER_NAME_ZH:
            for _ in checkpointed_rows((row,), lambda item: item["shipment_no"]):
                skipped_fcl += 1
            continue
        chain = resolve_vendor_chain_for_row(
            row,
            vendor_by_name,
            vendor_by_id,
            code_to_carrier_id=code_to_carrier_id,
        )
        if not chain:
            unassigned += 1
            sn = row.get("shipment_no") or ""
            reason = carrier_vendor_unassigned_reason(carrier)
            err_line = f"未匹配承运商/{sn}: {reason}"
            errors.append(err_line)
            out_log(f"[承运商轨迹] {err_line}")
            continue
        vendor = chain[0]
        name = vendor["name"]
        by_vendor.setdefault(name, []).append(
            {**row, "_vendor": vendor, "_vendor_chain": chain}
        )

    updated = 0
    skipped = skipped_fcl + skipped_missing_carrier
    empty = 0
    not_found = 0
    log_count = 0
    updated_shipment_nos: list[str] = []
    vendor_stats: dict[str, dict[str, int]] = {}

    out_log(
        f"[承运商轨迹] 转运中 {total} 单，已匹配 vendor {total - unassigned - skipped} 单，未匹配 {unassigned} 单"
        + (f"，跳过整柜 {skipped_fcl} 单" if skipped_fcl else "")
        + (f"，跳过未填承运商 {skipped_missing_carrier} 单" if skipped_missing_carrier else "")
    )

    for vendor_name in sorted(by_vendor.keys()):
        group = by_vendor[vendor_name]
        vendor = vendor_by_name[vendor_name]
        v_stat = {"updated": 0, "newLogs": 0, "batches": 0}
        out_log(f"[承运商轨迹] vendor={vendor_name} 开始，{len(group)} 单")

        for i in range(0, len(group), BATCH_SIZE):
            batch = group[i : i + BATCH_SIZE]
            v_stat["batches"] += 1
            batch_label = f"{i + 1}-{i + len(batch)}/{len(group)}"
            out_log(f"[承运商轨迹] {vendor_name} 第 {v_stat['batches']} 批 ({batch_label})")

            platform = detect_platform(vendor)
            batch_nos = [r["shipment_no"] for r in batch]
            pod_states: dict[str, str] = {}
            pod_nos = {r["shipment_no"] for r in batch if is_senlei(vendor) and pod_route_eligible(r.get("route_status"))}
            if platform == "rtb56":
                tracking_map = {
                    sn: fetch_tracking_one(sn, vendor, pod_states=pod_states if sn in pod_nos else None)
                    for sn in batch_nos
                }
            elif platform == "txfba":
                tracking_map = fetch_txfba_batch_for_rows(batch, vendor, log=out_log)
            elif platform == "wy":
                tracking_map = fetch_wy_batch_for_rows(batch, vendor, log=out_log)
            elif platform == "yorky":
                tracking_map = fetch_yorky_batch_for_rows(batch, vendor, log=out_log)
            elif platform == "juren":
                tracking_map = fetch_juren_batch_for_rows(batch, vendor, log=out_log)
            elif platform == "qiyun":
                tracking_map = fetch_qiyun_batch_for_rows(batch, vendor, log=out_log)
            elif platform == "olt":
                tracking_map = fetch_olt_batch_for_rows(batch, vendor, log=out_log)
            elif platform == "haojie":
                tracking_map = fetch_haojie_batch_for_rows(batch, vendor, log=out_log)
            elif platform in ("topda", "huawell_cms"):
                tracking_map = fetch_tracking_batch(batch_nos, vendor, log=out_log)
            else:
                tracking_map = {sn: fetch_tracking_one(sn, vendor) for sn in batch_nos}

            for row in checkpointed_rows(batch, lambda row: row['shipment_no']):
                sn = row["shipment_no"]
                logs, err, carrier_id, outer_tn, all_tns = unpack_carrier_fetch(
                    tracking_map.get(sn, ([], "未返回", None, None, None))
                )
                vendor_chain = row.get("_vendor_chain") or [vendor]
                if not logs and len(vendor_chain) > 1:
                    for alt_vendor in vendor_chain[1:]:
                        alt_name = (alt_vendor.get("name") or "").strip() or "备用"
                        (
                            alt_logs,
                            alt_err,
                            alt_cid,
                            alt_tn,
                            alt_all,
                        ) = fetch_carrier_tracking_for_shipment_row(
                            row,
                            alt_vendor,
                            log=out_log,
                            pod_states=pod_states if sn in pod_nos and is_senlei(alt_vendor) else None,
                        )
                        if alt_logs:
                            out_log(
                                f"[承运商轨迹] {sn} 主系统「{vendor_name}」无轨迹，"
                                f"备用「{alt_name}」返回 {len(alt_logs)} 条"
                            )
                            logs = alt_logs
                            err = alt_err
                            carrier_id = alt_cid or carrier_id
                            outer_tn = alt_tn or outer_tn
                            all_tns = alt_all or all_tns
                            break
                        if alt_err:
                            out_log(
                                f"[承运商轨迹] {sn} 备用「{alt_name}」未命中：{alt_err}"
                            )
                if sn in pod_states:
                    shipments_repo.record_pod_status(sn, row.get("carrier_code"), pod_states[sn])
                cid = (carrier_id or "").strip()
                if cid:
                    existing_cid = (row.get("carrier_id") or "").strip()
                    if not existing_cid:
                        if shipments_repo.set_carrier_id_if_empty(sn, cid):
                            row["carrier_id"] = cid
                    elif (
                        platform == "wy"
                        and wy_should_update_carrier_order_no(existing_cid, cid, sn)
                        and shipments_repo.set_carrier_id(sn, cid)
                    ):
                        out_log(
                            f"[承运商轨迹] {sn} 更正承运商单号 {existing_cid} → {cid}"
                        )
                        row["carrier_id"] = cid
                tn = (outer_tn or "").strip()
                ctns_raw = row.get("ctns")
                try:
                    ctns_val = int(ctns_raw) if ctns_raw is not None else None
                except (TypeError, ValueError):
                    ctns_val = None
                conwest_nums: list[str] | None = None
                if tn and is_conwest_tracking_number(tn) and ctns_val and ctns_val > 1:
                    main_cw, conwest_nums = resolve_conwest_writeback(tn, ctns_val)
                    if main_cw:
                        tn = main_cw
                if tn:
                    if platform == "topda" or is_conwest_tracking_number(tn):
                        if shipments_repo.set_tracking_number(sn, tn):
                            row["tracking_number"] = tn
                    elif not (row.get("tracking_number") or "").strip():
                        if shipments_repo.set_tracking_number_if_empty(sn, tn):
                            row["tracking_number"] = tn
                if conwest_nums and len(conwest_nums) > 1:
                    n = tracking_numbers_repo.replace_for_shipment(sn, tn, conwest_nums)
                    if n:
                        out_log(
                            f"[承运商轨迹] {sn} Conwest 追踪号 {n} 条"
                            f"（{conwest_nums[0]}～{conwest_nums[-1]}）"
                        )
                elif platform in ("topda", "common_pack", "huawell_cms") and all_tns:
                    main_tn = tn or (all_tns[0] if all_tns else "")
                    n = tracking_numbers_repo.replace_for_shipment(sn, main_tn, all_tns)
                    if n:
                        out_log(f"[承运商轨迹] {sn} 追踪号表 {n} 条（主单 {main_tn}）")
                bill_hint = (row.get("carrier_id") or "").strip()
                if err:
                    retry_item()
                    err_line = f"{vendor_name}/{sn}: {err}"
                    errors.append(err_line)
                    out_log(f"[承运商轨迹] 失败 {err_line}")
                    not_found += 1
                    continue
                latest_time, latest_desc = latest_from_logs(logs)
                stored_time = row.get("latest_carrier_time") or ""
                stored_desc = row.get("latest_carrier_desc") or ""

                if not logs:
                    empty += 1
                    hint = f" billNo={bill_hint}" if bill_hint else ""
                    out_log(f"[承运商轨迹] {sn} API 无轨迹{hint}")
                else:
                    out_log(
                        f"[承运商轨迹] {sn} 返回 {len(logs)} 条"
                        + (f" billNo={bill_hint}" if bill_hint else "")
                    )

                recon = carrier_repo.reconcile_logs_for_shipment(
                    sn,
                    vendor_name,
                    row.get("carrier_code") or "",
                    logs,
                )
                inserted = int(recon["inserted"])
                deleted = int(recon["deleted"])
                unchanged = bool(recon["unchanged"])
                log_count += inserted
                v_stat["newLogs"] += inserted

                summary_same = latest_time == stored_time and latest_desc == stored_desc
                writeback = (
                    recalculate_for_shipment(
                        shipments_repo._database, shipment_no=sn, carrier_only=True, log=out_log,
                    )
                    if logs else {}
                )
                signed_written = "signed_time" in writeback.get("applied", [])
                if unchanged and summary_same:
                    if signed_written:
                        updated += 1
                        updated_shipment_nos.append(sn)
                        v_stat["updated"] += 1
                    else:
                        skipped += 1
                    continue

                if deleted:
                    out_log(f"[承运商轨迹] {sn} 对齐：删除本地多余 {deleted} 条")
                if inserted:
                    out_log(f"[承运商轨迹] {sn} 对齐：写入 {inserted} 条")

                count = carrier_repo.count_by_shipment_no(sn)
                shipments_repo.update_carrier_tracking_summary(
                    sn,
                    latest_time,
                    latest_desc,
                    log_count=count,
                    carrier_id=cid or None,
                    tracking_number=tn or None,
                )
                updated += 1
                updated_shipment_nos.append(sn)
                v_stat["updated"] += 1

        vendor_stats[vendor_name] = v_stat
        out_log(
            f"[承运商轨迹] vendor={vendor_name} 完成，"
            f"更新 {v_stat['updated']} 单，新增 {v_stat['newLogs']} 条"
        )

    status = "failed" if errors and updated == 0 else ("partial" if errors else "success")
    jobs_repo.finish_job(
        job_id,
        status=status,
        total_shipments=total,
        updated_shipments=updated,
        new_log_count=log_count,
        skipped=skipped,
        empty_count=empty,
        not_found=not_found + unassigned,
        errors=errors,
        summary={"vendors": vendor_stats, "unassigned": unassigned},
    )
    if is_carrier_full_batch(shipment_nos) and status in ("success", "partial"):
        record_carrier_batch_finished(shipments_repo._database)

    out_log(
        f"[承运商轨迹] 全部完成：转运中 {total} 单，更新 {updated} 单，"
        f"新增 {log_count} 条，跳过 {skipped}，无轨迹 {empty}，"
        f"失败/未匹配 {not_found + unassigned}"
    )
    for err_line in errors[:20]:
        out_log(f"[承运商轨迹] 错误明细 {err_line}")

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
        "notFound": not_found + unassigned,
        "logCount": log_count,
        "errors": list(dict.fromkeys(errors))[:20],
        "errorCount": len(errors),
        "batchSize": BATCH_SIZE,
        "batches": sum(v["batches"] for v in vendor_stats.values()),
        "unassigned": unassigned,
        "excludedNotInTransit": excluded_not_in_transit,
        "vendorStats": vendor_stats,
        "logs": log_lines[-200:],
        **group_alerts,
        **sla_alerts,
    }


def _skipped_carrier_batch_result(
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
        "unassigned": 0,
        "excludedNotInTransit": 0,
        "vendorStats": {},
        "intervalSkipped": True,
        "skipReason": reason,
        "logs": log_lines[-200:],
    }
