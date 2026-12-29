from io import BytesIO

from openpyxl import load_workbook

from .db.connection import Database
from .db.code_tables_repository import CodeTablesRepository
from .db.dict_repository import DictRepository
from .db.shipment_sla_alerts_repository import ShipmentSlaAlertsRepository
from .db.shipment_exception_followup_repository import ShipmentExceptionFollowupRepository
from .services.exception_export import exception_country_names, exception_workbook


def test_exception_filters_and_export(tmp_path):
    db = Database(tmp_path / "alerts.db")
    try:
        with db.conn as conn:
            for index, (country, customer, channel) in enumerate([
                ("US", "Sample", "A"), ("US", "Sample", "B"), ("US", "Sample", "C"),
                ("CA", "Sample", "A"), ("US", "Other", "B"),
            ]):
                key = str(index)
                conn.execute("""INSERT INTO shipments
                    (id, shipment_no, status_code, country_code, customer, channel_code, created_time, updated_time)
                    VALUES (?, ?, '2', ?, ?, ?, '2026-01-01','2026-01-01')""",
                             (key, "TEST" + key, country, customer, channel))
                conn.execute("""INSERT INTO shipment_sla_alerts
                    (id, shipment_id, shipment_no, channel_code, alert_type, risk_level, status, severity,
                     due_date, event_key, created_time, updated_time, note)
                    VALUES (?, ?, ?, ?, 'DELIVERY_TIME', 'overdue', 'open', 'warning',
                            '2026-01-02', ?, '2026-01-01', '2026-01-01', '=1+1')""",
                             (key, key, "TEST" + key, channel, key))
        repo = ShipmentSlaAlertsRepository(db)
        filters = dict(country_code="us", customer="Sample", channel_codes=["A", "B"],
                       risk_level="overdue", limit=1, offset=1)
        page = repo.list_alerts(**filters)
        assert page["total"] == 2 and len(page["items"]) == 1
        rows = repo.list_alerts(**filters, export_all=True)["items"]
        assert {row["shipmentNo"] for row in rows} == {"TEST0", "TEST1"}
        names = exception_country_names(DictRepository(db), CodeTablesRepository(db))
        sheet = load_workbook(BytesIO(exception_workbook(rows, country_names=names).body)).active
        assert sheet.max_row == 3 and sheet["B2"].value == "美国"
        assert sheet["E2"].value == "次要关注" and sheet["R2"].data_type == "s"
        assert repo.list_alerts(channel_code="C")["total"] == 1
        db.conn.execute("UPDATE shipments SET exception_code='SAMPLE' WHERE id='0'")
        manual = ShipmentExceptionFollowupRepository(db).list_active_exception_shipments()
        assert len(manual) == 1
        manual[0].update(followupStatus="waiting_customer", followupDue=True)
        sheet = load_workbook(BytesIO(exception_workbook(manual, manual=True, country_names=names).body)).active
        assert sheet["B2"].value == "美国"
        assert sheet["D2"].value == "A" and sheet["J2"].value == "待客户回复"
    finally:
        db.conn.close()


def test_country_export_fallbacks(tmp_path):
    db = Database(tmp_path / "countries.db")
    try:
        tables = CodeTablesRepository(db)
        tables.insert_row("country_codes", {"code": "US", "nameZh": "美国（自定义）"})
        tables.insert_row("country_codes", {"code": "CA", "nameZh": "禁用名称", "isActive": False})
        names = exception_country_names(DictRepository(db), tables)
        rows = [dict(shipmentNo="TEST", riskLevel="overdue", status="open", countryCode=code)
                for code in [" us ", "CA", "中国", "ZZ", None]]
        sheet = load_workbook(BytesIO(exception_workbook(rows, country_names=names).body)).active
        assert [cell.value for cell in sheet["B"][1:]] == ["美国（自定义）", "加拿大", "中国", "ZZ", None]
    finally:
        db.conn.close()
