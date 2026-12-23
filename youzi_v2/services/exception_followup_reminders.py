"""扫描标记异常运单，按下次跟进日生成待办。"""

from __future__ import annotations

import threading
from datetime import datetime, time
from typing import Any, Callable

from ..db.exception_followup import (
    CUSTOMER_FOLLOWUP_DAYS,
    exception_days_open,
    followup_interval_days,
    followup_severity,
    followup_today,
    manual_followup_date,
)
from ..db.shipment_exception_followup_repository import ShipmentExceptionFollowupRepository
from .exception_followup_settings import record_exception_followup_scan_finished
from .exception_followup_schedule import should_run_exception_followup_scan

LogFn = Callable[[str], None]

_lock = threading.Lock()


def _build_message(
    *,
    shipment_no: str,
    exception_label: str,
    days_open: int,
) -> str:
    return f"运单 {shipment_no} · {exception_label}。异常已持续 {days_open} 天，请跟进。"


def scan_exception_followup_reminders(
    repo: ShipmentExceptionFollowupRepository,
    *,
    force: bool = False,
    trigger: str = "scheduled",
    log: LogFn | None = None,
) -> dict[str, Any]:
    database = repo._database

    def out(msg: str) -> None:
        if log:
            log(msg)

    if not force:
        ok, reason = should_run_exception_followup_scan(database)
        if not ok:
            out(f"[异常跟进] 跳过：{reason}")
            return {"skipped": True, "reason": reason, "scanned": 0, "created": 0}

    if not _lock.acquire(blocking=False):
        out("[异常跟进] 跳过：上一轮仍在进行")
        return {"skipped": True, "reason": "异常跟进扫描进行中", "scanned": 0, "created": 0}

    try:
        now = datetime.combine(followup_today(), time.min)
        today_key = now.strftime("%Y%m%d")
        created_messages = []
        with database.lock:
            rows = repo.list_active_exception_shipments()
            created = 0
            scanned = len(rows)

            for row in rows:
                sn = (row.get("shipment_no") or "").strip()
                opened = (row.get("exception_opened_time") or "").strip()
                if not sn or (not opened and not row.get("followup_status")):
                    continue
                if repo.has_pending_followup(sn):
                    continue

                due = manual_followup_date(row, repo.last_followup_anchor(sn))
                if due is None or due > now.date():
                    continue
                days_open = exception_days_open(opened, now=now)
                waiting = row.get("followup_status") == "waiting_customer"
                interval = CUSTOMER_FOLLOWUP_DAYS if waiting else followup_interval_days(days_open)

                exc_code = (row.get("exception_code") or "").strip()
                exc_label = (row.get("exception_name_zh") or exc_code or "异常").strip()
                severity = followup_severity(days_open)
                title = "待客户回复 · 跟进提醒" if waiting else "异常跟进提醒"
                message = _build_message(
                    shipment_no=sn,
                    exception_label=exc_label,
                    days_open=days_open,
                )
                event_key = f"exception_followup:{sn}:{today_key}"
                if repo.create_followup_notification(
                    shipment_id=str(row.get("id") or ""),
                    shipment_no=sn,
                    exception_code=exc_code,
                    title=title,
                    message=message,
                    severity=severity,
                    days_open=days_open,
                    followup_interval_days=interval,
                    event_key=event_key,
                ):
                    created += 1
                    created_messages.append(f"[异常跟进] 新建待办 {sn}（已持续 {days_open} 天）")
        for entry in created_messages:
            out(entry)

        if trigger == "scheduled" or force:
            record_exception_followup_scan_finished(database)

        out(f"[异常跟进] 扫描 {scanned} 单，新建 {created} 条待办")
        return {"skipped": False, "scanned": scanned, "created": created}
    finally:
        _lock.release()
