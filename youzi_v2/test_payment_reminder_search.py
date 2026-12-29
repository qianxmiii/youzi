from .db.connection import Database
from .db.shipment_payment_followups_repository import ShipmentPaymentFollowupsRepository
from .db.shipments_repository import ShipmentsRepository


def test_payment_search_mixed_identifiers(tmp_path):
    db = Database(tmp_path / "test.db")
    try:
        shipments = ShipmentsRepository(db)
        reminders = ShipmentPaymentFollowupsRepository(db)
        for suffix in ("A", "B", "C", "D"):
            shipments.insert_row({
                "shipmentNo": "TEST-" + suffix, "statusCode": "2",
                "customerNo": "PO 01-" + suffix, "refShipmentNo": "REF_" + suffix,
                "customerShipmentId": "BOX-" + suffix, "customer": "Example",
            })

        def find(search):
            return reminders.list_reminders(scope="all_unpaid", search=search)

        for term in ("test-a", "po 01-a", "REF_A", "box-a"):
            assert [r["shipmentNo"] for r in find(term)["items"]] == ["TEST-A"]
        result = find("TEST-A，REF_B\nPO 01-C\tBOX-A;REF_B")
        assert result["total"] == result["scopeCounts"]["all_unpaid"] == 3
        assert {r["shipmentNo"] for r in result["items"]} == {"TEST-A", "TEST-B", "TEST-C"}
        assert find("PO 01")["total"] == 4
        assert find("%")["total"] == 0
    finally:
        db.conn.close()
