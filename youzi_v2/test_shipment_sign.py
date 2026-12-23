import sqlite3
from threading import Lock
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from .db.shipments_repository import ShipmentsRepository, TABLE_NAME
from .schemas.shipments import ShipmentSignIn
from .services import shipment_sign as service


@pytest.fixture
def setup_sign(monkeypatch):
    conn = sqlite3.connect(":memory:")
    conn.execute(f"CREATE TABLE {TABLE_NAME}(id, waybill_id, status_code, updated_time, delivered_time)")
    conn.executemany(f"INSERT INTO {TABLE_NAME} VALUES (?, ?, '2', NULL, NULL)", [("a", "001"), ("b", "002")])
    conn.commit()
    repo = ShipmentsRepository(SimpleNamespace(conn=conn, lock=Lock()))
    def fetch(key):
        row = conn.execute(f"SELECT waybill_id, status_code FROM {TABLE_NAME} WHERE id=?", (key,)).fetchone()
        return row and dict(waybillId=row[0], statusCode=row[1], shipmentNo=key)
    monkeypatch.setattr(repo, "get_by_id", fetch)
    monkeypatch.setattr(service, "load_config_json", lambda _: {
        "dps_updateOrderStatus": {"url": "https://example.invalid/sign", "method": "PUT"},
        "dps_authorization": "test",
    })
    request = Mock()
    request.return_value.status_code = 200
    request.return_value.json.return_value = {"code": 200}
    monkeypatch.setattr(service.requests, "request", request)
    refresh = Mock(side_effect=lambda repo, path, nos: {"updated": len(nos), "unchanged": 0})
    monkeypatch.setattr(service, "sync_route_status_by_waybill_ids", refresh)
    yield repo, request
    conn.close()


def test_sign_batch(setup_sign):
    repo, request = setup_sign
    assert service.sign_orders(repo, None, ["a", "b"]) == {"count": 2, "routesRefreshed": 2}
    service.sync_route_status_by_waybill_ids.assert_called_once_with(repo, None, ["a", "b"])
    assert request.call_args.args[0] == "PUT"
    assert request.call_args.kwargs["json"] == {"status": "3", "commerceWaybillIds": ["001", "002"]}
    assert repo._conn.execute(f"SELECT status_code, delivered_time FROM {TABLE_NAME}").fetchall() == [("3", None)] * 2
    with pytest.raises(ValueError):
        service.sign_orders(repo, None, ["a"])
    request.assert_called_once()


def test_sign_route_refresh_failure_does_not_repeat_sign(setup_sign):
    repo, request = setup_sign
    service.sync_route_status_by_waybill_ids.side_effect = RuntimeError("unavailable")
    assert service.sign_orders(repo, None, ["a"]) == {"count": 1, "routesRefreshed": 0}
    assert repo.get_by_id("a")["statusCode"] == "3"
    request.assert_called_once()


@pytest.mark.parametrize("status,wb", [("4", "002"), ("1", "002"), ("2", ""), ("2", "001")])
def test_invalid_batch(setup_sign, status, wb):
    repo, request = setup_sign
    repo._conn.execute(f"UPDATE {TABLE_NAME} SET status_code=?, waybill_id=? WHERE id='b'", (status, wb))
    with pytest.raises(ValueError):
        service.sign_orders(repo, None, ["a", "b"])
    request.assert_not_called()
    service.sync_route_status_by_waybill_ids.assert_not_called()


@pytest.mark.parametrize("code", [401, 500, None, "timeout"])
def test_no_optimistic_write(setup_sign, code):
    repo, request = setup_sign
    request.return_value.json.return_value = {"code": code}
    if code == "timeout":
        request.side_effect = service.requests.Timeout()
    with pytest.raises(ValueError):
        service.sign_orders(repo, None, ["a"])
    request.assert_called_once()
    assert repo.get_by_id("a")["statusCode"] == "2"
    service.sync_route_status_by_waybill_ids.assert_not_called()


def test_signed_route_id_is_available_for_manual_delete(tmp_path, monkeypatch):
    from .db.connection import Database
    from .db.tracking_logs_repository import TrackingLogsRepository
    from .services import shipment_dps_route_status_sync as sync

    db = Database(tmp_path / "test.sqlite")
    try:
        repo = ShipmentsRepository(db)
        row = repo.insert_row({"shipment_no": "TEST", "waybill_id": "001", "status_code": "2"})
        monkeypatch.setattr(service, "load_config_json", lambda _: {
            "dps_updateOrderStatus": {"url": "https://example.invalid/sign"},
            "dps_authorization": "test",
        })
        response = Mock(status_code=200)
        response.json.return_value = {"code": 200}
        monkeypatch.setattr(service.requests, "request", Mock(return_value=response))

        def query(_, waybill_id):
            assert waybill_id == "001"
            assert repo.get_by_id(row["id"])["statusCode"] == "3"
            return [{"id": "signed-node", "status": "601", "commerceWaybillId": "001",
                     "nodeTime": "2026-12-01 12:30:00", "nodeDesc": "Signed for"}]

        fetch = Mock(side_effect=query)
        monkeypatch.setattr(sync, "query_waybill_route_info", fetch)
        assert service.sign_orders(repo, None, [row["id"]])["routesRefreshed"] == 1
        fetch.assert_called_once()
        logs = TrackingLogsRepository(db)
        item, = logs.list_by_shipment_no("TEST")["items"]
        assert item["dpsNodeId"] == "signed-node"
        assert logs.get_dps_node("TEST", item["id"])["dps_status"] == "601"
    finally:
        db.conn.close()


def test_status_cannot_be_overridden():
    with pytest.raises(ValueError):
        ShipmentSignIn(ids=["a"], status="4")
