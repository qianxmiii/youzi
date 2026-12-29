from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest
from fastapi import HTTPException

from .services import carrier_pod as pod
from .services import carrier_vendors
from .db.connection import Database
from .db.shipments_repository import ShipmentsRepository


VENDOR = {"apiUrl": "http://test.rtb56.com/api"}
URL = "http://test.rtb56.com/upload/test.pdf"
ROW = {"shipper_hawbcode": "TEST", "pod_url": URL}


@pytest.fixture
def carrier(monkeypatch):
    query = Mock(return_value={"success": 1, "data": [ROW]})
    get = MagicMock()
    response = get.return_value.__enter__.return_value
    response.status_code = 200
    response.iter_content.return_value = [b"%PDF-1.4\n", b"%%EOF"]
    monkeypatch.setattr(pod, "query_rtb56", query)
    monkeypatch.setattr(pod.requests, "get", get)
    return query, get, response


def test_fallback_and_secure_download(carrier):
    query, get, _ = carrier
    query.side_effect = [{"success": 0}, {"success": "1", "data": ROW}]
    assert pod.fetch_pod("TEST", [VENDOR, VENDOR]) == b"%PDF-1.4\n%%EOF"
    assert query.call_args.args[1]["apiUrl"] == "https://test.rtb56.com/api"
    assert query.call_args.kwargs["allow_redirects"] is False
    get.assert_called_once_with("https://test.rtb56.com/upload/test.pdf",
                                timeout=20, stream=True, allow_redirects=False)


@pytest.mark.parametrize("rows, status", [
    ([dict(ROW, pod_url="")], 404),
    ([dict(ROW, shipper_hawbcode="OTHER")], 502),
    ([ROW, ROW], 502),
    ([dict(ROW, pod_url="https://other.rtb56.com/upload/test.pdf")], 502),
    ([dict(ROW, pod_url="https://test.rtb56.com/upload/../api")], 502),
])
def test_reject_unverified_link(carrier, rows, status):
    query, get, _ = carrier
    query.return_value = {"success": 1, "data": rows}
    with pytest.raises(HTTPException) as error:
        pod.fetch_pod("TEST", [VENDOR])
    assert error.value.status_code == status
    get.assert_not_called()


@pytest.mark.parametrize("code, content, status", [
    (302, b"%PDF-1.4\n%%EOF", 502),
    (200, b"<html>", 502),
    (200, b"%PDF-1.4", 502),
    (200, b"%PDF-1.4" + b"x" * 20, 413),
])
def test_reject_invalid_file(monkeypatch, carrier, code, content, status):
    monkeypatch.setattr(pod, "MAX_BYTES", 20)
    response = carrier[2]
    response.status_code = code
    response.iter_content.return_value = [content]
    with pytest.raises(HTTPException) as error:
        pod.fetch_pod("TEST", [VENDOR])
    assert error.value.status_code == status


def test_supplier_does_not_enable_pod():
    assert not pod.pod_vendors(None, None, {"supplier": "森磊", "routeStatus": "601"})


@pytest.mark.parametrize("status", [None, "510", "LAST_MILE_HANDOVER", "DEST_TRANSIT_WAREHOUSE"])
def test_order_status_alone_cannot_enable_pod(monkeypatch, status):
    load = Mock()
    monkeypatch.setattr(pod, "load_vendors_config", load)
    row = {"carrierCode": "森磊", "statusCode": "3", "routeStatus": status}
    assert pod.pod_vendors(None, None, row) == []
    load.assert_not_called()


@pytest.mark.parametrize("status", ["509", "TRUCK_DISPATCH_APPOINTED", "601", "TRACK_SIGNED"])
def test_eligible_route_only_allows_senlei_chain(monkeypatch, status):
    primary = dict(VENDOR, platform="rtb56", name="森磊", id="A", fallbackVendor="森磊2")
    backup = dict(VENDOR, platform="rtb56", name="森磊2", id="B")
    other = dict(VENDOR, platform="rtb56", name="其他", id="C")
    monkeypatch.setattr(pod, "load_vendors_config", lambda _: [primary, backup, other])
    codes = Mock()
    codes.carrier_code_vendor_id_lookup.return_value = {"mapped": "A"}
    monkeypatch.setattr(pod, "CodeTablesRepository", lambda _: codes)
    row = {"carrierCode": "mapped", "routeStatus": status, "statusCode": "2"}
    assert pod.pod_vendors(None, None, row) == [primary, backup]
    assert not pod.pod_vendors(None, None, dict(row, carrierCode="C"))


def test_check_without_pdf_download(carrier):
    query, get, _ = carrier
    pod.fetch_pod("TEST", [VENDOR], check_only=True)
    query.return_value = {"success": 1, "data": [{"shipper_hawbcode": "TEST"}]}
    with pytest.raises(HTTPException) as error:
        pod.fetch_pod("TEST", [VENDOR], check_only=True)
    assert error.value.status_code == 502
    get.assert_not_called()


def test_existing_tracking_response_is_reused(monkeypatch):
    query = Mock(side_effect=[
        {"success": 1, "data": [dict(ROW, pod_url=None)]},
        {"success": 1, "data": [ROW]},
    ])
    monkeypatch.setattr(carrier_vendors, "query_rtb56", query)
    vendor = dict(VENDOR, platform="rtb56")
    states = {}
    carrier_vendors.fetch_tracking_one("TEST", vendor, pod_states=states)
    assert states == {"TEST": "missing"}
    carrier_vendors.fetch_carrier_tracking_for_shipment_row(
        {"shipment_no": "TEST"}, vendor, pod_states=states,
    )
    assert states == {"TEST": "available"}
    assert query.call_count == 2


def test_signed_pod_filter_and_carrier_change():
    db = Database(Path(":memory:"))
    try:
        repo = ShipmentsRepository(db)
        db.conn.executemany(
            "INSERT INTO shipments (id, shipment_no, status_code, carrier_code, created_time, updated_time) "
            "VALUES (?, ?, ?, 'A', '', '')",
            [(str(i), f'TEST{i}', status) for i, status in enumerate(['3', '2', '3', '3', 'DELIVERED', '4'])],
        )
        for i in [0, 1, 4, 5]:
            repo.record_pod_status(f'TEST{i}', 'A', 'missing')
        repo.record_pod_status('TEST3', 'A', 'failed')

        def filtered(state):
            return {r["shipmentNo"] for r in repo.list_rows(pod_status=state, workspace="transit")["items"]}

        assert filtered('missing') == {'TEST0', 'TEST4'}
        assert filtered('unknown') == {'TEST2'}
        assert filtered('failed') == {'TEST3'}
        repo.record_pod_status('TEST4', 'A', 'available')
        assert filtered('available') == {'TEST4'}
        db.conn.execute("UPDATE shipments SET carrier_code = 'B' WHERE id = '0'")
        repo.record_pod_status('TEST0', 'A', 'available')
        assert filtered('unknown') == {'TEST0', 'TEST2'}
        assert not filtered('missing')
        db.conn.execute("UPDATE shipments SET route_status = 'TRUCK_DISPATCH_APPOINTED' WHERE id = '1'")
        assert filtered('missing') == {'TEST1'}
        db.conn.execute("UPDATE shipments SET route_status = 'LAST_MILE_HANDOVER' WHERE id = '1'")
        assert not filtered('missing')
    finally:
        db.conn.close()
