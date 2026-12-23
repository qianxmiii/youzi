"""根据轨迹重算候选时间并回写运单字段。"""

from __future__ import annotations

from typing import Any, Callable

from ..carrier_delivery_evidence import carrier_delivery_candidates
from ..db.carrier_tracking_logs_table import TABLE_NAME as CARRIER_TRACKING_TABLE
from ..db.connection import Database
from ..db.datetime_util import normalize_tracking_time, now_str
from ..db.internal_tracking_logs_table import TABLE_NAME as INTERNAL_TRACKING_TABLE
from ..db.shipment_tracking_time_candidates_repository import (
    ShipmentTrackingTimeCandidatesRepository,
)
from ..db.shipment_tracking_time_candidates_table import TABLE_NAME as CANDIDATES_TABLE
from ..db.shipment_tracking_time_candidates_table import (
    PENDING_REVIEW_SQL,
    SOURCE_CARRIER_DELIVERY,
    same_tracking_timestamp_sql,
)
from ..db.shipment_tracking_numbers_repository import ShipmentTrackingNumbersRepository
from ..db.shipments_table import TABLE_NAME as SHIPMENTS_TABLE
from ..tracking_time_parser import (
    ParsedTimeCandidate,
    build_time_candidates,
    tracks_from_rows,
)
from ..last_mile_tracking import (
    carrier_hint_to_express_code,
    pick_latest_last_mile_from_track_rows,
)

LogFn = Callable[[str], None]

AUTO_APPLY_FIELDS = frozenset(
    {"etd", "eta", "atd", "ata", "expected_delivery_time", "warehouse_entry_time"},
)

SHIPMENT_COLUMN_MAP = {
    "etd": "etd",
    "eta": "eta",
    "atd": "atd",
    "ata": "ata",
    "expected_delivery_time": "expected_delivery_time",
    "warehouse_entry_time": "warehouse_entry_time",
    "signed_time": "delivered_time",
}

SOURCE_EXPECTED = "expected_delivery_time"
SOURCE_SIGNED = "signed_track_time"

REVIEW_ACTIONS = frozenset(
    {"use_expected_delivery", "use_signed_track", "manual", "reject", "approve"},
)


def same_calendar_date(left: str, right: str) -> bool:
    a = normalize_tracking_time(left)
    b = normalize_tracking_time(right)
    if not a or not b:
        return False
    return a[:10] == b[:10]


def _signed_review_reason(signed_value: str, expected_value: str) -> str:
    signed_date = normalize_tracking_time(signed_value)[:10]
    expected_date = normalize_tracking_time(expected_value)[:10]
    return (
        f"签收节点事件日期 {signed_date} 与预计送仓日期 {expected_date} 不一致，"
        f"需确认是否采用预计送仓时间作为签收时间"
    )


def _load_shipment(conn, shipment_id: str | None = None, shipment_no: str | None = None):
    if shipment_id:
        return conn.execute(
            f"SELECT * FROM {SHIPMENTS_TABLE} WHERE id = ?",
            (shipment_id.strip(),),
        ).fetchone()
    if shipment_no:
        return conn.execute(
            f"SELECT * FROM {SHIPMENTS_TABLE} WHERE shipment_no = ?",
            (shipment_no.strip(),),
        ).fetchone()
    return None


def _load_internal_tracks(conn, shipment_no: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        f"""
        SELECT id, shipment_no, tracking_time, tracking_desc, created_time
        FROM {INTERNAL_TRACKING_TABLE}
        WHERE shipment_no = ?
        ORDER BY datetime(tracking_time) ASC, datetime(created_time) ASC, id ASC
        """,
        (shipment_no.strip(),),
    ).fetchall()
    return [dict(r) for r in rows]


def _apply_shipment_fields(
    conn,
    shipment_id: str,
    updates: dict[str, str],
) -> None:
    if not updates:
        return
    sets: list[str] = ["updated_time = ?"]
    params: list[Any] = [now_str()]
    for key, value in updates.items():
        sets.append(f"{key} = ?")
        params.append(value)
    params.append(shipment_id)
    conn.execute(
        f"""
        UPDATE {SHIPMENTS_TABLE} SET {', '.join(sets)}
        WHERE id = ?
        """,
        params,
    )


def _upsert_signed_candidate(
    repo: ShipmentTrackingTimeCandidatesRepository,
    shipment_id: str,
    *,
    recommended: ParsedTimeCandidate,
    compare: ParsedTimeCandidate,
    review_status: str,
    review_reason: str,
    applied: bool,
) -> None:
    repo.upsert_candidate(
        shipment_id,
        field_name="signed_time",
        candidate_value=recommended.candidate_value,
        compare_value=compare.candidate_value,
        recommended_source=SOURCE_EXPECTED,
        compare_source=SOURCE_SIGNED,
        source_track_id=recommended.source_track_id,
        source_track_time=recommended.source_track_time,
        source_track_desc=recommended.source_track_desc,
        compare_source_track_id=compare.source_track_id,
        compare_source_track_time=compare.source_track_time,
        compare_source_track_desc=compare.source_track_desc,
        confidence=recommended.confidence,
        review_status=review_status,
        review_reason=review_reason,
        applied=applied,
    )


def _apply_signed_time_with_review(
    repo: ShipmentTrackingTimeCandidatesRepository,
    shipment_id: str,
    *,
    signed: ParsedTimeCandidate,
    expected: ParsedTimeCandidate | None,
    expected_matches_current: bool,
    shipment_updates: dict[str, str],
    applied_fields: list[str],
    pending_review: list[str],
) -> None:
    if expected is None or not expected.candidate_value:
        repo.upsert_candidate(
            shipment_id,
            field_name="signed_time",
            candidate_value=signed.candidate_value,
            compare_value="",
            recommended_source=SOURCE_SIGNED,
            compare_source="",
            source_track_id=signed.source_track_id,
            source_track_time=signed.source_track_time,
            source_track_desc=signed.source_track_desc,
            confidence=signed.confidence,
            review_status="auto_confirmed",
            review_reason="",
            applied=True,
        )
        shipment_updates[SHIPMENT_COLUMN_MAP["signed_time"]] = signed.candidate_value
        applied_fields.append("signed_time")
        return

    if expected_matches_current:
        _upsert_signed_candidate(
            repo,
            shipment_id,
            recommended=expected,
            compare=signed,
            review_status="auto_confirmed",
            review_reason="当前签收时间已与预计送仓一致",
            applied=True,
        )
        return

    if same_calendar_date(signed.candidate_value, expected.candidate_value):
        _upsert_signed_candidate(
            repo,
            shipment_id,
            recommended=expected,
            compare=signed,
            review_status="auto_confirmed",
            review_reason="",
            applied=True,
        )
        shipment_updates[SHIPMENT_COLUMN_MAP["signed_time"]] = expected.candidate_value
        applied_fields.append("signed_time")
        return

    _upsert_signed_candidate(
        repo,
        shipment_id,
        recommended=expected,
        compare=signed,
        review_status="pending_review",
        review_reason=_signed_review_reason(signed.candidate_value, expected.candidate_value),
        applied=False,
    )
    pending_review.append("signed_time")


def _carrier_signed_candidates(
    database: Database, shipment, *, expected: ParsedTimeCandidate | None = None
) -> list[ParsedTimeCandidate]:
    carrier = (shipment["carrier_code"] or "").strip()
    if not carrier:
        return []
    sn = str(shipment["shipment_no"])
    rows = database.conn.execute(
        f"""
        SELECT id, tracking_time, tracking_desc FROM {CARRIER_TRACKING_TABLE}
        WHERE shipment_no = ? AND carrier_code = ?
        ORDER BY datetime(tracking_time) DESC, created_time DESC, id DESC
        """,
        (sn, carrier),
    ).fetchall()
    if not rows:
        return []
    numbers = ShipmentTrackingNumbersRepository(database).list_by_shipment_no(sn)
    main = (shipment["tracking_number"] or "").strip()
    tracking_numbers = {row["trackingNumber"] for row in numbers}
    if main:
        tracking_numbers.add(main)
    if expected:
        expected_time = expected.candidate_value
    else:
        recorded_expected = database.conn.execute(
            f"""
            SELECT candidate_value FROM {CANDIDATES_TABLE}
            WHERE shipment_id = ? AND field_name = 'expected_delivery_time'
            """,
            (shipment["id"],),
        ).fetchone()
        expected_time = (
            (recorded_expected["candidate_value"] if recorded_expected else None)
            or shipment["expected_delivery_time"]
        )
    return carrier_delivery_candidates(
        rows, multiple_tracking_numbers=len(tracking_numbers) > 1,
        expected_delivery_time=expected_time,
    )


def _apply_carrier_signed_time(
    repo: ShipmentTrackingTimeCandidatesRepository,
    shipment_id: str,
    candidates: list[ParsedTimeCandidate],
    current_signed: str,
    shipment_updates: dict[str, str],
    applied_fields: list[str],
    pending_review: list[str],
) -> None:
    recommended = candidates[0]
    alternate = candidates[1] if len(candidates) > 1 else None
    matches_current = same_calendar_date(current_signed, recommended.candidate_value)
    compare_value = alternate.candidate_value if alternate else ""
    compare_desc = alternate.source_track_desc if alternate else ""
    reason = ""
    if alternate:
        dates = "、".join(sorted(item.candidate_value[:10] for item in candidates))
        reason = f"承运商轨迹报告了不同的签收日期：{dates}"
    elif current_signed and not matches_current:
        reason = f"承运商签收日期与当前签收日期 {normalize_tracking_time(current_signed)[:10]} 不同"

    if reason:
        previous = next(
            (row for row in repo.list_for_shipment(shipment_id) if row["fieldName"] == "signed_time"),
            None,
        )
        if (
            previous
            and previous["reviewStatus"] in {"manual_approved", "manual_rejected"}
            and previous["recommendedSource"] == SOURCE_CARRIER_DELIVERY
            and previous["candidateValue"] == recommended.candidate_value
            and previous["compareValue"] == compare_value
            and previous["sourceTrackDesc"] == recommended.source_track_desc
            and previous["compareSourceTrackDesc"] == compare_desc
            and previous["reviewReason"] == reason
        ):
            return

    repo.upsert_candidate(
        shipment_id,
        field_name="signed_time",
        candidate_value=recommended.candidate_value,
        recommended_source=SOURCE_CARRIER_DELIVERY,
        source_track_id=recommended.source_track_id,
        source_track_time=recommended.source_track_time,
        source_track_desc=recommended.source_track_desc,
        compare_value=compare_value,
        compare_source=SOURCE_CARRIER_DELIVERY if alternate else "",
        compare_source_track_id=alternate.source_track_id if alternate else "",
        compare_source_track_time=alternate.source_track_time if alternate else "",
        compare_source_track_desc=compare_desc,
        review_status="pending_review" if reason else "auto_confirmed",
        review_reason=reason,
        applied=not reason,
        commit=False,
    )
    if reason:
        pending_review.append("signed_time")
    elif not current_signed:
        shipment_updates["delivered_time"] = recommended.candidate_value
        applied_fields.append("signed_time")


def recalculate_pending_carrier_deliveries(database: Database) -> dict[str, int]:
    """用已保存的承运商轨迹重算待审批运单，包括已签收的历史运单。"""
    from .shipment_sla_scan import maybe_resolve_alerts_after_delivery

    repo = ShipmentTrackingTimeCandidatesRepository(database)
    filled: list[tuple[str, str]] = []
    matched = 0
    conflicts = 0
    with database.lock, database.conn:
        database.conn.execute("BEGIN IMMEDIATE")
        shipments = database.conn.execute(
            f"""
            SELECT s.id, s.shipment_no, s.carrier_code, s.tracking_number,
                   s.delivered_time, s.expected_delivery_time
            FROM {CANDIDATES_TABLE} c JOIN {SHIPMENTS_TABLE} s ON s.id = c.shipment_id
            WHERE c.field_name = 'signed_time' AND {PENDING_REVIEW_SQL}
            """
        ).fetchall()
        for shipment in shipments:
            evidence = _carrier_signed_candidates(database, shipment)
            if not evidence:
                continue
            sid = str(shipment["id"])
            updates: dict[str, str] = {}
            pending: list[str] = []
            _apply_carrier_signed_time(
                repo, sid, evidence, (shipment["delivered_time"] or "").strip(),
                updates, [], pending,
            )
            if pending:
                conflicts += 1
            elif updates:
                _apply_shipment_fields(database.conn, sid, updates)
                filled.append((sid, str(shipment["shipment_no"])))
            else:
                matched += 1

    for sid, sn in filled:
        maybe_resolve_alerts_after_delivery(database, sid, shipment_no=sn)
    return {
        "checked": len(shipments),
        "filled": len(filled),
        "matched": matched,
        "conflicts": conflicts,
    }


def recalculate_for_shipment(
    database: Database,
    *,
    shipment_id: str | None = None,
    shipment_no: str | None = None,
    candidates_repo: ShipmentTrackingTimeCandidatesRepository | None = None,
    log: LogFn | None = None,
    carrier_only: bool = False,
) -> dict[str, Any]:
    repo = candidates_repo or ShipmentTrackingTimeCandidatesRepository(database)
    applied_fields: list[str] = []
    pending_review: list[str] = []

    with database.lock:
        shipment = _load_shipment(database.conn, shipment_id, shipment_no)
        if shipment is None:
            return {"found": False, "applied": [], "pendingReview": []}

        sid = str(shipment["id"])
        sn = str(shipment["shipment_no"])
        current_signed = (shipment["delivered_time"] or "").strip()
        track_rows = [] if carrier_only else _load_internal_tracks(database.conn, sn)
        candidates = {} if carrier_only else build_time_candidates(
            tracks_from_rows(track_rows),
            shipment_created_time=str(shipment["created_time"] or ""),
        )

        shipment_updates: dict[str, str] = {}
        expected = candidates.get("expected_delivery_time")
        carrier_signed = _carrier_signed_candidates(database, shipment, expected=expected)
        keep_carrier_signed = bool(
            current_signed
            and not carrier_signed
            and "signed_time" in candidates
            and database.conn.execute(
                f"""
                SELECT 1 FROM {CANDIDATES_TABLE}
                WHERE shipment_id = ? AND field_name = 'signed_time' AND recommended_source = ?
                AND review_status IN ('auto_confirmed', 'manual_approved', 'manual_rejected')
                """,
                (sid, SOURCE_CARRIER_DELIVERY),
            ).fetchone()
        )

        for field_name, candidate in candidates.items():
            if field_name == "signed_time" and (carrier_signed or keep_carrier_signed):
                continue
            if candidate is None or not candidate.candidate_value:
                repo.delete_field(sid, field_name)
                continue

            if field_name == "signed_time":
                expected_matches_current = bool(
                    expected
                    and database.conn.execute(
                        f"SELECT {same_tracking_timestamp_sql('?', '?')}",
                        (expected.candidate_value, shipment["delivered_time"]),
                    ).fetchone()[0]
                )
                _apply_signed_time_with_review(
                    repo,
                    sid,
                    signed=candidate,
                    expected=expected,
                    expected_matches_current=expected_matches_current,
                    shipment_updates=shipment_updates,
                    applied_fields=applied_fields,
                    pending_review=pending_review,
                )
                continue

            if field_name in AUTO_APPLY_FIELDS:
                # 同一条预计送仓轨迹已处理过时，保留之后的人工修改。
                if field_name == "expected_delivery_time" and database.conn.execute(
                    f"""SELECT 1 FROM {CANDIDATES_TABLE}
                        WHERE shipment_id = ? AND field_name = ? AND source_track_id = ?
                        AND candidate_value = ? AND applied = 1""",
                    (sid, field_name, candidate.source_track_id, candidate.candidate_value),
                ).fetchone():
                    continue
                repo.upsert_candidate(
                    sid,
                    field_name=field_name,
                    candidate_value=candidate.candidate_value,
                    source_track_id=candidate.source_track_id,
                    source_track_time=candidate.source_track_time,
                    source_track_desc=candidate.source_track_desc,
                    confidence=candidate.confidence,
                    review_status="auto_confirmed",
                    review_reason="",
                    applied=True,
                )
                shipment_updates[SHIPMENT_COLUMN_MAP[field_name]] = candidate.candidate_value
                applied_fields.append(field_name)

        with database.conn:
            if carrier_signed:
                _apply_carrier_signed_time(
                    repo, sid, carrier_signed, current_signed,
                    shipment_updates, applied_fields, pending_review,
                )
            _apply_shipment_fields(database.conn, sid, shipment_updates)

    existing_tn = ""
    try:
        existing_tn = (shipment["tracking_number"] or "").strip()
    except (KeyError, IndexError, TypeError):
        existing_tn = ""

    if not existing_tn and track_rows:
        picked = pick_latest_last_mile_from_track_rows(track_rows)
        if picked:
            number, hint, _src = picked
            from ..db.shipments_repository import ShipmentsRepository

            wrote = ShipmentsRepository(database).set_tracking_number_if_empty(
                sn,
                number,
                express_code=carrier_hint_to_express_code(hint),
            )
            if wrote:
                applied_fields.append("tracking_number")
                if log:
                    label = carrier_hint_to_express_code(hint) or (hint or "")
                    log(f"[转单号回写] {sn} ← {label} {number}")

    if "delivered_time" in shipment_updates and (shipment_updates.get("delivered_time") or "").strip():
        from .shipment_sla_scan import maybe_resolve_alerts_after_delivery

        maybe_resolve_alerts_after_delivery(
            database,
            sid,
            shipment_no=sn,
            log=log,
        )

    if log and applied_fields:
        log(f"[时间回写] {sn} 已回写 {', '.join(applied_fields)}")
    if log and pending_review:
        log(f"[时间回写] {sn} 签收时间待审批")

    return {
        "found": True,
        "shipmentId": sid,
        "shipmentNo": sn,
        "applied": applied_fields,
        "pendingReview": pending_review,
    }


def recalculate_for_shipment_nos(
    database: Database,
    shipment_nos: list[str],
    *,
    log: LogFn | None = None,
) -> dict[str, Any]:
    nos = list(dict.fromkeys(n.strip() for n in shipment_nos if n and n.strip()))
    if not nos:
        return {"processed": 0, "appliedTotal": 0, "pendingReviewTotal": 0}
    repo = ShipmentTrackingTimeCandidatesRepository(database)
    applied_total = 0
    pending_total = 0
    for sn in nos:
        result = recalculate_for_shipment(
            database,
            shipment_no=sn,
            candidates_repo=repo,
            log=log,
        )
        applied_total += len(result.get("applied") or [])
        pending_total += len(result.get("pendingReview") or [])
    return {
        "processed": len(nos),
        "appliedTotal": applied_total,
        "pendingReviewTotal": pending_total,
    }


def list_shipment_nos_with_internal_tracks(database: Database) -> list[str]:
    with database.lock:
        rows = database.conn.execute(
            f"""
            SELECT DISTINCT shipment_no
            FROM {INTERNAL_TRACKING_TABLE}
            WHERE shipment_no IS NOT NULL AND TRIM(shipment_no) != ''
            ORDER BY shipment_no
            """
        ).fetchall()
    return [str(r[0]).strip() for r in rows if r[0]]


def recalculate_all_with_internal_tracks(
    database: Database,
    *,
    log: LogFn | None = None,
    progress_every: int = 100,
) -> dict[str, Any]:
    """对有内部轨迹的运单全量重算时间候选并回写。"""
    nos = list_shipment_nos_with_internal_tracks(database)
    if log:
        log(f"[时间回写] 开始批量重算，共 {len(nos)} 票有内部轨迹")
    repo = ShipmentTrackingTimeCandidatesRepository(database)
    applied_total = 0
    pending_total = 0
    found_total = 0
    for idx, sn in enumerate(nos, start=1):
        result = recalculate_for_shipment(
            database,
            shipment_no=sn,
            candidates_repo=repo,
            log=log,
        )
        if result.get("found"):
            found_total += 1
        applied_total += len(result.get("applied") or [])
        pending_total += len(result.get("pendingReview") or [])
        if log and progress_every > 0 and idx % progress_every == 0:
            log(f"[时间回写] 进度 {idx}/{len(nos)}")
    if log:
        log(
            f"[时间回写] 批量完成：处理 {len(nos)} 票，"
            f"命中运单 {found_total}，回写字段 {applied_total} 次，"
            f"待审批 {pending_total} 条"
        )
    return {
        "totalWithTracks": len(nos),
        "processed": len(nos),
        "found": found_total,
        "appliedTotal": applied_total,
        "pendingReviewTotal": pending_total,
    }


def approve_signed_time_candidate(
    database: Database,
    candidate_id: str,
    *,
    action: str,
    manual_value: str | None = None,
) -> dict[str, Any]:
    repo = ShipmentTrackingTimeCandidatesRepository(database)
    act = action.strip().lower()
    if act not in REVIEW_ACTIONS:
        raise ValueError(
            "action 须为 use_expected_delivery、use_signed_track、manual 或 reject"
        )

    with database.lock:
        row = database.conn.execute(
            f"SELECT * FROM {CANDIDATES_TABLE} WHERE id = ?",
            (candidate_id.strip(),),
        ).fetchone()
        if row is None:
            raise KeyError(candidate_id)
        if str(row["field_name"]) != "signed_time":
            raise ValueError("仅支持签收时间候选审批")

        shipment_id = str(row["shipment_id"])
        is_carrier = row["recommended_source"] == SOURCE_CARRIER_DELIVERY
        if act == "use_expected_delivery" and is_carrier:
            raise ValueError("该记录请使用承运商签收日期或保留当前签收")
        if is_carrier and row["review_status"] != "pending_review":
            raise ValueError("该记录已处理，请刷新后查看")
        evidence_reason = row["review_reason"] if is_carrier else ""

        if act == "reject":
            repo.mark_review(
                candidate_id,
                review_status="manual_rejected",
                review_reason=evidence_reason or "人工拒绝，维持现状",
                applied=False,
            )
            database.conn.commit()
            return {"action": "reject"}

        if act in {"approve", "use_expected_delivery"}:
            value = (row["candidate_value"] or "").strip()
        elif act == "use_signed_track":
            keys = row.keys()
            value = (
                (row["compare_value"] if "compare_value" in keys else "") or ""
            ).strip()
        else:
            value = (manual_value or "").strip()

        if not value:
            raise ValueError("签收时间为空")
        if not is_carrier or act == "manual":
            value = normalize_tracking_time(value)
        with database.conn:
            repo.mark_review(
                candidate_id,
                review_status="manual_approved",
                review_reason=evidence_reason,
                applied=True,
                commit=False,
            )
            database.conn.execute(
                f"""
                UPDATE {SHIPMENTS_TABLE}
                SET delivered_time = ?, updated_time = ?
                WHERE id = ?
                """,
                (value, now_str(), shipment_id),
            )
        from .shipment_sla_scan import maybe_resolve_alerts_after_delivery

        maybe_resolve_alerts_after_delivery(database, shipment_id)
        return {
            "action": "use_expected_delivery" if act == "approve" and not is_carrier else act,
            "deliveredTime": value,
        }
