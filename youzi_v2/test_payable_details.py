from datetime import date, datetime, timedelta
from threading import Event
from unittest.mock import Mock

import json

import pytest
import requests

from .db.connection import Database
from .db.shipments_repository import ShipmentsRepository
from .services import payable_details as service
from .services import profit_discount_rules
from .services.shipment_profit import check_discount, report
from .services.shipment_dps_mapper import dps_row_to_shipment
from .services.shipment_dps_sync_fields import filter_dps_payload

# Synthetic values: an ID beyond JavaScript's safe integer range and invented tiers.
SYNTHETIC_WAYBILL = str(2**53 + 3)
SYNTHETIC_TIERS = [{"floor": 213, "price": 0.37}, {"floor": 257, "price": 0.93}]


@pytest.fixture(autouse=True)
def synthetic_discount_config(tmp_path, monkeypatch):
    path = tmp_path / "profit-discount.local.json"
    path.write_text(json.dumps({"tiers": SYNTHETIC_TIERS}), encoding="utf-8")
    monkeypatch.setattr(profit_discount_rules, "LOCAL_DISCOUNT_PATH", path)
    return path


def line(**extra):
    return {"id": "a", "expenseId": "freight", "waybillId": SYNTHETIC_WAYBILL,
            "price": "2", "totalPrice": "6", "currency": "1", **extra}


def parse(*rows):
    return service.parse({"code": 200, "data": list(rows)}, SYNTHETIC_WAYBILL, {"freight": "运费"})


def test_duplicate_and_review_invalidation(tmp_path):
    from .services.shipment_profit import profit_overview

    db = Database(tmp_path / "check.db")
    today = date.today()
    first = line(quantity="3")
    second = line(id="b", quantity="3.0", price="2.00", currency="CNY")
    assert service.duplicate_indexes([first, second]) == [0, 1]
    for change in (dict(remark="分摊"), dict(currency="USD"), dict(quantity="4"),
                   dict(price="1"), dict(totalPrice="-6"), dict(expenseId="fee")):
        assert not service.duplicate_indexes([first, dict(second, **change)])
    assert service.duplicate_indexes([dict(first, totalPrice="-6"), dict(second, totalPrice="-6")]) == [0, 1]
    try:
        sid = ShipmentsRepository(db).upsert_by_shipment_no({
            "shipment_no": "TEST", "waybill_id": first["waybillId"], "transit_time": today.isoformat(),
            "receivable_cny": 20, "payable_cny": 12,
        })[0]["id"]

        def save(*lines):
            with db.conn:
                service.save_details(db.conn, first["waybillId"], parse(*lines), "now")
            return report(db, today, today)[0][0]

        row = save(first, second)
        assert row["duplicateExpenses"] and "疑似重复费用" in row["issues"]
        overview = profit_overview([row])
        assert overview["duplicates"] == 1 and overview["pendingProfit"] == 8
        db.conn.execute("INSERT INTO shipment_profit_reviews(shipment_id,note,reviewed_at) VALUES (?,?,?)",
                        (sid, "keep", "checked"))
        same = save(second, dict(first, quantity="3.00", updateTime="later"))
        assert same["reviewedAt"] and same["expenseVersion"] == row["expenseVersion"]
        assert profit_overview([same])["confirmedProfit"] == 8
        changed = save(first, dict(second, quantity="2", price="3"))
        assert changed["note"] == "keep" and changed["reviewedAt"] is None
        assert changed["issues"] == ["应付明细变动"] and not changed["duplicateExpenses"]
        assert changed["expenseVersion"] != same["expenseVersion"]
        assert changed["profit"] == same["profit"]
    finally:
        db.conn.close()


def test_expense_changes(tmp_path, monkeypatch):
    from .routers import shipment_profit as api

    db = Database(tmp_path / "audit.db")
    monkeypatch.setattr(api, "_database", db)
    first = line(quantity="3", remark="暂估")
    bill = first["waybillId"]
    try:
        sid = ShipmentsRepository(db).upsert_by_shipment_no({
            "shipment_no": "TEST", "waybill_id": bill, "transit_time": date.today().isoformat(),
        })[0]["id"]
        db.conn.execute("""INSERT INTO shipment_expense_details(waybill_id, attempted_at, error)
                           VALUES (?, 'initial', 'offline')""", (bill,))
        service.save_details(db.conn, bill, parse(first), "one")
        service.save_details(db.conn, bill, parse(dict(first, price="2.00")), "two")
        assert api.get_expenses(sid)["changes"] == []
        second = line(quantity="4", price="3", totalPrice="12", remark="确认")
        service.save_details(db.conn, bill, parse(second, line(id="b")), "three")
        service.save_details(db.conn, bill, parse(), "four")
        changes = api.get_expenses(sid)["changes"]
        filtered = api.profit_report(date.today(), date.today(), expense="expenseChanges")
        assert filtered["expenseCounts"]["expenseChanges"] == 1
        assert [r["id"] for r in filtered["items"]] == [sid]
        assert len(changes) == 4
        assert all(e["after"] is None and e["recordedAt"] == "four" for e in changes[:2])
        assert sum(e["before"] is None for e in changes) == 1
        modified = next(e for e in changes if e["before"] and e["after"])
        assert modified["before"]["remark"] == "暂估"
        assert all(modified["after"][k] == v for k, v in second.items() if k != "waybillId")
    finally:
        db.conn.close()


def test_cost_analysis(tmp_path):
    from io import BytesIO
    from openpyxl import load_workbook
    from .services.shipment_profit import analyze, export_xlsx

    db = Database(tmp_path / "costs.db")
    today = date.today()
    try:
        def add(bill, kg, volume, payable, *lines):
            ShipmentsRepository(db).upsert_by_shipment_no(dict(
                shipment_no=bill, waybill_id=bill, transit_time=today.isoformat(),
                charged_weight=kg, volume_cbm=volume, payable_cny=payable, receivable_cny=30))
            result = service.parse({"code": 200, "data": [dict(x, waybillId=bill) for x in lines]},
                                   bill, {"freight": "运费"})
            service.save_details(db.conn, bill, result, "now")

        add("A", 2, 1, 7, line(), line(id="b", expenseId="pickup", expenseNameCh="提货费", totalPrice="1"))
        add("B", 6, 0, 18, line(totalPrice="18"))
        add("C", 2, 1, 12, line(), line(id="b", remark="暂估"))
        add("D", 2, 1, 12, line(), line(id="b"))
        add("E", 2, 1, 10, line())
        add("F", 2, 1, 6, line())
        db.conn.execute("UPDATE shipments SET dps_lnoff=257 WHERE waybill_id='F'")
        rows, _ = report(db, today, today)
        groups = analyze(rows, "country")
        group = groups[0]
        assert group["costDone"] == 2 and group["costPending"] == 4
        assert group["estimated"] == 1 and group["estimatedFreight"] == 6
        assert group["completedProfit"] == 35 and group["completedFreight"] == 24
        assert group["freightPerKg"] == 3 and group["freightPerCbm"] == 6
        sheet = load_workbook(BytesIO(export_xlsx(rows, groups, "国家")))["成本分析"]
        assert sheet["K1"].value == "提货费" and sheet["K2"].value == 1
    finally:
        db.conn.close()


def test_daily_discount_recheck(tmp_path, monkeypatch):
    db = Database(tmp_path / "recheck.db")
    today = date.today()
    refresh = Mock()
    monkeypatch.setattr(service, "refresh", refresh)
    try:
        sid = ShipmentsRepository(db).upsert_by_shipment_no({
            "shipment_no": "TEST", "waybill_id": "bill", "transit_time": today.isoformat(),
            "actual_weight": 213, "volume_cbm": 1,
        })[0]["id"]
        for price, expected in [(None, True), ("-1", True), ("-0.37", False)]:
            rows = [line(waybillId="bill", expenseNameCh="运费")]
            if price:
                rows.append(line(id="b", waybillId="bill", expenseId="discount",
                                 expenseNameCh="比重减", price=price))
            result = service.parse({"code": 200, "data": rows}, "bill", {})
            assert result[3] == "ok"
            service.save_details(db.conn, "bill", result, (today - timedelta(days=1)).isoformat())
            refresh.reset_mock()
            service.daily_check(db, tmp_path, Event())
            assert refresh.called == expected
            if expected:
                assert refresh.call_args.args[2] == [sid]
            service.save_details(db.conn, "bill", result, today.isoformat())
            refresh.reset_mock()
            service.daily_check(db, tmp_path, Event())
            refresh.assert_not_called()
    finally:
        db.conn.close()


def test_detail_states():
    pickup = line(id="b", expenseId="pickup", expenseNameCh="提货费")
    assert parse()[1:] == (None, None, "empty")
    assert parse(pickup)[1:] == (None, "6", "missing")
    assert parse(line(), pickup, line(id="c"))[1:] == ("12", "6", "ok")
    assert parse(line(), dict(pickup, currency="USD"))[1:] == (None, None, "ok")
    for extra in ({"remark": "单价暂无"}, {"remark": "费用暂估"}, {"price": 0}, {"totalPrice": "0"}):
        assert parse(line(**extra))[-1] == "estimate"
    for rows in ([line(), line()], [line(waybillId="other")], [line(totalPrice="NaN")]):
        with pytest.raises(ValueError):
            parse(*rows)


@pytest.mark.parametrize("density,price", [
    (213, "-0.37"), (213.01, "-0.37"), (234, "-0.37"), (256.99, "-0.37"),
    (257, "-0.93"), (257.01, "-0.93"), (999, "-0.93"),
])
def test_density_prices(density, price):
    rule = profit_discount_rules.DiscountRule(name="测试规则", channels=[], tiers=SYNTHETIC_TIERS)

    def status(prices, state="ok"):
        row = dict(density=density, expenseState=state,
                   discountLines=json.dumps([[v, "1"] for v in prices]))
        check_discount(row, rule)
        return row["discountStatus"]
    assert status([price, price]) == "matched"
    assert status([price, "0"]) == "discountWrong"
    assert status([price.lstrip("-")]) == "discountWrong"
    assert status([]) == "discountMissing"
    assert status([], "failed") == status([], "unchecked") == "unchecked"


def test_local_discount_defaults_and_saved_rule_precedence(tmp_path, monkeypatch, synthetic_discount_config):
    db = Database(tmp_path / "local-rules.db")
    try:
        monkeypatch.setattr(profit_discount_rules, "LOCAL_DISCOUNT_PATH", tmp_path / "missing.json")
        empty = profit_discount_rules.read_config(db.conn)
        assert not empty.rules[0].enabled and empty.rules[0].tiers == []
        monkeypatch.setattr(profit_discount_rules, "LOCAL_DISCOUNT_PATH", synthetic_discount_config)
        config = profit_discount_rules.read_config(db.conn)
        assert config.rules[0].enabled
        assert [tier.floor for tier in config.rules[0].tiers] == [257, 213]
        synthetic_discount_config.write_text('{"tiers": []}', encoding="utf-8")
        with pytest.raises(ValueError, match="本地比重减配置无效"):
            profit_discount_rules.read_config(db.conn)
        synthetic_discount_config.write_text(json.dumps({"tiers": SYNTHETIC_TIERS}), encoding="utf-8")
        with db.conn:
            saved = profit_discount_rules.save_config(db.conn, empty)
        assert profit_discount_rules.read_config(db.conn) == saved
    finally:
        db.conn.close()


def test_channel_discount_config(tmp_path):
    from .services.profit_discount_rules import DiscountConfig, read_config, save_config
    from decimal import Decimal

    db = Database(tmp_path / "rules.db")
    today = date.today()
    try:
        repo = ShipmentsRepository(db)
        for code in ("A", "B", "C", "D"):
            repo.upsert_by_shipment_no({"shipment_no": code, "waybill_id": code, "channel_code": code,
                                        "transit_time": today.isoformat(), "dps_lnoff": 257})
            db.conn.execute("""INSERT INTO shipment_expense_details
                (waybill_id,items,attempted_at,state) VALUES (?,'[]','now','ok')""", (code,))
        config = read_config(db.conn).model_dump()
        config["rules"].append(dict(name="shared", channels=["A", "B"],
                                    tiers=[dict(floor=100, price=0.1), dict(floor=250, price=0.7)]))
        config["rules"].append(dict(name="off", enabled=False, channels=["D"],
                                    tiers=[dict(floor=100, price=0.1)]))
        with db.conn:
            saved = save_config(db.conn, DiscountConfig(**config))
        assert read_config(db.conn) == saved
        with pytest.raises(ValueError, match="已更新"):
            save_config(db.conn, DiscountConfig(**config))
        rows = {r["shipmentNo"]: r for r in report(db, today, today)[0]}
        for key in ("A", "B"):
            assert rows[key]["discountRule"] == "shared"
            assert rows[key]["discountRate"] == Decimal("-0.7")
            assert rows[key]["discountStatus"] == "discountMissing"
        assert rows["C"]["discountRate"] == Decimal("-0.93")
        assert rows["D"]["discountStatus"] == "disabled" and not rows["D"]["densityWarning"]
        saved.rules[0].enabled = False
        with db.conn:
            save_config(db.conn, saved)
        rows = {r["shipmentNo"]: r for r in report(db, today, today)[0]}
        assert rows["C"]["discountStatus"] == "disabled"
        assert rows["B"]["discountStatus"] == "discountMissing"
        config["rules"][2]["channels"] = ["A"]
        with pytest.raises(ValueError, match="同一渠道"):
            DiscountConfig(**config)
        config["rules"][1]["tiers"][0]["floor"] = 250
        with pytest.raises(ValueError, match="比重下限"):
            DiscountConfig(**config)
    finally:
        db.conn.close()


def test_density_discount_price_only(tmp_path):
    db = Database(tmp_path / "density.db")
    today = date.today()
    try:
        ShipmentsRepository(db).upsert_by_shipment_no({
            "shipment_no": "TEST", "waybill_id": "bill", "transit_time": today.isoformat(),
            "charged_weight": 999, "receivable_cny": 10, "payable_cny": 6,
        })
        for kg, cbm, name, expected in [
            (213, 1, "比重减", False), (214, 1, "运费", True),
            (212, 1, "运费", False), (213, 1, "运费", True),
            (257, 1, "比重减", True), (106.501, 0.5, "104-优惠-比重减", False),
            (210, 0, "比重减", False), (None, 1, "比重减", False),
        ]:
            db.conn.execute("UPDATE shipments SET actual_weight=?, volume_cbm=?", (kg, cbm))
            db.conn.execute("""INSERT OR REPLACE INTO shipment_expense_details
                (waybill_id,items,attempted_at,state) VALUES ('bill',?,'now','ok')""",
                (json.dumps([{"expenseNameCh": name, "price": "-0.37", "currency": "1", "totalPrice": "0"}]),))
            row = report(db, today, today)[0][0]
            assert row["densityWarning"] is expected
            assert (row["discountLabel"] in row["issues"]) is expected
            assert (row["density"] is None) == (not kg or not cbm)

        repo = ShipmentsRepository(db)
        for remote, expected in (("213", False), ("257", True)):
            payload = dps_row_to_shipment({"odd": "TEST", "params": {
                "roughWeightTotal": "213.4", "volumeTotal": "1", "lnoff": remote,
            }})
            assert filter_dps_payload(payload, is_new=True)["dps_lnoff"] == int(remote)
            item, _ = repo.upsert_by_shipment_no(filter_dps_payload(payload, is_new=False))
            row = report(db, today, today)[0][0]
            assert row["density"] == int(remote) and row["densitySource"] == "DPS"
            assert row["densityWarning"] is expected
        repo.update_row(item["id"], {"actual_weight": 188})
        row = report(db, today, today)[0][0]
        assert row["density"] == 188 and row["densitySource"] == "本地计算"
    finally:
        db.conn.close()


def test_daily_schedule_and_restart(tmp_path, monkeypatch):
    path = tmp_path / "schedule.db"
    stop = Event()
    check = Mock()
    monkeypatch.setattr(service, "daily_check", check)
    nine = datetime(2026, 12, 19, 9, tzinfo=service.SHANGHAI)
    db = Database(path)
    try:
        assert not service.run_if_due(db, tmp_path, stop, nine - timedelta(seconds=1))
        check.assert_not_called()
        assert service.run_if_due(db, tmp_path, stop, nine)
        check.assert_called_once_with(db, tmp_path, stop, today=nine.date())
    finally:
        db.conn.close()

    db = Database(path)
    try:
        service.run_if_due(db, tmp_path, stop, nine + timedelta(hours=3))
        assert check.call_count == 1
        late = nine + timedelta(days=3, hours=8)
        service.run_if_due(db, tmp_path, stop, late)
        assert check.call_count == 2
        assert check.call_args.kwargs["today"] == late.date()
        check.side_effect = RuntimeError("interrupted")
        with pytest.raises(RuntimeError):
            service.run_if_due(db, tmp_path, stop, late + timedelta(days=1))
        service.run_if_due(db, tmp_path, stop, late + timedelta(days=1, minutes=1))
        assert check.call_count == 3
        stop.set()
        assert not service.run_if_due(db, tmp_path, stop, late + timedelta(days=2))
    finally:
        db.conn.close()


def test_daily_check_and_recovery(tmp_path, monkeypatch):
    db = Database(tmp_path / "payable.db")
    today = date.today()
    try:
        assert int(float(SYNTHETIC_WAYBILL)) != int(SYNTHETIC_WAYBILL)
        sid = ShipmentsRepository(db).upsert_by_shipment_no({
            "shipment_no": "TEST", "waybill_id": SYNTHETIC_WAYBILL, "transit_time": today.isoformat(),
            "receivable_cny": 10, "payable_cny": 6,
        })[0]["id"]
        monkeypatch.setattr(service, "load_config_json", lambda _: {"dps_getExpenseDetails": {"url": "mock"}})
        monkeypatch.setattr(service, "resolve_dps_authorization", lambda *_: "mock")
        get = Mock()
        monkeypatch.setattr(requests.Session, "get", get)
        get.return_value.status_code = 200
        get.return_value.json.return_value = {"code": 200, "data": [line(expenseNameCh="运费", remark="暂估")]}
        service.daily_check(db, tmp_path, Event())
        service.daily_check(db, tmp_path, Event())
        assert get.call_count == 1
        assert get.call_args.kwargs["params"] == {"WaybillId": SYNTHETIC_WAYBILL}
        row = report(db, today, today)[0][0]
        assert row["expenseState"] == "estimate" and row["category"] == "expense"
        get.side_effect = requests.Timeout()
        assert service.refresh(db, tmp_path, [sid])["failed"] == 1
        failed = report(db, today, today)[0][0]
        assert failed["expenseState"] == "failed" and failed["freight"] == 6
        assert failed["expenseTime"] == row["expenseTime"]
        get.side_effect = None
        get.return_value.json.return_value = {"code": 200, "data": []}
        assert service.refresh(db, tmp_path, [sid])["updated"] == 1
        empty = report(db, today, today)[0][0]
        assert empty["expenseState"] == "empty" and empty["freight"] is None and empty["cost"] == 6
    finally:
        db.conn.close()
