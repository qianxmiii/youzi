from datetime import datetime
from types import SimpleNamespace

import pytest

from .db.app_settings_table import get_setting, set_setting
from .db.code_tables_repository import CodeTablesRepository, list_table_meta
from .db.connection import Database
from .services import expense_types as service


@pytest.mark.parametrize("last,due", [
    ("2028-01-31 12:00:00", "2028-02-29 12:00:00"),
    ("2027-01-31 12:00:00", "2027-02-28 12:00:00"),
    ("2027-12-15 12:00:00", "2028-01-15 12:00:00"),
])
def test_calendar_month(last, due):
    boundary = datetime.fromisoformat(due)
    assert not service.is_due(last, boundary.replace(hour=11))
    assert service.is_due(last, boundary)


def test_sync_catalog(tmp_path, monkeypatch):
    db = Database(tmp_path / "test.db")
    repo = CodeTablesRepository(db)
    table = "expense_type_codes"
    # Synthetic identifier that cannot round-trip through a JavaScript Number.
    code = str(10**19 + 2**53 + 1)
    assert int(float(code)) != int(code)
    row = {"id": code, "expenseNameCh": "运费", "expenseNameEn": "Freight", "remark": "测试"}
    payload = {"code": 200, "data": [row]}
    calls = []

    def request(*args, **kwargs):
        calls.append(args)
        return SimpleNamespace(status_code=200, json=lambda: payload)

    monkeypatch.setattr(service, "load_config_json", lambda _: {"dps_getExpenseType": {"url": "mock"}})
    monkeypatch.setattr(service, "resolve_dps_authorization", lambda *_: "mock")
    monkeypatch.setattr(service.requests, "request", request)
    try:
        assert any(t["table"] == table for t in list_table_meta())
        assert service.sync_expense_types(db, tmp_path)["count"] == 1
        assert service.sync_expense_types(db, tmp_path) is None
        assert len(calls) == 1
        assert repo.list_rows(table, search="测试")["items"][0]["code"] == code
        with pytest.raises(ValueError):
            repo.set_active(table, code, False)
        old = "2000-01-01 00:00:00"
        set_setting(db.conn, service.LAST_SYNC, old)
        db.conn.commit()
        for bad in ([], [row, row], [row, {}]):
            payload["data"] = bad
            with pytest.raises(ValueError):
                service.sync_expense_types(db, tmp_path)
            assert get_setting(db.conn, service.LAST_SYNC) == old
            assert repo.get_row(table, code)["isActive"]
        payload["data"] = [dict(row, id="2")]
        service.sync_expense_types(db, tmp_path)
        assert not repo.get_row(table, code)["isActive"]
        payload["data"] = [dict(row, expenseNameEn="Updated")]
        service.sync_expense_types(db, tmp_path, force=True)
        assert repo.get_row(table, code)["nameEn"] == "Updated"
        assert repo.get_row(table, code)["isActive"]
    finally:
        db.conn.close()
