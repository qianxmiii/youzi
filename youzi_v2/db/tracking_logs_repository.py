"""运单轨迹 tracking_logs CRUD。"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

from .connection import Database
from .datetime_util import now_str
from .internal_tracking_logs_table import TABLE_NAME


def _row_to_api(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "shipmentNo": row["shipment_no"],
        "trackingTime": row["tracking_time"],
        "trackingDesc": row["tracking_desc"],
        "createdTime": row["created_time"],
        "dpsNodeId": row["dps_node_id"] or None,
        "dpsStatus": row["dps_status"] or None,
    }


class TrackingLogsRepository:
    def __init__(self, database: Database) -> None:
        self._database = database

    @property
    def _conn(self) -> sqlite3.Connection:
        return self._database.conn

    def list_by_shipment_no(
        self,
        shipment_no: str,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        limit = max(1, min(limit, 200))
        offset = max(0, offset)
        sn = shipment_no.strip()
        with self._database.lock:
            total = self._conn.execute(
                f"SELECT COUNT(*) AS c FROM {TABLE_NAME} WHERE shipment_no = ?",
                (sn,),
            ).fetchone()["c"]
            rows = self._conn.execute(
                f"""
                SELECT * FROM {TABLE_NAME}
                WHERE shipment_no = ?
                ORDER BY datetime(tracking_time) DESC, datetime(created_time) DESC
                LIMIT ? OFFSET ?
                """,
                (sn, limit, offset),
            ).fetchall()
        return {
            "items": [_row_to_api(r) for r in rows],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    def insert_row(
        self,
        shipment_no: str,
        tracking_time: str,
        tracking_desc: str,
    ) -> dict[str, Any]:
        rid = str(uuid.uuid4())
        now = now_str()
        with self._database.lock:
            self._conn.execute(
                f"""
                INSERT INTO {TABLE_NAME} (id, shipment_no, tracking_time, tracking_desc, created_time)
                VALUES (?, ?, ?, ?, ?)
                """,
                (rid, shipment_no.strip(), tracking_time, tracking_desc or "", now),
            )
            self._conn.commit()
        row = self._conn.execute(
            f"SELECT * FROM {TABLE_NAME} WHERE id = ?", (rid,)
        ).fetchone()
        return _row_to_api(row)

    def get_dps_node(self, shipment_no: str, log_id: str) -> sqlite3.Row | None:
        with self._database.lock:
            return self._conn.execute(
                f"SELECT * FROM {TABLE_NAME} WHERE shipment_no = ? AND id = ? AND TRIM(dps_node_id) <> ''",
                (shipment_no, log_id),
            ).fetchone()

    def delete_dps_node(self, shipment_no: str, node_id: str) -> None:
        with self._database.lock, self._conn:
            self._conn.execute(
                f"DELETE FROM {TABLE_NAME} WHERE shipment_no = ? AND dps_node_id = ?",
                (shipment_no, node_id),
            )

    def delete_by_shipment_no(self, shipment_no: str) -> int:
        with self._database.lock:
            cur = self._conn.execute(
                f"DELETE FROM {TABLE_NAME} WHERE shipment_no = ?",
                (shipment_no.strip(),),
            )
            self._conn.commit()
            return cur.rowcount

    def merge_logs_for_shipment(
        self,
        shipment_no: str,
        logs: list[tuple[str, str]],
    ) -> int:
        """增量写入：仅插入 (运单号, 时间, 描述) 不存在的轨迹。返回新增条数。"""
        sn = shipment_no.strip()
        if not logs:
            return 0
        now = now_str()
        inserted = 0
        with self._database.lock:
            for tracking_time, tracking_desc in logs:
                cur = self._conn.execute(
                    f"""
                    INSERT OR IGNORE INTO {TABLE_NAME}
                    (id, shipment_no, tracking_time, tracking_desc, created_time)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (str(uuid.uuid4()), sn, tracking_time, tracking_desc or "", now),
                )
                inserted += cur.rowcount
            self._conn.commit()
        return inserted

    def replace_for_shipment(
        self,
        shipment_no: str,
        logs: list[tuple[str, str]],
    ) -> int:
        """清空该运单旧轨迹后批量写入；同一 (时间, 描述) 去重后再插入。"""
        sn = shipment_no.strip()
        now = now_str()
        seen: set[tuple[str, str]] = set()
        unique_logs: list[tuple[str, str]] = []
        for tracking_time, tracking_desc in logs:
            key = (tracking_time, tracking_desc or "")
            if key in seen:
                continue
            seen.add(key)
            unique_logs.append(key)
        with self._database.lock:
            dps_rows = {
                (r["tracking_time"], r["tracking_desc"]): r
                for r in self._conn.execute(
                    f"SELECT * FROM {TABLE_NAME} WHERE shipment_no = ? AND dps_node_id <> ''",
                    (sn,),
                )
            }
            self._conn.execute(
                f"DELETE FROM {TABLE_NAME} WHERE shipment_no = ?",
                (sn,),
            )
            for tracking_time, tracking_desc in unique_logs:
                previous = dps_rows.get((tracking_time, tracking_desc))
                self._conn.execute(
                    f"""
                    INSERT OR IGNORE INTO {TABLE_NAME}
                    (id, shipment_no, tracking_time, tracking_desc, created_time,
                     dps_node_id, dps_status, dps_status_name, dps_estimated_delivery_date)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        previous["id"] if previous else str(uuid.uuid4()),
                        sn, tracking_time, tracking_desc,
                        previous["created_time"] if previous else now,
                        previous["dps_node_id"] if previous else "",
                        previous["dps_status"] if previous else "",
                        previous["dps_status_name"] if previous else "",
                        previous["dps_estimated_delivery_date"] if previous else "",
                    ),
                )
            self._conn.commit()
            return len(unique_logs)

    def _remove_stale_signature(self, sn: str, start: str, end: str, remote_ids: set[str]) -> bool:
        """只撤销能追溯到已消失内部节点的自动签收和待审对照。调用方持有事务。"""
        from ..tracking_time_parser import is_signed_track
        from .shipment_order_status import DELIVERED_STATUSES

        source = self._conn.execute(
            """SELECT t.id, t.tracking_time, t.tracking_desc, t.dps_node_id,
                      s.id AS shipment_id, s.status_code, c.id AS candidate_id
               FROM shipments s
               JOIN shipment_tracking_time_candidates c ON c.shipment_id = s.id
               JOIN internal_tracking_logs t ON t.shipment_no = s.shipment_no
               WHERE s.shipment_no = ? AND c.field_name = 'signed_time'
                 AND t.tracking_time = s.route_track_signed_time AND t.tracking_time BETWEEN ? AND ?
                 AND ((c.review_status = 'pending_review' AND c.compare_source = 'signed_track_time'
                       AND c.compare_source_track_id = t.id AND c.compare_source_track_time = t.tracking_time
                       AND c.compare_source_track_desc = t.tracking_desc)
                   OR (c.review_status = 'auto_confirmed' AND c.recommended_source = 'signed_track_time'
                       AND c.source_track_id = t.id AND c.source_track_time = t.tracking_time
                       AND c.source_track_desc = t.tracking_desc))""",
            (sn, start, end),
        ).fetchone()
        if not source or source["dps_node_id"] in remote_ids or not is_signed_track(source["tracking_desc"]):
            return False
        time = source["tracking_time"]
        self._conn.execute("DELETE FROM internal_tracking_logs WHERE id = ?", (source["id"],))
        self._conn.execute("DELETE FROM shipment_tracking_time_candidates WHERE id = ?", (source["candidate_id"],))
        self._conn.execute(
            """DELETE FROM shipment_bill_milestones
               WHERE shipment_no = ? AND route_status = 'TRACK_SIGNED' AND node_time = ?""",
            (sn, time),
        )
        self._conn.execute(
            """UPDATE shipments SET route_track_signed_time = NULL,
                   delivered_time = CASE WHEN delivered_time = ? AND ? THEN NULL ELSE delivered_time END
               WHERE id = ?""",
            (time, source["status_code"] not in DELIVERED_STATUSES, source["shipment_id"]),
        )
        return True

    def reconcile_dps_nodes(
        self, shipment_no: str, nodes: list[dict[str, Any]], *, waybill_id: str = "",
    ) -> bool:
        """按明细快照更新 DPS 轨迹，返回可见轨迹是否变化。"""
        from datetime import datetime
        from .datetime_util import DATETIME_FMT, normalize_tracking_time

        sn = shipment_no.strip()
        now = now_str()
        visible_changed = False
        remote_ids = {str(node.get("id") or "").strip() for node in nodes}
        complete_id_list = bool(nodes) and "" not in remote_ids and len(remote_ids) == len(nodes)
        times = [normalize_tracking_time(str(node.get("nodeTime") or "")) for node in nodes]
        can_prune = complete_id_list and all(str(n.get("nodeDesc") or "").strip() for n in nodes)
        if can_prune:
            try:
                for time in times:
                    datetime.strptime(time, DATETIME_FMT)
            except ValueError:
                can_prune = False
        complete_details = can_prune and bool(waybill_id) and all(
            str(node.get("commerceWaybillId") or "").strip() == waybill_id
            for node in nodes
        )
        with self._database.lock, self._conn:
            for node, tracking_time in zip(nodes, times):
                description = str(node.get("nodeDesc") or "").strip()
                if not tracking_time or not description:
                    continue
                node_id = str(node.get("id") or "").strip()
                metadata = (
                    str(node.get("status")) if node.get("status") is not None else "",
                    str(node.get("statusName") or "").strip(),
                    str(node.get("estimatedDeliveryDate") or "").strip(),
                )
                previous = None
                if node_id:
                    previous = self._conn.execute(
                        f"SELECT * FROM {TABLE_NAME} WHERE shipment_no = ? AND dps_node_id = ?",
                        (sn, node_id),
                    ).fetchone()
                if previous is None:
                    previous = self._conn.execute(
                        f"SELECT * FROM {TABLE_NAME} WHERE shipment_no = ? AND tracking_time = ? AND tracking_desc = ?",
                        (sn, tracking_time, description),
                    ).fetchone()
                if previous is None:
                    self._conn.execute(
                        f"""
                        INSERT INTO {TABLE_NAME}
                        (id, shipment_no, tracking_time, tracking_desc, created_time,
                         dps_node_id, dps_status, dps_status_name, dps_estimated_delivery_date)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (str(uuid.uuid4()), sn, tracking_time, description, now, node_id, *metadata),
                    )
                    visible_changed = True
                    continue
                previous_node_id = previous["dps_node_id"]
                if (
                    previous_node_id and previous_node_id != node_id
                    and (not can_prune or previous_node_id in remote_ids)
                ):
                    continue
                values = (tracking_time, description, node_id, *metadata)
                previous_values = tuple(previous[key] for key in (
                    "tracking_time", "tracking_desc", "dps_node_id", "dps_status",
                    "dps_status_name", "dps_estimated_delivery_date",
                ))
                if values != previous_values:
                    updated = self._conn.execute(
                        f"""
                        UPDATE OR IGNORE {TABLE_NAME}
                        SET tracking_time = ?, tracking_desc = ?, dps_node_id = ?,
                            dps_status = ?, dps_status_name = ?, dps_estimated_delivery_date = ?
                        WHERE id = ?
                        """,
                        (*values, previous["id"]),
                    )
                    visible_changed |= bool(updated.rowcount and values[:2] != previous_values[:2])
            if complete_details:
                # 旧接口不返回 ID。只处理能用提单清关证据确认来源、且在本次时间范围内的记录。
                evidence = self._conn.execute(
                    f"""SELECT c.phase, c.node_time, c.description, t.id, t.dps_node_id
                        FROM shipment_customs_nodes c JOIN {TABLE_NAME} t
                          ON t.shipment_no = c.shipment_no AND t.tracking_time = c.node_time
                         AND t.tracking_desc = c.description
                        WHERE c.shipment_no = ? AND c.node_time BETWEEN ? AND ?""",
                    (sn, min(times), max(times)),
                ).fetchall()
                for row in evidence:
                    if row["dps_node_id"] in remote_ids:
                        continue
                    if not row["dps_node_id"]:
                        self._conn.execute(f"DELETE FROM {TABLE_NAME} WHERE id = ?", (row["id"],))
                    # 允许后续 record_bill_route_nodes 恢复较早、仍有效的清关节点。
                    self._conn.execute(
                        "DELETE FROM shipment_customs_nodes WHERE shipment_no = ? AND phase = ?",
                        (sn, row["phase"]),
                    )
                    visible_changed = True

                from ..tracking_time_parser import is_signed_track
                from .shipment_route_status import map_dps_route_status

                if not any(
                    map_dps_route_status(node.get("status")) == "TRACK_SIGNED"
                    or is_signed_track(str(node.get("nodeDesc") or ""))
                    for node in nodes
                ):
                    visible_changed |= self._remove_stale_signature(sn, min(times), max(times), remote_ids)
            if can_prune:
                known_rows = self._conn.execute(
                    f"SELECT id, dps_node_id FROM {TABLE_NAME} WHERE shipment_no = ? AND dps_node_id <> ''",
                    (sn,),
                ).fetchall()
                removed = self._conn.executemany(
                    f"DELETE FROM {TABLE_NAME} WHERE id = ?",
                    [(row["id"],) for row in known_rows if row["dps_node_id"] not in remote_ids],
                )
                visible_changed |= removed.rowcount > 0
        return visible_changed

    def list_tracking_pairs(self, shipment_no: str) -> list[tuple[str, str]]:
        with self._database.lock:
            return [
                (row["tracking_time"], row["tracking_desc"])
                for row in self._conn.execute(
                    f"""
                    SELECT tracking_time, tracking_desc FROM {TABLE_NAME}
                    WHERE shipment_no = ?
                    ORDER BY tracking_time DESC, rowid DESC
                    """,
                    (shipment_no.strip(),),
                )
            ]

    def count_by_shipment_no(self, shipment_no: str) -> int:
        with self._database.lock:
            row = self._conn.execute(
                f"SELECT COUNT(*) AS c FROM {TABLE_NAME} WHERE shipment_no = ?",
                (shipment_no.strip(),),
            ).fetchone()
        return int(row["c"])
