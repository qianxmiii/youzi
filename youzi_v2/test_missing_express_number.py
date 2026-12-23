import pytest

from .services.tracking_number_route import preview_fills, preview
from .db.channels_repository import ChannelsRepository
from .db.connection import Database
from .db.shipment_tracking_numbers_repository import ShipmentTrackingNumbersRepository
from .db.shipments_repository import ShipmentsRepository
from .db.tracking_logs_repository import TrackingLogsRepository


def test_missing_express_number(tmp_path):
    db = Database(tmp_path / "test.db")
    try:
        channels = ChannelsRepository(db)
        for code, method in [("EXP", "快递派"), ("BOTH", "卡派/快递派"), ("TRUCK", "卡派")]:
            channels.create({"code": code, "deliveryMethod": method})
        repo = ShipmentsRepository(db)

        def add(sn, **fields):
            return repo.insert_row({"shipmentNo": sn, "channelCode": "EXP", "statusCode": "2", **fields})

        early = add("EARLY", routeStatus="WAREHOUSE_IN")
        add("LOADED", routeStatus="WAREHOUSE_OUT")
        add("SAILED", atd="2026-12-14 08:00:00")
        add("ARRIVED", routeStatus="ARRIVED_POD")
        add("HISTORY", routeStatus="EXPORT_CUSTOMS_RELEASE")
        TrackingLogsRepository(db).reconcile_dps_nodes("HISTORY", [
            {"id":"out", "status":"203", "nodeTime":"2026-12-12 08:00:00", "nodeDesc":"loaded"}])
        add("SIGNED", routeStatus="TRACK_SIGNED")
        add("DELIVERED", statusCode="3")
        add("PREPORT", statusCode="1")
        add("CANCEL", statusCode="4")
        add("MIXED", channelCode="BOTH")
        add("TRUCK", channelCode="TRUCK")
        add("HAS", trackingNumber="1Z123456789")
        add("CHILD")
        ShipmentTrackingNumbersRepository(db).replace_for_shipment("CHILD", "TEST001", ["TEST002"])
        items = repo.list_rows(missing_express_number=True)["items"]
        assert {r["shipmentNo"]:r["missingExpressNumber"] for r in items} == {
            "EARLY":"pending", "LOADED":"overdue", "SAILED":"overdue",
            "ARRIVED":"overdue", "HISTORY":"overdue"}
        assert repo.tracking_freshness_stats()["missingExpressNumber"] == 5
        assert repo.get_by_id(early["id"])["missingExpressNumber"] == "pending"
        assert repo.set_tracking_number_if_empty("EARLY", "1Z11111111")
        assert not repo.set_tracking_number_if_empty("EARLY", "1Z22222222")
        assert repo.get_by_id(early["id"])["missingExpressNumber"] is None
        assert repo.list_rows(missing_express_number=True)["total"] == 4
        assert repo.tracking_freshness_stats()["missingExpressNumber"] == 4
    finally:
        db.conn.close()


def test_batch_fill_preview(tmp_path):
    db = Database(tmp_path / "test.db")
    try:
        ChannelsRepository(db).create({"code": "EXP", "deliveryMethod": "快递派"})
        repo = ShipmentsRepository(db)
        for sn in ("FIRST", "SECOND", "EXISTING", "NOID", "MULTI", "OTHER"):
            repo.insert_row({"shipmentNo": sn, "channelCode": "EXP", "statusCode": "2",
                             "ctns": 2, "waybillId": None if sn == "NOID" else sn})
        repo.set_tracking_number_if_empty("EXISTING", "1Z99999999")
        TrackingLogsRepository(db).reconcile_dps_nodes("OTHER", [
            {"id":"test", "status":"100", "nodeTime":"2026-12-01 10:11:12", "nodeDesc":"UPS 1Z11111111"}])
        rows = preview_fills(repo, "first = UPS 1Z12345678\nSECOND\tQ12345678\nEXISTING 1Z22222222\n"
                                   "NOID＝Q98765432\nOTHER 1Z33333333\nbad\nNOTFOUND 1Z23456789")
        assert [r["status"] for r in rows] == ["ready", "ready", "conflict", "ready", "conflict", "invalid", "invalid"]
        assert rows[0]["text"] == "UPS 1Z12345678"
        assert rows[1]["text"] == "Q12345678"
        assert rows[2]["original"] == "1Z99999999"
        assert rows[3]["localOnly"]
        assert repo.get_by_shipment_no("FIRST")["missingExpressNumber"]
        assert preview_fills(repo, "EXISTING 1Z99999999")[0]["status"] == "skip"
        for text in ("FIRST 1Z12345678\nFIRST 1Z23456789", "FIRST 1Z12345678\nSECOND UPS 1Z12345678"):
            assert all(r["status"] == "conflict" for r in preview_fills(repo, text))
        with pytest.raises(ValueError):
            preview_fills(repo, "FIRST 1Z12345678\n" * 51)
        multi = preview_fills(repo, "MULTI C03AB12345678900001")[0]
        assert len(multi["text"].splitlines()) == 2
        repo.set_tracking_number_if_empty("MULTI", multi["number"])
        assert preview(db, repo.get_by_shipment_no("MULTI"))["text"] == multi["text"]
    finally:
        db.conn.close()
