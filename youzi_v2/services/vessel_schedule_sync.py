"""船期挂靠批量同步（按库内船公司 + 船舶代码）。"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from ..db.vessel_schedules_repository import VesselSchedulesRepository
from .maritime_schedule import fetch_vessel_schedule, resolve_schedule_provider
from . import sync_coordination as coordination
from .port_code_resolve import PortCodeResolver

LogFn = Callable[[str], None]
_SCHEDULE_DATES = ("etd", "atd", "eta", "ata")

_LOG_DIR = Path(__file__).resolve().parents[1] / "logs"


def _append_schedule_sync_log(line: str) -> None:
    try:
        _LOG_DIR.mkdir(parents=True, exist_ok=True)
        day = datetime.now().strftime("%Y-%m-%d")
        path = _LOG_DIR / f"vessel-schedule-sync-{day}.log"
        with path.open("a", encoding="utf-8") as f:
            f.write(f"{line}\n")
    except OSError:
        pass


def make_schedule_sync_logger(extra: LogFn | None = None) -> tuple[list[str], LogFn]:
    lines: list[str] = []

    def out_log(msg: str) -> None:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"[{ts}] {msg}"
        lines.append(line)
        print(line, flush=True)
        _append_schedule_sync_log(line)
        if extra is not None:
            extra(line)

    return lines, out_log


def sync_one_vessel_schedule(
    repo: VesselSchedulesRepository,
    shipping_company: str,
    vessel_code: str,
    *,
    period: int = 28,
    notes: str | None = None,
) -> dict[str, Any]:
    """从船公司接口拉取单船挂靠并 upsert。"""
    parsed = fetch_vessel_schedule(
        shipping_company,
        vessel_code,
        period=period,
    )
    notes_val = (notes or "").strip() or str(parsed.get("notes") or "")
    detail, created = repo.upsert_from_import(
        vessel_voyage=str(parsed["vesselVoyage"]),
        port_calls=parsed.get("portCalls") or [],
        notes=notes_val,
        vessel_name=parsed.get("vesselName"),
        voyage_no=parsed.get("voyageNo"),
        vessel_code=parsed.get("vesselCode") or vessel_code.strip().upper(),
        shipping_company=parsed.get("shippingCompany"),
        match_by_carrier=True,
    )
    return {
        "voyage": detail,
        "created": created,
        "source": parsed.get("source"),
        "portCount": len(detail.get("portCalls") or []),
    }


def sync_all_vessel_schedules(
    repo: VesselSchedulesRepository,
    *,
    period: int = 28,
    log: LogFn | None = None,
) -> dict[str, Any]:
    """同步库内所有已配置船公司 + 船舶代码的航次挂靠（按承运商去重）。"""
    log_lines, out_log = make_schedule_sync_logger(log)
    targets = repo.list_carrier_sync_targets()
    skipped_incomplete = repo.count_voyages_missing_carrier()

    synced = created = updated = failed = skipped_unsupported = 0
    errors: list[dict[str, str]] = []

    out_log(f"[船期同步] 开始全库同步：{len(targets)} 条承运商目标，周期 {period} 天")
    if skipped_incomplete:
        out_log(f"[船期同步] 跳过 {skipped_incomplete} 条缺少船公司或船舶代码的航次")

    for target in targets:
        company = str(target["shippingCompany"])
        code = str(target["vesselCode"])
        vessel_voyage = str(target.get("vesselVoyage") or "")
        try:
            resolve_schedule_provider(company)
        except ValueError as exc:
            skipped_unsupported += 1
            out_log(f"[船期同步] 跳过 {company}/{code}：{exc}")
            continue

        try:
            result = sync_one_vessel_schedule(repo, company, code, period=period)
            synced += 1
            if result["created"]:
                created += 1
            else:
                updated += 1
            out_log(
                f"[船期同步] 成功 {company}/{code} → "
                f"{result['portCount']} 个挂靠港"
            )
        except ValueError as exc:
            failed += 1
            msg = str(exc)
            errors.append(
                {
                    "shippingCompany": company,
                    "vesselCode": code,
                    "vesselVoyage": vessel_voyage,
                    "message": msg,
                }
            )
            out_log(f"[船期同步] 失败 {company}/{code}：{msg}")

    out_log(
        f"[船期同步] 完成：成功 {synced}，新建 {created}，更新 {updated}，"
        f"失败 {failed}，未接入 {skipped_unsupported}"
    )
    return {
        "total": len(targets),
        "synced": synced,
        "created": created,
        "updated": updated,
        "failed": failed,
        "skipped_unsupported": skipped_unsupported,
        "skipped_incomplete": skipped_incomplete,
        "errors": errors,
        "log": log_lines,
    }


def _bound_schedule_targets(repo):
    with repo._database.lock:
        rows = repo._conn.execute("""
            SELECT DISTINCT b.voyage_id, b.origin_call_id, b.destination_call_id, destination.ata
            FROM bill_of_lading_bindings b
            JOIN vessel_voyages v ON v.id = b.voyage_id
            LEFT JOIN voyage_port_calls destination ON destination.id = b.destination_call_id
                AND destination.voyage_id = b.voyage_id
            WHERE TRIM(COALESCE(v.vessel_voyage, '')) <> ''
              AND EXISTS (
                  SELECT 1 FROM shipments s WHERE TRIM(COALESCE(s.bill_of_lading_no, '')) <> ''
                    AND UPPER(TRIM(s.bill_of_lading_no)) = b.bill_no
              )
            ORDER BY b.voyage_id, b.origin_call_id, b.destination_call_id
        """).fetchall()
    targets = {}
    for row in rows:
        voyage_id = row["voyage_id"]
        if row["ata"]:
            continue
        targets.setdefault(voyage_id, []).append((row["origin_call_id"], row["destination_call_id"]))
    return list(targets.items())


def _schedule_dates(origin, destination):
    return {"etd": origin.get("etd"), "atd": origin.get("atd"),
            "eta": destination.get("eta"), "ata": destination.get("ata")}


def sync_bound_vessel_schedules(repo: VesselSchedulesRepository, *, log: LogFn | None = None):
    """仅更新含未到港提单的已绑定航次。保留港口 ID，按港对记录日期。"""
    ctx = coordination.runtime.get()
    changes = ctx.step.setdefault("scheduleChanges", []) if ctx else []
    if ctx:
        if "scheduleTargets" not in ctx.step:
            ctx.step["scheduleTargets"] = dict(_bound_schedule_targets(repo))
        scoped = ctx.step["scheduleTargets"]
    else:
        scoped = dict(_bound_schedule_targets(repo))
    targets = coordination.pending_rows(
        lambda ids: scoped.items() if ids is None else ((vid, scoped[vid]) for vid in ids if vid in scoped),
        lambda target: target[0],
    )
    baselines = ctx.step.setdefault("scheduleBaselines", {}) if ctx else {}
    with repo._database.lock:
        port_resolver = PortCodeResolver(repo._conn)

    def port_key(name):
        resolved = port_resolver.resolve(name)
        return (resolved["code"] if resolved else name).strip().casefold()

    fetches = {}
    updated = unchanged = failed = 0
    errors = []
    for voyage_id, pairs in coordination.checkpointed_rows(targets, lambda target: target[0]):
        label = voyage_id
        try:
            voyage = repo.get_detail(voyage_id)
            if not voyage:
                raise ValueError("绑定的航次不存在")
            label = voyage["vesselVoyage"]
            if log:
                log(f"正在更新船期 {label}")
            company = (voyage.get("shippingCompany") or "").strip()
            code = (voyage.get("vesselCode") or "").strip().upper()
            voyage_no = (voyage.get("voyageNo") or "").strip().casefold()
            if not company or not code or not voyage_no:
                raise ValueError("缺少船公司、船舶代码或航次号")
            provider = resolve_schedule_provider(company)
            fetch_key = (provider.info.shipping_company, code)
            if fetch_key not in fetches:
                try:
                    fetches[fetch_key] = fetch_vessel_schedule(company, code, period=90)
                except Exception as exc:
                    fetches[fetch_key] = exc
            parsed = fetches[fetch_key]
            if isinstance(parsed, Exception):
                raise parsed
            remote_calls = parsed.get("portCalls") or []
            has_port_voyage = any(str(call.get("voyageNo") or "").strip() for call in remote_calls)
            fallback_voyage = "" if has_port_voyage else (parsed.get("voyageNo") or "").strip().casefold()
            remote_by_port = {}
            for call in remote_calls:
                name = (call.get("portName") or "").strip()
                remote_voyage = (call.get("voyageNo") or "").strip().casefold() or fallback_voyage
                if name and remote_voyage == voyage_no:
                    remote_by_port.setdefault(port_key(name), []).append(call)
            current = {call["id"]: call for call in voyage["portCalls"]}
            local_port_counts = Counter(port_key(call["portName"]) for call in current.values())
            matched = {}
            for call_id, call in current.items():
                name_key = port_key(call["portName"])
                choices = remote_by_port.get(name_key, [])
                if len(choices) == 1 and local_port_counts[name_key] == 1:
                    matched[call_id] = {**call, **{
                        field: choices[0][field] for field in _SCHEDULE_DATES if choices[0].get(field)
                    }}

            reports = []
            for origin_id, destination_id in pairs:
                if origin_id not in matched or destination_id not in matched:
                    raise ValueError("当前航次的绑定起运港或目的港无法唯一匹配船公司挂靠")
                key = [voyage_id, origin_id, destination_id]
                before = baselines.setdefault(voyage_id, {}).setdefault(
                    f"{origin_id}/{destination_id}", _schedule_dates(current[origin_id], current[destination_id]),
                )
                reports.append(dict(
                    key=key, voyage=label, origin=current[origin_id]["portName"],
                    destination=current[destination_id]["portName"], before=before,
                    after=_schedule_dates(matched[origin_id], matched[destination_id]),
                ))

            changed = any(any(call[field] != current[call_id][field] for field in _SCHEDULE_DATES)
                          for call_id, call in matched.items())
            if changed:
                if ctx:
                    ctx.save()
                saved = repo.update(voyage_id, {"port_calls": [matched.get(key, call) for key, call in current.items()]})
                saved_calls = {call["id"]: call for call in saved["portCalls"]}
                for report in reports:
                    _, origin_id, destination_id = report["key"]
                    report["after"] = _schedule_dates(saved_calls[origin_id], saved_calls[destination_id])
                updated += 1
            else:
                unchanged += 1
            for report in reports:
                changes[:] = [row for row in changes if row["key"] != report["key"]]
                changes.append(report)
        except Exception as exc:
            coordination.retry_item()
            failed += 1
            errors.append(f"{label}：{exc}")
    return dict(total=len(targets), updated=updated, unchanged=unchanged, failed=failed,
                errors=errors, scheduleChanges=changes)
