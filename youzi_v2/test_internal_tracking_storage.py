from unittest.mock import patch

from youzi_v2.services import tracking_sync

import pytest

from youzi_v2.db.connection import Database
from youzi_v2.db.shipments_repository import ShipmentsRepository
from youzi_v2.db.shipment_sla_alerts_repository import ShipmentSlaAlertsRepository
from youzi_v2.db.tracking_logs_repository import TrackingLogsRepository
from youzi_v2.services.tracking_time_writeback import _load_internal_tracks
from youzi_v2.services.shipment_dps_route_status_sync import sync_route_status_by_waybill_ids
from youzi_v2.services.shipment_dps_mapper import dps_row_to_shipment
from youzi_v2.services.shipment_dps_sync_fields import load_dps_sync_fields_config
from youzi_v2.schemas.shipments import ShipmentDpsRouteStatusSyncResult, ShipmentUpdateIn


NODE = {"id": "node", "nodeTime": "2026-12-01 12:00:00", "nodeDesc": "route", "status": "306"}

@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "test.sqlite")
    try:
        ShipmentsRepository(database).insert_row({"shipment_no": "TEST", "status_code": "2"})
        TrackingLogsRepository(database).reconcile_dps_nodes("TEST", [NODE])
        yield database
    finally:
        database.conn.close()


def test_route_status_per_node(db):
    logs = TrackingLogsRepository(db)
    logs.reconcile_dps_nodes("TEST", [
        NODE,
        {**NODE, "id": "info", "nodeDesc": "notice", "status": "100", "statusName": "DPS info"},
        {**NODE, "id": "other", "nodeDesc": "other", "status": "999", "statusName": "Other"},
        {**NODE, "id": "code", "nodeDesc": "unknown", "status": "998"},
    ])
    logs.insert_row("TEST", "2026-11-30 10:00:00", "legacy")
    items = logs.list_by_shipment_no("TEST")["items"]
    assert {r["dpsNodeId"]: (r["dpsStatus"], r["dpsStatusName"]) for r in items} == {
        "node": ("306", "到达目的港"),
        "info": ("100", "信息传递"),
        "other": ("999", "Other"),
        "code": ("998", None),
        None: (None, None),
    }


def test_selected_route_issues_cover_all_unprocessed_shipments(db, tmp_path):
    repo = ShipmentsRepository(db)
    no_ids = ["TEST"] + [f"NOID-{i}" for i in range(51)]
    for no in no_ids[1:]:
        repo.insert_row({"shipment_no": no, "status_code": "2"})
    for no in ("EMPTY", "ERROR", "OK"):
        repo.insert_row({"shipment_no": no, "status_code": "2", "waybill_id": no})
    missing = [f"MISSING-{i}" for i in range(21)]
    selection = missing + no_ids + ["EMPTY", "ERROR", "OK", "ERROR"]
    with patch("youzi_v2.services.shipment_dps_route_status_sync.query_waybill_route_info",
               side_effect=[[], ValueError("PRIVATE_RESPONSE"), [NODE]]) as query:
        result = sync_route_status_by_waybill_ids(repo, tmp_path / "test.json", selection)
    assert query.call_count == 3
    response = ShipmentDpsRouteStatusSyncResult(**result).model_dump(by_alias=True)
    issues = response["routeIssues"]
    assert [r["shipmentNo"] for r in issues] == missing + no_ids + ["EMPTY", "ERROR"]
    assert len(set(r["message"] for r in issues)) == 4
    assert response["notLocal"] == 21 and response["failed"] == 22
    assert response["empty"] == 1 and response["missingWaybillId"] == 52
    assert len(response["errors"]) == 20 and len(response["missingWaybillIdNos"]) == 50
    assert "PRIVATE_RESPONSE" not in str(response)


def test_route_issues_keep_selected_errors_private_and_full_sync_small(db, tmp_path):
    repo = ShipmentsRepository(db)
    repo.update_row(repo.get_by_shipment_no("TEST")["id"], {"waybill_id": "TEST"})
    with patch("youzi_v2.services.shipment_dps_route_status_sync.query_waybill_route_info",
               side_effect=[ValueError("PRIVATE_RESPONSE"), []]):
        selected = sync_route_status_by_waybill_ids(repo, tmp_path / "test.json", ["TEST"])
        full = sync_route_status_by_waybill_ids(repo, tmp_path / "test.json")
    assert selected["failed"] == 1 and "PRIVATE_RESPONSE" not in str(selected)
    assert full["empty"] == 1 and not full["routeIssues"]


def test_expected_delivery_ignores_dps_dates(db, tmp_path):
    repo = ShipmentsRepository(db)
    sid = repo.get_by_shipment_no("TEST")["id"]
    repo.update_row(sid, {"waybill_id": "test-id"})
    node = {**NODE, "estimatedDeliveryDate": "2026-12-30 12:00:00"}
    info = {**node, "id": "info", "nodeTime": "2026-12-02 12:00:00",
            "status": "100", "nodeDesc": "info"}
    mapped = dps_row_to_shipment({"odd": "TEST", "params": {"commerceWaybillRouteInfo": node}})
    assert "expected_delivery_time" not in mapped
    cfg = load_dps_sync_fields_config(tmp_path / "missing.json")
    assert "expected_delivery_time" not in cfg.insert_fields | cfg.update_fields

    def sync(*nodes):
        with patch("youzi_v2.services.shipment_dps_route_status_sync.query_waybill_route_info", return_value=list(nodes)):
            result = sync_route_status_by_waybill_ids(repo, tmp_path / "test.json", ["TEST"])
        assert result["failed"] == 0
        return repo.get_by_shipment_no("TEST")["expectedDeliveryTime"]

    assert not sync(node, info)
    manual = "2026-12-24 00:00:00"
    repo.update_row(sid, ShipmentUpdateIn(expectedDeliveryTime=manual).to_payload())
    assert sync({**node, "estimatedDeliveryDate": None}, info) == manual
    text = {**info, "nodeDesc": "Expected to be delivered on 12/18"}
    assert sync(node, text).startswith("2026-12-18")
    repo.update_row(sid, {"expected_delivery_time": manual})
    assert sync(node, text) == manual
    other = {**info, "id": "other", "nodeTime": "2026-12-03 12:00:00"}
    assert sync(node, text, other) == manual
    repo.update_row(sid, ShipmentUpdateIn(expectedDeliveryTime=None).to_payload())
    assert not sync(node, text, other)
    assert sync(node, text, {**other, "nodeDesc": "Expected to be delivered on 12/25"}).startswith("2026-12-25")


@pytest.mark.parametrize("status, expected", [("3", "3"), ("2", "2"), ("unknown", "2")])
def test_only_status_changes(db, tmp_path, status, expected):
    shipments = ShipmentsRepository(db)
    logs = TrackingLogsRepository(db)
    shipments.update_internal_tracking_summary("TEST", NODE["nodeTime"], NODE["nodeDesc"], log_count=1)
    routes = logs.list_by_shipment_no("TEST")
    response = [{"odd": "TEST", "status": status, "logisticsInfors": [{"description": "PRIVATE_NODE"}]}]
    with patch.object(tracking_sync, "load_logistics_config", return_value={"base_url": "https://example.invalid"}), \
         patch("youzi_v2.services.logistics_tracking.query_logistics_batch", return_value=(response, None)):
        result = tracking_sync.sync_all_tracking(shipments, logs, tmp_path / "test.json", shipment_nos=["TEST"])
    row = shipments.get_by_shipment_no("TEST")
    assert row["statusCode"] == expected
    assert row["latestTrackingDesc"] == NODE["nodeDesc"]
    assert row["latestTrackingTime"] == NODE["nodeTime"]
    assert row["trackingLogCount"] == 1
    assert logs.list_by_shipment_no("TEST") == routes
    assert db.conn.execute("SELECT COUNT(*) FROM wms_tracking_logs").fetchone()[0] == 0
    assert result["logCount"] == 0
    assert "PRIVATE_NODE" not in str(result)
