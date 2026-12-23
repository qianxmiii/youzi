from datetime import date
from unittest.mock import patch

from youzi_v2.db.channel_sla_rules_repository import ChannelSlaRulesRepository
from youzi_v2.db.connection import Database
from youzi_v2.db.exception_followup import manual_followup_date
from youzi_v2.db.shipment_exception_followup_repository import ShipmentExceptionFollowupRepository
from youzi_v2.db.shipment_sla_alerts_repository import ShipmentSlaAlertsRepository
from youzi_v2.services.exception_followup_reminders import scan_exception_followup_reminders
from youzi_v2.services.shipment_sla_scan import scan_shipment_sla_alerts


def test_customer_followup_waits_until_due_and_restarts_after_contact(tmp_path):
    database = Database(tmp_path / "test.sqlite3")
    repo = ShipmentExceptionFollowupRepository(database)
    try:
        database.conn.execute(
            """INSERT INTO shipments (
                id, shipment_no, status_code, exception_code, exception_opened_time,
                route_warehouse_in_time, created_time, updated_time
            ) VALUES ('shipment', 'EXAMPLE', '2', 'TEST', '2026-12-01',
                      '2026-12-01', '2026-12-01', '2026-12-01')"""
        )
        database.conn.commit()

        def scan_on(day):
            with patch("youzi_v2.services.exception_followup_reminders.followup_today", return_value=day):
                return scan_exception_followup_reminders(repo, force=True)["created"]

        def set_plan(status, next_date=None):
            assert repo.set_manual_followup_plan(
                "shipment", status=status, waiting_for="SKU 清单", next_date=next_date
            )

        def current_plan():
            return repo.list_active_exception_shipments()[0]

        assert manual_followup_date(current_plan(), None) == date(2026, 12, 8)
        assert scan_on(date(2026, 12, 14)) == 1
        with patch("youzi_v2.db.shipment_exception_followup_repository.followup_today", return_value=date(2026, 12, 14)):
            set_plan("waiting_customer")
            assert current_plan()["followup_date"] == "2026-12-17"
            assert current_plan()["waiting_for"] == "SKU 清单"
            assert repo.count_pending() == 0
            set_plan("waiting_customer", date(2026, 12, 18))

        assert manual_followup_date(current_plan(), None, pending=True) == date(2026, 12, 18)
        assert scan_on(date(2026, 12, 17)) == 0
        alerts = ShipmentSlaAlertsRepository(database)
        with patch("youzi_v2.services.shipment_sla_scan.date") as scan_date:
            scan_date.today.return_value = date(2026, 12, 17)
            scan_shipment_sla_alerts(alerts, ChannelSlaRulesRepository(database), repo, force=True)
        assert [item["alertType"] for item in alerts.list_alerts()["items"]] == ["WAREHOUSE_NO_DEPARTURE"]
        assert alerts.summary_counts()["pendingOpen"] == 1
        assert scan_on(date(2026, 12, 18)) == 1
        assert repo.list_pending_notifications()[0]["followupIntervalDays"] == 3
        with patch("youzi_v2.db.shipment_exception_followup_repository.followup_today", return_value=date(2026, 12, 18)):
            assert repo.record_manual_followup("shipment")
            assert current_plan()["followup_date"] == "2026-12-21"
            assert repo.count_pending() == 0
            set_plan("needs_action")
            assert manual_followup_date(current_plan(), None) == date(2026, 12, 18)
            assert alerts.summary_counts()["pendingOpen"] == 0
            set_plan("waiting_customer")

        database.conn.execute("UPDATE shipments SET exception_opened_time = '2026-12-19' WHERE id = 'shipment'")
        assert current_plan()["followup_status"] is None
    finally:
        database.conn.close()
