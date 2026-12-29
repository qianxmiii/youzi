"""从 DPS 同步运单至本地 shipments 表。"""

from __future__ import annotations

from math import isfinite
import sqlite3
import threading
from ..db.datetime_util import now_str
from .sync_coordination import runtime
from .sync_coordination import serialized_sync
from pathlib import Path
from typing import Any, Callable

from ..db.code_tables_repository import CodeTablesRepository
from ..db.shipment_order_status import PREPORT_DPS_REFRESH_STATUSES
from ..db.shipment_sla import SLA_DELIVERED_ROUTE_STATUS
from ..db.shipments_repository import ShipmentsRepository
from .bills_of_lading import record_bill_route_nodes
from .shipment_dps_mapper import dps_row_route_info, dps_row_to_shipment, extract_dps_money, map_dps_payment_status
from .shipment_dps_sync_fields import filter_dps_payload, get_dps_sync_fields_config
from .shipment_dps_sync_schedule import should_run_scheduled_dps_sync
from .shipment_dps_sync_settings import (
    DpsSyncVariant,
    get_shipment_dps_sync_settings,
    record_shipment_dps_sync_finished,
)
from .shipment_query_config import (
    QUERY_BY_PERSON_KEY,
    QUERY_BY_PERSON_PICKUP_KEY,
    QUERY_BY_PERSON_WAREHOUSED_KEY,
    PersonQueryTimeRange,
    normalize_shipment_nos,
    query_shipments_by_order,
    query_shipments_by_person,
    resolve_transit_time_range,
    shipment_odd,
    today_transit_time_range,
)

_DPS_SYNC_LOG_LABEL: dict[DpsSyncVariant, str] = {
    "default": "DPS运单同步",
    "pickup": "DPS提货中运单同步",
    "warehoused": "DPS已入仓运单同步",
}

_DPS_SYNC_PERSON_KEY: dict[DpsSyncVariant, str] = {
    "default": QUERY_BY_PERSON_KEY,
    "pickup": QUERY_BY_PERSON_PICKUP_KEY,
    "warehoused": QUERY_BY_PERSON_WAREHOUSED_KEY,
}
from .shipment_route_status_exception import apply_customs_exception_from_route_status
from .shipment_sla_scan import maybe_resolve_alerts_after_delivery

LogFn = Callable[[str], None]

_lock = threading.Lock()
_BY_ORDER_CHUNK_SIZE = 50
_MAX_BY_ORDER_NOS = 200


def _maybe_backfill_payment_status(
    filtered: dict[str, Any],
    *,
    payload: dict[str, Any],
    existing: dict[str, Any] | None,
    is_new: bool,
) -> dict[str, Any]:
    """DPS 付款状态：空值回填；本地未付款时允许升为已付款；本地已付款不覆盖。"""
    if filtered.get("receivable_cny") is not None and not isfinite(filtered["receivable_cny"]):
        filtered.pop("receivable_cny")
    if is_new or existing is None:
        return filtered
    # 即使更换同步白名单，也不能将已付款降级。
    filtered.pop("payment_status", None)
    dps_ps = (payload.get("payment_status") or "").strip().upper()
    if dps_ps not in ("PAID", "UNPAID"):
        return filtered
    local_ps = (existing.get("paymentStatus") or "").strip().upper()
    if local_ps == "PAID":
        return filtered
    if not local_ps or (local_ps == "UNPAID" and dps_ps == "PAID"):
        return {**filtered, "payment_status": dps_ps}
    return filtered


def _resolve_channel_code(
    payload: dict[str, Any],
    *,
    dps_row: dict[str, Any],
    code_tables: CodeTablesRepository,
) -> dict[str, Any]:
    """若配置了 dps_channel_name，将 DPS channelCode/channelName 映射为本地 code。"""
    candidates: list[str] = []
    for key in ("channel_code",):
        val = (payload.get(key) or "").strip()
        if val:
            candidates.append(val)
    for key in ("channelCode", "channelName", "DPS_channelName"):
        raw = dps_row.get(key)
        if raw is None:
            continue
        text = str(raw).strip()
        if text and text not in candidates:
            candidates.append(text)
    for name in candidates:
        mapped = code_tables.lookup_channel_code_by_dps_name(name)
        if mapped:
            return {**payload, "channel_code": mapped}
    return payload


def _upsert_dps_rows(
    shipments_repo: ShipmentsRepository,
    rows: list[Any],
    *,
    log: LogFn | None = None,
    config_path: Path | None = None,
    create_results: dict[str, tuple[str, str]] | None = None,
) -> dict[str, Any]:
    database = shipments_repo._database
    code_tables = CodeTablesRepository(database)
    field_cfg = get_dps_sync_fields_config()
    created = 0
    updated = 0
    unchanged = 0
    failed = 0
    customs_opened = 0
    customs_closed = 0
    errors: list[str] = []
    from .commerce_marks import load_catalog, normalize_remote_marks, migrate_legacy_catalog
    import json
    migrate_legacy_catalog(database,config_path)
    catalog = load_catalog(database,include_inactive=True)

    for row in rows:
        if not isinstance(row, dict):
            failed += 1
            continue
        shipment_no = shipment_odd(row)
        try:
            payload = dps_row_to_shipment(row)
            if not payload:
                failed += 1
                continue
            payload = _resolve_channel_code(payload, dps_row=row, code_tables=code_tables)
            shipment_no = str(payload.get("shipment_no") or "").strip()
            existing = shipments_repo.get_by_shipment_no(shipment_no)
            is_new = existing is None
            if create_results is not None and not is_new:
                create_results[shipment_no] = ("existing", "已存在，跳过")
                continue
            filtered = filter_dps_payload(payload, is_new=is_new, config=field_cfg)
            filtered = _maybe_backfill_payment_status(
                filtered,
                payload=payload,
                existing=existing,
                is_new=is_new,
            )
            marks=normalize_remote_marks(row,catalog)
            if marks is not None:
                filtered['commerce_mark_ids']=json.dumps([m['id'] for m in marks])
                filtered['commerce_marks']=json.dumps(marks,ensure_ascii=False)
            before_id = None if is_new else existing["id"]
            if create_results is None:
                result_row, was_created = shipments_repo.upsert_by_shipment_no(filtered)
            else:
                # 单票新增可能在 DPS 查询期间完成，唯一键冲突时绝不转为更新。
                if not filtered.get("status_code"):
                    filtered["status_code"] = "0"
                try:
                    result_row = shipments_repo.insert_row(filtered)
                except sqlite3.IntegrityError:
                    if not shipments_repo.get_by_shipment_no(shipment_no):
                        raise
                    create_results[shipment_no] = ("existing", "已存在，跳过")
                    continue
                was_created = True
                create_results[shipment_no] = ("created", "已新增并同步")
            ctx = runtime.get()
            if (ctx and ctx.step["key"] in ("pickup", "warehoused", "transit")
                    and payload.get("payment_status") == "UNPAID"
                    and filtered.get("receivable_cny") is not None):
                ctx.step.setdefault("paymentCovered", []).append(result_row["id"])
            if isinstance(row.get("params"), dict):
                record_bill_route_nodes(database, shipment_no, [dps_row_route_info(row["params"])])
            if was_created:
                created += 1
            elif before_id and result_row.get("updatedTime") == existing.get(
                "updatedTime"
            ):
                unchanged += 1
            else:
                updated += 1

            # 本次写入了 route_status 用新值；否则用库中当前明细状态（如 DPS 100 被跳过）
            if "route_status" in filtered:
                route_for_exc = filtered.get("route_status")
            else:
                route_for_exc = result_row.get("routeStatus")
            exc_result = apply_customs_exception_from_route_status(
                database,
                shipment_no,
                route_for_exc if isinstance(route_for_exc, str) else None,
            )
            if exc_result.get("action") == "opened":
                customs_opened += 1
            elif exc_result.get("action") == "closed":
                customs_closed += 1
            if (
                isinstance(route_for_exc, str)
                and route_for_exc.strip().upper() == SLA_DELIVERED_ROUTE_STATUS
            ):
                maybe_resolve_alerts_after_delivery(
                    database,
                    result_row["id"],
                    shipment_no=shipment_no,
                    log=log,
                )
        except Exception as exc:
            failed += 1
            sn = shipment_no or "?"
            if create_results is not None:
                if create_results.get(sn, ("", ""))[0] == "created":
                    create_results[sn] = ("failed", "已新增，关联信息同步失败，请更新选中运单")
                else:
                    create_results[sn] = ("failed", "运单数据解析或写入失败")
            if len(errors) < 20:
                errors.append(f"{sn}: {exc}")
            if log:
                log(f"[DPS运单同步] 失败 {sn}: {exc}")

    return {
        "created": created,
        "updated": updated,
        "unchanged": unchanged,
        "failed": failed,
        "customsExceptionOpened": customs_opened,
        "customsExceptionClosed": customs_closed,
        "errors": errors,
    }


@serialized_sync
def create_missing_shipments(repo: ShipmentsRepository, config_path: Path, nos: list[str]):
    existing = repo.existing_shipment_nos(nos)
    pending = [no for no in nos if no not in existing]
    results = {no: ("existing", "已存在，跳过") for no in existing}
    if pending:
        parsed, error = query_shipments_by_order(pending, config_path)
        if error or parsed is None:
            raise ValueError("DPS 查询失败，请检查配置与登录状态后重试")
        # 查询可能命中关联单号或客户单号，只接受本批请求的运单号。
        requested = set(pending)
        rows = {}
        for row in parsed.get("rows") or []:
            if isinstance(row, dict):
                no = shipment_odd(row).upper()
                if no in requested:
                    rows.setdefault(no, {**row, "odd": no})
                    results[no] = ("failed", "DPS 运单数据不完整")
        if rows:
            _upsert_dps_rows(repo, list(rows.values()), config_path=config_path, create_results=results)
    return [{"shipmentNo": no, "kind": kind, "message": message}
            for no in nos for kind, message in [results.get(no, ("failed", "DPS 未找到该运单"))]]


def _chunk_shipment_nos(shipment_nos: list[str], size: int) -> list[list[str]]:
    return [shipment_nos[i : i + size] for i in range(0, len(shipment_nos), size)]


_UNPAID_SQL = """
    UPPER(TRIM(COALESCE(payment_status, ''))) IN ('', 'UNPAID')
    AND UPPER(TRIM(COALESCE(status_code, ''))) NOT IN ('4', 'CANCELLED', 'CANCELED', '已取消')
    AND TRIM(shipment_no) <> ''
"""


@serialized_sync
def sync_unpaid_shipments(shipments_repo: ShipmentsRepository, config_path: Path, *,
                          log: LogFn | None = None) -> dict[str, Any]:
    """跨日期补查未付款，按批次提交并续跑。只写财务字段，不走整票 upsert。"""
    db = shipments_repo._database
    ctx = runtime.get()
    step = ctx.step if ctx else {}
    covered = getattr(ctx, "payment_covered", set())
    with db.lock:
        eligible = dict(db.conn.execute(
            f"SELECT id, shipment_no FROM shipments WHERE {_UNPAID_SQL} ORDER BY shipment_no"
        ).fetchall())
    candidates = step.setdefault("candidates", [sid for sid in eligible if sid not in covered])
    done = set(step.get("completed", []))
    done.update(sid for sid in candidates if sid not in eligible or sid in covered)
    pending = {eligible[sid]: sid for sid in candidates if sid not in done}
    stats = dict(total=len(pending), covered=len(covered.intersection(eligible)), updated=0,
                 paid=0, unchanged=0, failed=0, notFound=0, invalid=0)
    step["completed"] = sorted(done)
    if ctx:
        ctx.save()
    for chunk in _chunk_shipment_nos(list(pending), _BY_ORDER_CHUNK_SIZE):
        parsed, error = query_shipments_by_order(chunk, config_path)
        if error or not parsed:
            return {**stats, "error": "付款查询失败，请继续本轮同步"}
        returned = {}
        for row in parsed.get("rows") or []:
            if isinstance(row, dict):
                sn = shipment_odd(row)
                if sn in chunk:
                    # 返回重复单号时无法确认唯一财务记录。
                    returned[sn] = None if sn in returned else row
        with db.lock, db.conn:
            for sn in chunk:
                sid = pending[sn]
                row = returned.get(sn)
                if sn not in returned:
                    stats["notFound"] += 1
                    continue
                if not row:
                    stats["failed"] += 1
                    continue
                params = row.get("params") if isinstance(row.get("params"), dict) else {}
                amount = extract_dps_money(row, params, "receivable")
                if amount is not None and not isfinite(amount):
                    amount = None
                status = map_dps_payment_status(row.get("clientVerifyStatus"))
                if not status:
                    stats["invalid"] += 1
                    continue
                cur = db.conn.execute(f"""
                    UPDATE shipments SET payment_status = ?, receivable_cny = COALESCE(?, receivable_cny),
                        updated_time = ?
                    WHERE id = ? AND shipment_no = ? AND {_UNPAID_SQL}
                      AND (payment_status IS NOT ? OR (? IS NOT NULL AND receivable_cny IS NOT ?))
                """, (status, amount, now_str(), sid, sn, status, amount, amount))
                if cur.rowcount:
                    stats["updated"] += 1
                    stats["paid"] += int(status == "PAID")
                else:
                    stats["unchanged"] += 1
                done.add(sid)
        step["completed"] = sorted(done)
        if ctx:
            ctx.save()
        if log:
            log(f"付款核对：已处理 {len(done)} / {len(candidates)}")
    return stats


@serialized_sync
def run_shipment_dps_sync_by_order(
    shipments_repo: ShipmentsRepository,
    config_path: Path,
    shipment_nos: list[str] | str,
    *,
    log: LogFn | None = None,
) -> dict[str, Any]:
    """按运单号从 shipment_queryByOrder 拉取并 upsert。"""

    def out(msg: str) -> None:
        if log:
            log(msg)

    nos = normalize_shipment_nos(shipment_nos)
    if not nos:
        return {
            "skipped": True,
            "reason": "运单号不能为空",
            "total": 0,
            "created": 0,
            "updated": 0,
            "failed": 0,
        }
    if len(nos) > _MAX_BY_ORDER_NOS:
        return {
            "skipped": True,
            "reason": f"单次最多 {_MAX_BY_ORDER_NOS} 个运单号",
            "total": 0,
            "created": 0,
            "updated": 0,
            "failed": 0,
        }

    if not _lock.acquire(blocking=False):
        out("[DPS运单同步] 跳过：上一轮仍在进行")
        return {
            "skipped": True,
            "reason": "DPS 运单同步进行中",
            "total": 0,
            "created": 0,
            "updated": 0,
            "failed": 0,
        }

    try:
        out(f"[DPS运单同步] 按单号开始，共 {len(nos)} 个")
        all_rows: list[dict[str, Any]] = []
        pages = 0
        remote_total = 0

        for chunk in _chunk_shipment_nos(nos, _BY_ORDER_CHUNK_SIZE):
            parsed, err = query_shipments_by_order(chunk, config_path)
            if err:
                out(f"[DPS运单同步] 失败：{err}")
                return {
                    "skipped": False,
                    "error": err,
                    "total": 0,
                    "created": 0,
                    "updated": 0,
                    "failed": 0,
                }
            assert parsed is not None
            chunk_rows = [r for r in (parsed.get("rows") or []) if isinstance(r, dict)]
            all_rows.extend(chunk_rows)
            pages += int(parsed.get("pages") or 0)
            remote_total += int(parsed.get("total") or len(chunk_rows))

        returned_nos = {shipment_odd(r) for r in all_rows if shipment_odd(r)}
        not_found_nos = [n for n in nos if n not in returned_nos]

        stats = _upsert_dps_rows(shipments_repo, all_rows, log=log, config_path=config_path)
        out(
            f"[DPS运单同步] 按单号完成 remote={remote_total} 写入="
            f"{stats['created'] + stats['updated']} 新增={stats['created']} "
            f"更新={stats['updated']} 无变化={stats['unchanged']} 失败={stats['failed']} "
            f"未返回={len(not_found_nos)}"
        )
        return {
            "skipped": False,
            "remoteTotal": remote_total,
            "total": len(all_rows),
            "notFound": len(not_found_nos),
            "notFoundNos": not_found_nos[:50],
            "pages": pages,
            **stats,
        }
    finally:
        _lock.release()


@serialized_sync
def run_shipment_dps_sync_preport_active(
    shipments_repo: ShipmentsRepository,
    config_path: Path,
    *,
    log: LogFn | None = None,
) -> dict[str, Any]:
    """港前全部更新：已下单、提货中、已入仓，按运单号走 shipment_queryByOrder。"""

    def out(msg: str) -> None:
        if log:
            log(msg)

    nos = shipments_repo.list_shipment_nos_by_status_codes(
        sorted(PREPORT_DPS_REFRESH_STATUSES)
    )
    empty = {
        "skipped": False,
        "remoteTotal": 0,
        "total": 0,
        "created": 0,
        "updated": 0,
        "unchanged": 0,
        "failed": 0,
        "notFound": 0,
        "notFoundNos": [],
        "pages": 0,
        "errors": [],
    }
    if not nos:
        return {
            **empty,
            "skipped": True,
            "reason": "没有已下单、提货中或已入仓的运单",
        }

    if not _lock.acquire(blocking=False):
        out("[DPS运单同步] 跳过港前全部更新：上一轮仍在进行")
        return {**empty, "skipped": True, "reason": "DPS 运单同步进行中"}

    created = updated = unchanged = failed = pages = remote_total = 0
    not_found_nos: list[str] = []
    errors: list[str] = []
    try:
        out(f"[DPS运单同步] 港前全部更新开始，共 {len(nos)} 单（已下单/提货中/已入仓）")
        for chunk in _chunk_shipment_nos(nos, _BY_ORDER_CHUNK_SIZE):
            parsed, err = query_shipments_by_order(chunk, config_path)
            if err:
                out(f"[DPS运单同步] 港前全部更新失败：{err}")
                return {
                    **empty,
                    "error": err,
                    "remoteTotal": remote_total,
                    "total": created + updated + unchanged + failed,
                    "created": created,
                    "updated": updated,
                    "unchanged": unchanged,
                    "failed": failed,
                    "notFound": len(not_found_nos),
                    "notFoundNos": not_found_nos[:50],
                    "pages": pages,
                    "errors": errors,
                }
            assert parsed is not None
            chunk_rows = [r for r in (parsed.get("rows") or []) if isinstance(r, dict)]
            pages += int(parsed.get("pages") or 0)
            remote_total += int(parsed.get("total") or len(chunk_rows))
            returned_nos = {shipment_odd(r) for r in chunk_rows if shipment_odd(r)}
            not_found_nos.extend(n for n in chunk if n not in returned_nos)
            stats = _upsert_dps_rows(shipments_repo, chunk_rows, log=log, config_path=config_path)
            created += int(stats["created"])
            updated += int(stats["updated"])
            unchanged += int(stats["unchanged"])
            failed += int(stats["failed"])
            for item in stats.get("errors") or []:
                if len(errors) < 20:
                    errors.append(str(item))
        out(
            f"[DPS运单同步] 港前全部更新完成 本地={len(nos)} remote={remote_total} "
            f"新增={created} 更新={updated} 无变化={unchanged} "
            f"失败={failed} 未返回={len(not_found_nos)}"
        )
        return {
            "skipped": False,
            "remoteTotal": remote_total,
            "total": len(nos),
            "created": created,
            "updated": updated,
            "unchanged": unchanged,
            "failed": failed,
            "notFound": len(not_found_nos),
            "notFoundNos": not_found_nos[:50],
            "pages": pages,
            "errors": errors,
        }
    finally:
        _lock.release()


@serialized_sync
def run_shipment_dps_sync_batch(
    shipments_repo: ShipmentsRepository,
    config_path: Path,
    *,
    transit_time_start: str | None = None,
    transit_time_end: str | None = None,
    force: bool = False,
    trigger: str = "manual",
    log: LogFn | None = None,
    variant: DpsSyncVariant = "default",
) -> dict[str, Any]:
    database = shipments_repo._database
    log_tag = _DPS_SYNC_LOG_LABEL[variant]

    def out(msg: str) -> None:
        if log:
            log(msg)

    if not force:
        ok, reason = should_run_scheduled_dps_sync(database, variant=variant)
        if not ok:
            out(f"[{log_tag}] 跳过：{reason}")
            return {
                "skipped": True,
                "reason": reason,
                "total": 0,
                "created": 0,
                "updated": 0,
                "failed": 0,
            }

    if not _lock.acquire(blocking=False):
        out(f"[{log_tag}] 跳过：上一轮 DPS 运单同步仍在进行")
        return {
            "skipped": True,
            "reason": "DPS 运单同步进行中",
            "total": 0,
            "created": 0,
            "updated": 0,
            "failed": 0,
        }

    try:
        return _run_shipment_dps_sync_locked(
            shipments_repo,
            config_path,
            database,
            transit_time_start=transit_time_start,
            transit_time_end=transit_time_end,
            force=force,
            trigger=trigger,
            log=log,
            variant=variant,
        )
    finally:
        _lock.release()


def _run_shipment_dps_sync_locked(
    shipments_repo: ShipmentsRepository,
    config_path: Path,
    database: Any,
    *,
    transit_time_start: str | None,
    transit_time_end: str | None,
    force: bool,
    trigger: str,
    log: LogFn | None,
    variant: DpsSyncVariant,
    time_range: PersonQueryTimeRange | None = None,
) -> dict[str, Any]:
    log_tag = _DPS_SYNC_LOG_LABEL[variant]
    person_key = _DPS_SYNC_PERSON_KEY[variant]

    def out(msg: str) -> None:
        if log:
            log(msg)

    settings = get_shipment_dps_sync_settings(database)
    start, end = resolve_transit_time_range(
        transit_time_start if transit_time_start is not None else settings.transit_time_start,
        transit_time_end if transit_time_end is not None else settings.transit_time_end,
    )

    range_hint = f"，timeRange={time_range}" if time_range else ""
    out(f"[{log_tag}] 开始 {start} ~ {end}（触发：{trigger}{range_hint}）")
    parsed, err = query_shipments_by_person(
        config_path,
        transit_time_start=start,
        transit_time_end=end,
        block_key=person_key,
        time_range=time_range,
    )
    if err:
        out(f"[{log_tag}] 失败：{err}")
        return {
            "skipped": False,
            "error": err,
            "transitTimeStart": start,
            "transitTimeEnd": end,
            "total": 0,
            "created": 0,
            "updated": 0,
            "failed": 0,
        }
    assert parsed is not None
    rows = list(parsed.get("rows") or [])
    total = int(parsed.get("total") or len(rows))
    stats = _upsert_dps_rows(shipments_repo, rows, log=log, config_path=config_path)
    out(
        f"[{log_tag}] 完成 remote={total} 写入={stats['created'] + stats['updated']} "
        f"新增={stats['created']} 更新={stats['updated']} "
        f"无变化={stats['unchanged']} 失败={stats['failed']}"
    )
    if trigger == "scheduled" or force:
        record_shipment_dps_sync_finished(database, variant=variant)
    return {
        "skipped": False,
        "transitTimeStart": start,
        "transitTimeEnd": end,
        "remoteTotal": total,
        "total": len(rows),
        "pages": int(parsed.get("pages") or 0),
        **stats,
    }


_DPS_SYNC_ALL_ORDER: tuple[tuple[DpsSyncVariant, str], ...] = (
    ("pickup", "提货中"),
    ("warehoused", "已入仓"),
    ("default", "在途"),
)

# 港前「同步今天」：仅提货中 + 已入仓（均 orderTime）；在途走港后同步今天
_DPS_SYNC_TODAY_PREPORT_ORDER: tuple[tuple[DpsSyncVariant, str], ...] = (
    ("pickup", "提货中"),
    ("warehoused", "已入仓"),
)


@serialized_sync
def run_shipment_dps_sync_all(
    shipments_repo: ShipmentsRepository,
    config_path: Path,
    *,
    transit_time_start: str | None = None,
    transit_time_end: str | None = None,
    log: LogFn | None = None,
) -> dict[str, Any]:
    """依次同步提货中、已入仓、在途。整段共用一把锁，某一步失败仍继续下一步。"""

    def out(msg: str) -> None:
        if log:
            log(msg)

    if not _lock.acquire(blocking=False):
        out("[DPS运单同步] 跳过：上一轮 DPS 运单同步仍在进行")
        return {
            "skipped": True,
            "reason": "DPS 运单同步进行中",
            "steps": [],
        }

    database = shipments_repo._database
    try:
        out("[DPS运单同步] 开始依次同步：提货中 → 已入仓 → 在途")
        steps: list[dict[str, Any]] = []
        for variant, label in _DPS_SYNC_ALL_ORDER:
            result = _run_shipment_dps_sync_locked(
                shipments_repo,
                config_path,
                database,
                transit_time_start=transit_time_start,
                transit_time_end=transit_time_end,
                force=True,
                trigger="manual",
                log=log,
                variant=variant,
            )
            steps.append({"label": label, **result})
        return {"skipped": False, "steps": steps}
    finally:
        _lock.release()


@serialized_sync
def run_shipment_dps_sync_today_pickup_and_warehoused(
    shipments_repo: ShipmentsRepository,
    config_path: Path,
    *,
    log: LogFn | None = None,
) -> dict[str, Any]:
    """港前「同步今天」：当天范围内依次同步提货中、已入仓（均 orderTime）。"""

    def out(msg: str) -> None:
        if log:
            log(msg)

    start, end = today_transit_time_range()
    if not _lock.acquire(blocking=False):
        out("[DPS运单同步] 跳过：上一轮 DPS 运单同步仍在进行")
        return {
            "skipped": True,
            "reason": "DPS 运单同步进行中",
            "transitTimeStart": start,
            "transitTimeEnd": end,
            "steps": [],
        }

    database = shipments_repo._database
    try:
        out(
            f"[DPS运单同步] 港前同步今天开始：提货中 → 已入仓"
            f"（orderTime {start} ~ {end}）"
        )
        steps: list[dict[str, Any]] = []
        for variant, label in _DPS_SYNC_TODAY_PREPORT_ORDER:
            result = _run_shipment_dps_sync_locked(
                shipments_repo,
                config_path,
                database,
                transit_time_start=start,
                transit_time_end=end,
                force=True,
                trigger="manual",
                log=log,
                variant=variant,
                time_range="order",
            )
            steps.append({"label": label, **result})
        return {
            "skipped": False,
            "transitTimeStart": start,
            "transitTimeEnd": end,
            "steps": steps,
        }
    finally:
        _lock.release()


# 兼容旧名
run_shipment_dps_sync_today_warehoused_and_transit = (
    run_shipment_dps_sync_today_pickup_and_warehoused
)


def run_shipment_dps_sync_today_transit(
    shipments_repo: ShipmentsRepository,
    config_path: Path,
    *,
    log: LogFn | None = None,
) -> dict[str, Any]:
    """在途/港后「同步今天」：当天 transitTimeDateRange，仅 queryByPerson 在途。"""
    start, end = today_transit_time_range()
    return run_shipment_dps_sync_batch(
        shipments_repo,
        config_path,
        transit_time_start=start,
        transit_time_end=end,
        force=True,
        trigger="manual",
        log=log,
        variant="default",
    )


def run_shipment_dps_sync_batch_pickup(
    shipments_repo: ShipmentsRepository,
    config_path: Path,
    **kwargs: Any,
) -> dict[str, Any]:
    return run_shipment_dps_sync_batch(
        shipments_repo, config_path, variant="pickup", **kwargs
    )


def run_shipment_dps_sync_batch_warehoused(
    shipments_repo: ShipmentsRepository,
    config_path: Path,
    **kwargs: Any,
) -> dict[str, Any]:
    return run_shipment_dps_sync_batch(
        shipments_repo, config_path, variant="warehoused", **kwargs
    )
