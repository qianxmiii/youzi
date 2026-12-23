from datetime import datetime
from unittest.mock import Mock, patch

import pytest

from .db.connection import Database
from .db.shipments_repository import ShipmentsRepository
from .db.tracking_logs_repository import TrackingLogsRepository
from .services import tracking_number_route as routes

ROW = {"shipmentNo": "TEST", "trackingNumber": "1Z12345678", "waybillId": "wb", "statusCode": "2"}


def test_customer_text_preserves_all_numbers():
    original = "UPS 1Z12345678\nUPS 1Z98765432"
    routes.validate_customer_text("UPS: 1Z12345678, 1Z98765432", original)
    for invalid in (" ", "1Z12345678", "1Z123456789 1Z98765432", original + " UPS 1Z00000000"):
        with pytest.raises(ValueError):
            routes.validate_customer_text(invalid, original)


@pytest.mark.parametrize("separator", ["  ", "\r\n", "\n", "\t", " ", ","])
def test_multiple_main_numbers(separator):
    first, second = "1Z1234567890123456", "1Z6543210987654321"
    row = dict(ROW, trackingNumber=first + separator + second)
    status, preview = routes.classify(row, [], [])
    assert (status, preview) == ("ready", f"UPS {first}\n{second}")
    routes.validate_customer_text(f"UPS:\n{first}\n{second}", preview)
    routes.validate_customer_text(f"UPS {first}\nUPS {second}", preview)
    assert routes.classify(row, [], [f"UPS {first}"]) == ("ready", f"UPS {second}")
    assert routes.classify(row, [], [preview])[0] == "skip"
    with pytest.raises(ValueError):
        routes.validate_customer_text(f"UPS {first}", preview)


def test_classification():
    assert routes.classify(ROW, [], []) == ("ready", "UPS 1Z12345678")
    assert routes.classify(dict(ROW, trackingNumber="Q12345678"), [], []) == ("ready", "Q12345678")
    assert routes.classify(ROW, [], ["ups 1z1234 5678"])[0] == "skip"
    assert routes.classify(ROW, [], ["UPS 1Z123456789"])[0] == "conflict"
    assert routes.classify(ROW, [], ["UPS 1Z87654321"])[0] == "conflict"
    assert routes.classify(dict(ROW, statusCode="3"), [], [])[0] == "skip"
    children = [{"mainTrackingNumber": "1Z12345678", "trackingNumber": "1Z98765432"}]
    assert routes.classify(ROW, children, ["UPS 1Z12345678"]) == ("ready", "UPS 1Z98765432")


@pytest.mark.parametrize("remote,expected", [([], "success"), ([{"nodeDesc":"UPS 1Z12345678"}], "skipped"),
                                            ([{"nodeDesc":"UPS 1Z99999999"}], "skipped")])
@pytest.mark.parametrize("text", ["UPS 1Z12345678", "包裹已交付 UPS\nTracking number: 1Z12345678"])
def test_publish(tmp_path, remote, expected, text):
    db = Database(tmp_path / "sample.db")
    try:
        repo = ShipmentsRepository(db)
        row = repo.insert_row(ROW)
        assert repo.list_rows(pending_tracking_route=True)["total"] == 1
        config = {"dps_updateRoute": {"url": "https://example.invalid/routes"}}
        def read_back(*args):
            if expected == "success":
                TrackingLogsRepository(db).reconcile_dps_nodes("TEST", [
                    {"id":"info", "status":"100", "nodeTime":"2026-12-16 10:11:12", "nodeDesc":text}])
            return dict(failed=0, empty=0, missingWaybillId=0)

        with (
            patch("youzi_v2.services.shipment_route_add.datetime", wraps=datetime) as clock,
            patch("youzi_v2.services.shipment_route_add.load_config_json", return_value=config),
            patch("youzi_v2.services.shipment_route_add.resolve_dps_authorization", return_value="test"),
            patch.object(routes, "query_waybill_route_info", return_value=remote),
            patch.object(routes, "sync_route_status_by_waybill_ids", side_effect=read_back),
            patch("requests.request", return_value=Mock(status_code=200, json=lambda: {"code":200})) as send,
        ):
            clock.now.return_value = datetime(2026, 12, 18, 9, 30, 45)
            result = routes.publish(repo, None, row["id"], "TEST", text, "2026-12-16 10:11:12", "UPS 1Z12345678")
            assert result["status"] == expected
            if expected == "success":
                assert send.call_args.kwargs["json"] == {"status":"100", "nodeDesc":text,
                    "estimatedDeliveryDate":"2027-01-02 09:30:45",
                    "nodeTime":"2026-12-16 10:11:12", "commerceWaybillId":"wb"}
            else:
                send.assert_not_called()
        TrackingLogsRepository(db).reconcile_dps_nodes("TEST", [
            {"id":"info", "status":"100", "nodeTime":"2026-12-16 10:11:12", "nodeDesc":"UPS 1Z12345678"}])
        assert repo.list_rows(pending_tracking_route=True)["total"] == 0
    finally:
        db.conn.close()
