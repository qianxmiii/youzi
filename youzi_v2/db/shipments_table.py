"""
运单主表 shipments。
时间列统一 TEXT，格式 YYYY-MM-DD HH:mm:ss。
外键码表为逻辑关联（SQLite 不强制 FK，便于分步导入历史数据）。
"""

from __future__ import annotations

import sqlite3

TABLE_NAME = "shipments"

_CREATE_SQL = f"""
CREATE TABLE {TABLE_NAME} (
    id TEXT PRIMARY KEY,
    shipment_no TEXT NOT NULL UNIQUE,
    customer TEXT,
    customer_no TEXT,
    ref_shipment_no TEXT,
    channel_code TEXT,
    country_code TEXT,
    address_type TEXT CHECK (
        address_type IS NULL OR address_type IN ('AMZ', 'WFS', '3PL')
    ),
    address_code TEXT,
    delivery_address TEXT,
    ctns INTEGER,
    charged_weight REAL,
    actual_weight REAL,
    volume_cbm REAL,
    dps_lnoff REAL,
    zipcode TEXT,
    product_name TEXT,
    origin_warehouse_code TEXT,
    supplier_name TEXT,
    carrier_code TEXT,
    carrier_id TEXT,
    waybill_id TEXT,
    remark TEXT,
    tracking_number TEXT,
    express_code TEXT,
    customer_shipment_id TEXT,
    amazon_ref_id TEXT,
    vessel_name TEXT,
    voyage_no TEXT,
    vessel_voyage TEXT,
    etd TEXT,
    eta TEXT,
    atd TEXT,
    ata TEXT,
    origin_port_code TEXT,
    destination_port_code TEXT,
    expected_delivery_time TEXT,
    warehouse_entry_time TEXT,
    delivered_time TEXT,
    status_code TEXT,
    route_status TEXT,
    route_warehouse_in_time TEXT,
    route_arrived_pod_time TEXT,
    route_dest_transit_warehouse_time TEXT,
    route_last_mile_handover_time TEXT,
    route_track_signed_time TEXT,
    payment_status TEXT CHECK (
        payment_status IS NULL OR payment_status IN ('UNPAID', 'PAID')
    ),
    exception_code TEXT,
    exception_opened_time TEXT,
    latest_tracking_time TEXT,
    latest_tracking_desc TEXT,
    tracking_log_count INTEGER NOT NULL DEFAULT 0,
    created_time TEXT NOT NULL,
    updated_time TEXT NOT NULL
)
"""

_INDEXES = [
    f"CREATE INDEX IF NOT EXISTS idx_{TABLE_NAME}_customer ON {TABLE_NAME}(customer)",
    f"CREATE INDEX IF NOT EXISTS idx_{TABLE_NAME}_channel_code ON {TABLE_NAME}(channel_code)",
    f"CREATE INDEX IF NOT EXISTS idx_{TABLE_NAME}_country_code ON {TABLE_NAME}(country_code)",
    f"CREATE INDEX IF NOT EXISTS idx_{TABLE_NAME}_address_type ON {TABLE_NAME}(address_type)",
    f"CREATE INDEX IF NOT EXISTS idx_{TABLE_NAME}_carrier_code ON {TABLE_NAME}(carrier_code)",
    f"CREATE INDEX IF NOT EXISTS idx_{TABLE_NAME}_status_code ON {TABLE_NAME}(status_code)",
    f"CREATE INDEX IF NOT EXISTS idx_{TABLE_NAME}_route_status ON {TABLE_NAME}(route_status)",
    f"CREATE INDEX IF NOT EXISTS idx_{TABLE_NAME}_exception_code ON {TABLE_NAME}(exception_code)",
    f"CREATE INDEX IF NOT EXISTS idx_{TABLE_NAME}_updated_time ON {TABLE_NAME}(updated_time DESC)",
    f"CREATE INDEX IF NOT EXISTS idx_{TABLE_NAME}_latest_tracking_time ON {TABLE_NAME}(latest_tracking_time)",
]


def ensure_schema(conn: sqlite3.Connection) -> None:
    cur = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (TABLE_NAME,),
    )
    if cur.fetchone() is None:
        conn.execute(_CREATE_SQL)
        for stmt in _INDEXES:
            conn.execute(stmt)

    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({TABLE_NAME})").fetchall()}
    if "address_type" not in cols:
        conn.execute(
            f"""
            ALTER TABLE {TABLE_NAME}
            ADD COLUMN address_type TEXT CHECK (
                address_type IS NULL OR address_type IN ('AMZ', 'WFS', '3PL')
            )
            """
        )
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{TABLE_NAME}_address_type ON {TABLE_NAME}(address_type)"
        )
    if "delivery_address" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN delivery_address TEXT")
    if "ctns" not in cols:
        if "piece_count" in cols:
            conn.execute(f"ALTER TABLE {TABLE_NAME} RENAME COLUMN piece_count TO ctns")
        else:
            conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN ctns INTEGER")
    for column in ("actual_weight", "volume_cbm", "dps_lnoff"):
        if column not in cols:
            conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN {column} REAL")
    if "charged_weight" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN charged_weight REAL")
    if "latest_tracking_time" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN latest_tracking_time TEXT")
    if "latest_tracking_desc" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN latest_tracking_desc TEXT")
    if "tracking_log_count" not in cols:
        conn.execute(
            f"ALTER TABLE {TABLE_NAME} ADD COLUMN tracking_log_count INTEGER NOT NULL DEFAULT 0"
        )
    if "latest_carrier_time" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN latest_carrier_time TEXT")
    if "latest_carrier_desc" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN latest_carrier_desc TEXT")
    if "carrier_log_count" not in cols:
        conn.execute(
            f"ALTER TABLE {TABLE_NAME} ADD COLUMN carrier_log_count INTEGER NOT NULL DEFAULT 0"
        )
    if "carrier_id" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN carrier_id TEXT")
    if "waybill_id" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN waybill_id TEXT")
    if "remark" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN remark TEXT")
    if "tracking_number" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN tracking_number TEXT")
    if "express_code" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN express_code TEXT")
    if "exception_code" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN exception_code TEXT")
    if "exception_opened_time" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN exception_opened_time TEXT")
    if "expected_delivery_time" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN expected_delivery_time TEXT")
    if "warehouse_entry_time" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN warehouse_entry_time TEXT")
    if "payment_status" not in cols:
        conn.execute(
            f"""
            ALTER TABLE {TABLE_NAME}
            ADD COLUMN payment_status TEXT CHECK (
                payment_status IS NULL OR payment_status IN ('UNPAID', 'PAID')
            )
            """
        )
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{TABLE_NAME}_payment_status "
            f"ON {TABLE_NAME}(payment_status)"
        )
    if "bill_of_lading_no" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN bill_of_lading_no TEXT")
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{TABLE_NAME}_bill_of_lading_no "
            f"ON {TABLE_NAME}(bill_of_lading_no)"
        )
    if "container_no" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN container_no TEXT")
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{TABLE_NAME}_container_no "
            f"ON {TABLE_NAME}(container_no)"
        )
    if "ref_shipment_no" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN ref_shipment_no TEXT")
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{TABLE_NAME}_ref_shipment_no "
            f"ON {TABLE_NAME}(ref_shipment_no)"
        )
    if "route_status" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN route_status TEXT")
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{TABLE_NAME}_route_status "
            f"ON {TABLE_NAME}(route_status)"
        )
    if "route_warehouse_in_time" not in cols:
        conn.execute(
            f"ALTER TABLE {TABLE_NAME} ADD COLUMN route_warehouse_in_time TEXT"
        )
    if "route_arrived_pod_time" not in cols:
        conn.execute(
            f"ALTER TABLE {TABLE_NAME} ADD COLUMN route_arrived_pod_time TEXT"
        )
    if "route_dest_transit_warehouse_time" not in cols:
        conn.execute(
            f"ALTER TABLE {TABLE_NAME} ADD COLUMN route_dest_transit_warehouse_time TEXT"
        )
    if "route_last_mile_handover_time" not in cols:
        conn.execute(
            f"ALTER TABLE {TABLE_NAME} ADD COLUMN route_last_mile_handover_time TEXT"
        )
    if "route_track_signed_time" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN route_track_signed_time TEXT")
    if "amz_push_dest_port" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN amz_push_dest_port TEXT")
    if "amz_push_origin_port" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN amz_push_origin_port TEXT")
    for column in ("amz_push_result", "amz_push_success_payload"):
        if column not in cols:
            conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN {column} TEXT")
    if "commerce_marks" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN commerce_marks TEXT NOT NULL DEFAULT '[]'")
    if "commerce_mark_ids" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN commerce_mark_ids TEXT NOT NULL DEFAULT '[]'")
    if "amz_push_at" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN amz_push_at TEXT")
    if "collection_start_date" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN collection_start_date TEXT")
    if "payment_term_days" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN payment_term_days INTEGER")
    if "reminder_advance_days" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN reminder_advance_days INTEGER")
    if "receivable_cny" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN receivable_cny REAL")
    if "payable_cny" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN payable_cny REAL")
    if "profit_cny" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN profit_cny REAL")
    if "profit_rate" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN profit_rate REAL")
    if "transit_time" not in cols:
        conn.execute(f"ALTER TABLE {TABLE_NAME} ADD COLUMN transit_time TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_shipments_transit_time ON shipments(transit_time)")
    conn.execute("""CREATE TABLE IF NOT EXISTS shipment_profit_reviews (
        shipment_id TEXT PRIMARY KEY REFERENCES shipments(id) ON DELETE CASCADE,
        note TEXT NOT NULL DEFAULT '',
        changed INTEGER NOT NULL DEFAULT 0,
        reviewed_at TEXT
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS shipment_expense_details (
        waybill_id TEXT PRIMARY KEY,
        items TEXT NOT NULL DEFAULT '[]',
        freight TEXT, other TEXT, state TEXT NOT NULL DEFAULT 'unchecked',
        synced_at TEXT, attempted_at TEXT NOT NULL, error TEXT
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS shipment_expense_changes (
        id INTEGER PRIMARY KEY,
        waybill_id TEXT NOT NULL REFERENCES shipment_expense_details(waybill_id) ON DELETE CASCADE,
        recorded_at TEXT NOT NULL,
        before_item TEXT, after_item TEXT
    )""")
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_expense_changes_waybill
                    ON shipment_expense_changes(waybill_id, id DESC)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS shipment_profit_history (
        id INTEGER PRIMARY KEY,
        shipment_id TEXT NOT NULL REFERENCES shipments(id) ON DELETE CASCADE,
        recorded_at TEXT NOT NULL,
        old_income REAL, new_income REAL, old_cost REAL, new_cost REAL,
        old_profit REAL, new_profit REAL, old_rate REAL, new_rate REAL
    )""")
    conn.execute("""CREATE INDEX IF NOT EXISTS idx_profit_history_shipment
                    ON shipment_profit_history(shipment_id, id DESC)""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS record_profit_change
        AFTER UPDATE OF receivable_cny, payable_cny, profit_cny, profit_rate ON shipments
        WHEN OLD.receivable_cny IS NOT NEW.receivable_cny OR OLD.payable_cny IS NOT NEW.payable_cny
          OR OLD.profit_cny IS NOT NEW.profit_cny OR OLD.profit_rate IS NOT NEW.profit_rate
        BEGIN
            INSERT INTO shipment_profit_history (
                shipment_id, recorded_at, old_income, new_income, old_cost, new_cost,
                old_profit, new_profit, old_rate, new_rate
            ) VALUES (
                NEW.id, datetime('now','localtime'), OLD.receivable_cny, NEW.receivable_cny,
                OLD.payable_cny, NEW.payable_cny, OLD.profit_cny, NEW.profit_cny,
                OLD.profit_rate, NEW.profit_rate
            );
        END""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS remove_shipment_profit_history
        AFTER DELETE ON shipments BEGIN
            DELETE FROM shipment_profit_history WHERE shipment_id = OLD.id;
        END""")
    review_cols = {r[1] for r in conn.execute("PRAGMA table_info(shipment_profit_reviews)")}
    if "changed" not in review_cols:
        conn.execute("ALTER TABLE shipment_profit_reviews ADD COLUMN changed INTEGER NOT NULL DEFAULT 0")
        conn.execute("DROP TRIGGER IF EXISTS reset_profit_review")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS reset_profit_review
        AFTER UPDATE OF receivable_cny, payable_cny, profit_cny, profit_rate ON shipments
        WHEN OLD.receivable_cny IS NOT NEW.receivable_cny OR OLD.payable_cny IS NOT NEW.payable_cny
          OR OLD.profit_cny IS NOT NEW.profit_cny OR OLD.profit_rate IS NOT NEW.profit_rate
        BEGIN
            UPDATE shipment_profit_reviews SET reviewed_at = NULL, changed = 1
            WHERE shipment_id = NEW.id AND reviewed_at IS NOT NULL;
        END""")
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS idx_{TABLE_NAME}_exception_code "
        f"ON {TABLE_NAME}(exception_code)"
    )
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS idx_{TABLE_NAME}_latest_tracking_time "
        f"ON {TABLE_NAME}(latest_tracking_time)"
    )
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS idx_{TABLE_NAME}_latest_carrier_time "
        f"ON {TABLE_NAME}(latest_carrier_time)"
    )
    from .shipment_order_status import migrate_legacy_shipment_status_codes

    migrate_legacy_shipment_status_codes(conn)
    _backfill_tracking_summary(conn)


def _backfill_tracking_summary(conn: sqlite3.Connection) -> None:
    """从 internal_tracking_logs 回填内部轨迹摘要（仅补空摘要的行）。"""
    has_internal = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='internal_tracking_logs'"
    ).fetchone()
    if not has_internal:
        return
    conn.execute(
        f"""
        UPDATE {TABLE_NAME}
        SET latest_tracking_time = (
            SELECT t.tracking_time
            FROM internal_tracking_logs t
            WHERE t.shipment_no = {TABLE_NAME}.shipment_no
            ORDER BY datetime(t.tracking_time) DESC, datetime(t.created_time) DESC
            LIMIT 1
        ),
        latest_tracking_desc = (
            SELECT t.tracking_desc
            FROM internal_tracking_logs t
            WHERE t.shipment_no = {TABLE_NAME}.shipment_no
            ORDER BY datetime(t.tracking_time) DESC, datetime(t.created_time) DESC
            LIMIT 1
        ),
        tracking_log_count = (
            SELECT COUNT(*) FROM internal_tracking_logs t
            WHERE t.shipment_no = {TABLE_NAME}.shipment_no
        )
        WHERE EXISTS (
            SELECT 1 FROM internal_tracking_logs t
            WHERE t.shipment_no = {TABLE_NAME}.shipment_no
        )
        AND (
            latest_tracking_time IS NULL OR latest_tracking_time = ''
            OR tracking_log_count IS NULL OR tracking_log_count = 0
        )
        """
    )
