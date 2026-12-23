from datetime import date
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch

import pytest
from openpyxl import load_workbook

from .db.connection import Database
from .db.shipments_repository import ShipmentsRepository
from .services import profit_discount_rules
from .services.shipment_dps_mapper import dps_row_to_shipment
from .services.shipment_dps_sync_fields import filter_dps_payload
from .services.shipment_profit import analyze, export_xlsx, refresh_finance, report, summarize


@pytest.fixture(autouse=True)
def no_local_discount_config(tmp_path, monkeypatch):
    monkeypatch.setattr(profit_discount_rules, "LOCAL_DISCOUNT_PATH", tmp_path / "missing.json")


def test_payable_reconciliation(tmp_path):
    from .services.shipment_profit import reconcile_payable
    import json

    lines = [{"currency": "1", "totalPrice": "15.315"}, {"currency": "CNY", "totalPrice": "-3.21"}]
    assert reconcile_payable(lines, "12.11", "ok")["payableDifference"] == 0
    assert reconcile_payable(lines, "13.11", "ok")["payableDifference"] == -1
    assert reconcile_payable(lines, "12.10", "ok")["payableDifference"] == Decimal("0.01")
    for state in ("unchecked", "failed"):
        assert reconcile_payable(lines, "12", state)["payableDifference"] is None
    assert reconcile_payable(lines, None, "ok")["payableDifference"] is None
    assert reconcile_payable(lines + [{"currency": "USD", "totalPrice": "1"}], 12, "ok")["detailTotal"] is None
    assert reconcile_payable([{"currency": "1"}], 12, "ok")["detailTotal"] is None
    assert reconcile_payable([], 12, "empty")["payableDifference"] == -12
    db = Database(tmp_path / "totals.db")
    try:
        today = date.today()
        ShipmentsRepository(db).upsert_by_shipment_no(dict(shipment_no="TEST", waybill_id="demo",
            transit_time=today.isoformat(), receivable_cny=20, payable_cny=12))
        db.conn.execute("""INSERT INTO shipment_expense_details
            (waybill_id,items,attempted_at,state) VALUES ('demo',?,'now','ok')""", (json.dumps(lines),))
        rows, _ = report(db, today, today)
        assert rows[0]["issues"] == ["应付合计不符"]
        assert summarize(rows)["pending"] == 1
        sheet = load_workbook(BytesIO(export_xlsx(rows, [], "客户"))).active
        assert list(sheet.values)[1][-2:] == (12.11, 0.11)
    finally:
        db.conn.close()


def test_freight_comparison(tmp_path):
    import json
    from datetime import timedelta
    from .services.freight_comparison import FreightConfig, unit_price

    db = Database(tmp_path / "comparison.db")
    repo = ShipmentsRepository(db)
    today = date.today()

    def add(no, days, price, weight=100, channel="A", status="2", currency="1", error=None, country="US"):
        repo.upsert_by_shipment_no(dict(shipment_no=no, waybill_id=no, channel_code=channel, country_code=country,
            transit_time=(today - timedelta(days=days)).isoformat(), status_code=status,
            charged_weight=weight, receivable_cny=100, payable_cny=80))
        item = dict(expenseNameCh="运费", currency=currency, price=price, quantity=weight,
                    totalPrice=weight * price)
        db.conn.execute("""INSERT INTO shipment_expense_details
            (waybill_id,items,attempted_at,state,error) VALUES (?,?,'now','ok',?)""",
            (no, json.dumps([item]), error))
        return item

    try:
        for i, days in enumerate([30, 15, 9, 5, 1]):
            add(str(i), days, [8, 9, 10, 11, 55][i], weight=299)
        add("expired", 31, 30)
        add("other", 4, 30, channel="B")
        add("other_country", 4, 30, country="CA")
        add("no_country", 0, 30, country="")
        add("below", 4, 30, weight=99)
        add("next", 4, 30, weight=300)
        add("cancelled", 4, 30, status="4")
        add("foreign", 4, 30, currency="USD")
        add("failed", 4, 30, error="offline")
        item = add("hit", 0, 11.5)
        add("ok", 0, 11.49)
        add("few", 0, 50, weight=300)
        assert unit_price([item, item], 100) is None
        assert unit_price([item], 101) is None
        assert unit_price([dict(item, totalPrice=1)], 100) is None
        for start in (today, today - timedelta(days=35)):
            rows = {r["shipmentNo"]: r for r in report(db, start, today)[0]}
            assert rows["no_country"]["freightComparison"] is None
            info = rows["hit"]["freightComparison"]
            assert info["median"] == 10 and info["samples"] == 5
            assert info["alert"] and info["change"] == 15
            assert "运费单价上涨" in rows["hit"]["issues"]
            assert not rows["ok"]["freightAlert"]
            assert rows["few"]["freightComparison"]["samples"] == 1
            assert rows["few"]["freightComparison"]["median"] is None
        config = FreightConfig(enabled=False)
        assert all(not r["freightComparison"] for r in report(db, today, today, freight_config=config)[0])
        config = FreightConfig(breaks=[500, 200], minimum=1)
        assert config.breaks == [200, 500]
        rows = {r["shipmentNo"]: r for r in report(db, today, today, freight_config=config)[0]}
        assert rows["hit"]["freightComparison"]["median"] == 30
    finally:
        db.conn.close()


def test_profit_history(tmp_path):
    from .services.shipment_profit import finance_history

    path = tmp_path / "history.db"
    db = Database(path)
    repo = ShipmentsRepository(db)
    today = date.today()
    try:
        sid = repo.upsert_by_shipment_no(dict(shipment_no="TEST", transit_time=today.isoformat(),
                                              receivable_cny=100, payable_cny=70))[0]["id"]
        assert not finance_history(db, sid)
        repo.update_row(sid, {"payable_cny": 70})
        assert not finance_history(db, sid)
        repo.update_row(sid, {"payable_cny": 75, "profit_cny": 25, "profit_rate": 25})
        data = finance_history(db, sid)
        assert len(data) == 1
        changes = {r["field"]: r for r in data[0]["changes"]}
        assert changes["cost"]["delta"] == 5
        assert changes["profit"]["delta"] == changes["rate"]["delta"] == -5
        assert changes["dpsProfit"]["before"] is None and changes["dpsRate"]["delta"] is None
        repo.upsert_by_shipment_no(dict(shipment_no="TEST", receivable_cny=125))
        assert report(db, today, today)[0][0]["historyCount"] == 2
        db.conn.close()
        db = Database(path)
        assert finance_history(db, sid)[0]["changes"][0]["after"] == 125
        with db.conn:
            db.conn.execute("UPDATE shipments SET profit_rate=NULL WHERE id=?", (sid,))
        assert finance_history(db, sid)[0]["changes"] == [
            dict(field="dpsRate", before=25, after=None, delta=None)]
        ShipmentsRepository(db).delete_row(sid)
        assert not finance_history(db, sid)
    finally:
        db.conn.close()


def test_channel_profit_warnings(tmp_path):
    import pytest
    from .services.profit_discount_rules import WarningConfig, read_config, read_warnings, save_config

    db = Database(tmp_path / "warning.db")
    day = date.today()
    repo = ShipmentsRepository(db)

    def rows():
        return {r["shipmentNo"]: r for r in report(db, day, day)[0]}

    try:
        for no, channel, cost, weight in [
            ("rate", "A", 91, 1), ("unit", "B", 80, 21), ("both", "B", 95, 10),
            ("equal", "A", 90, 10), ("skip", "C", 95, 10), ("fallback", "D", 95, 10),
            ("no-weight", "A", 91, None), ("missing", "A", None, 10),
        ]:
            repo.upsert_by_shipment_no(dict(shipment_no=no, channel_code=channel,
                transit_time=day.isoformat(), receivable_cny=100, payable_cny=cost, charged_weight=weight))
        assert not any(r["lowProfit"] for r in rows().values())
        rules = [dict(name="fallback", channels=[], minPerKg=1),
                 dict(name="shared", channels=["A", "B"], minRate=10, minPerKg=1),
                 dict(name="off", channels=["C"], enabled=False)]
        config = WarningConfig(revision=0, rules=rules)
        with db.conn:
            updated = save_config(db.conn, config)
        assert read_warnings(db.conn) == updated and read_config(db.conn).revision == 0
        data = rows()
        assert data["rate"]["lowRate"] and not data["rate"]["lowPerKg"]
        assert not data["unit"]["lowRate"] and data["unit"]["lowPerKg"]
        assert data["both"]["lowRate"] and data["both"]["lowPerKg"]
        assert data["both"]["category"] == "abnormal" and data["both"]["warningRule"] == "shared"
        assert data["no-weight"]["lowRate"] and not data["no-weight"]["lowPerKg"]
        assert data["fallback"]["lowPerKg"] and not data["fallback"]["lowRate"]
        assert not any(data[k]["lowProfit"] for k in ("equal", "missing", "skip"))
        with pytest.raises(ValueError):
            save_config(db.conn, config)
        with pytest.raises(ValueError):
            WarningConfig(revision=0, rules=rules + [dict(name="duplicate", channels=["A"], minRate=5)])
        with pytest.raises(ValueError):
            WarningConfig(revision=0, rules=[dict(name="empty", channels=[])])
    finally:
        db.conn.close()


def test_complete_period_deltas():
    from .services.shipment_profit import period_changes

    for dimension, keys in [
        ("month", ["2025-01", "2025-12", "2026-01", "2026-02"]),
        ("week", ["2024-12-30", "2025-12-22", "2025-12-29", "2026-01-05"]),
    ]:
        groups = [dict(name=name, completedProfit=n) for n, name in enumerate(keys)]
        period_changes(groups, dimension, date(2024, 12, 30),
                       date(2026, 2, 5) if dimension == "month" else date(2026, 1, 6))
        assert groups[2]["yearDelta"] == 2 and groups[2]["periodDelta"] == 1
        assert "periodDelta" not in groups[1] and "periodDelta" not in groups[3]


def test_analysis_group_membership():
    rows = [dict(id=str(i), transitTime=day, customer=customer, channel=channel, country=country,
                 income=None, cost=None, category="missing")
            for i, (day, customer, channel, country) in enumerate([
                ("2026-12-31", "ABC", None, "US"),
                ("2027-01-01", "ABC2", "", "US"),
                ("2027-01-04", "ABC", "A", "CA"),
            ])]
    for dimension, expected in {
        "customer": {"ABC": ["0", "2"], "ABC2": ["1"]},
        "channel": {"未填写": ["0", "1"], "A": ["2"]},
        "country": {"US": ["0", "1"], "CA": ["2"]},
        "week": {"2026-12-28": ["0", "1"], "2027-01-04": ["2"]},
        "month": {"2026-12": ["0"], "2027-01": ["1", "2"]},
    }.items():
        groups = analyze(rows, dimension, include_ids=True)
        assert {g["name"]: g["shipmentIds"] for g in groups} == expected
        assert all(g["count"] == g["pending"] == g["incomplete"] == len(g["shipmentIds"]) for g in groups)


def test_weekly_profit_and_review_reset(tmp_path):
    db = Database(tmp_path / "profit.db")
    repo = ShipmentsRepository(db)
    start, end = date(2026, 12, 7), date(2026, 12, 13)

    def add(no, cost, rate, **extra):
        row = {"odd": no, "transitTime": "2026-12-07 00:00:00", "receivable": 100,
               "proRecCharge": cost, "profitRate": rate, **extra}
        mapped = filter_dps_payload(dps_row_to_shipment(row), is_new=True)
        return repo.upsert_by_shipment_no(mapped)[0]["id"]

    try:
        sid = add("HALF", 50, "50%", transitTime="2026-12-13 23:59:59")
        add("HIGH", 49, 51)
        add("ROUND", 65.42, 35)
        add("DIFF", 70, 36)
        add("LOSS", 101, -1)
        add("ZERO", 100, 0)
        add("MISSING", None, 100)
        add("NEXT", 70, 30, transitTime="2026-12-14 00:00:00")
        add("FCL", 70, 30, channelCode="FC-整柜")
        add("OLD", 70, 30, transitTime=None, warehouseEntryTime="2026-12-08")
        rows, threshold = report(db, start, end)
        assert threshold == 50
        assert {r["shipmentNo"]: r["issues"] for r in rows} == {
            "HALF": [], "HIGH": ["疑似漏录"], "ROUND": [], "DIFF": ["利润率差异"],
            "LOSS": ["负利润"], "ZERO": ["零利润"], "MISSING": ["应付未录"],
        }
        totals = summarize(rows)
        assert totals["profit"] == Decimal("164.58")
        assert totals["rate"] == Decimal("27.43")
        assert totals["pending"] == 5
        groups = analyze(rows, "week")
        assert len(groups) == 1 and groups[0]["name"] == "2026-12-07"
        book = load_workbook(BytesIO(export_xlsx(rows, groups, "周一")))
        assert book.active.max_row == 8
        assert book.worksheets[1]["F2"].value == 27.43
        db.conn.execute("INSERT INTO shipment_profit_reviews (shipment_id, note, reviewed_at) VALUES (?, 'keep', 'checked')", (sid,))
        repo.update_row(sid, {"payable_cny": 50})
        assert report(db, start, end)[0][0]["category"] == "reviewed"
        data = {"rows": [{"odd": "HALF", "proRecCharge": 70, "params": {"profitRate": "30%"}}]}
        with patch("youzi_v2.services.shipment_profit.query_shipments_by_order", return_value=(data, None)):
            result = refresh_finance(db, tmp_path, ["HALF", "HALF", "UNKNOWN"])
        assert result["updated"] == 1 and result["failed"] == 1
        assert report(db, start, end)[0][0]["historyCount"] == 1
        changed = report(db, start, end)[0][0]
        assert changed["category"] == "changed" and changed["note"] == "keep"
        assert filter_dps_payload({"transit_time": "2026-12-09"}, is_new=False)["transit_time"] == "2026-12-09"
    finally:
        db.conn.close()
