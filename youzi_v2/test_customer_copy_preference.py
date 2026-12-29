from .db.connection import Database
from .db.customers_repository import CustomersRepository
from .db.shipments_repository import ShipmentsRepository
from .routers import customers
from .schemas.customers import CustomerUpdateIn


def test_copy_preference_per_customer(tmp_path, monkeypatch):
    db = Database(tmp_path / "preferences.db")
    repo = CustomersRepository(db)
    monkeypatch.setattr(customers, "customers_repo", repo)
    shipments = ShipmentsRepository(db)
    try:
        first = repo.create("Alpha")
        assert not first["copyRefShipmentNo"]
        repo.create("Beta")
        for name in ("Alpha", "Beta", "Unknown"):
            shipments.upsert_by_shipment_no({"shipment_no": name, "customer": name})
        customers.update_customer(first["id"], CustomerUpdateIn(copyRefShipmentNo=True))
        repo.sync_from_shipments()
        assert repo.patch(first["id"], note="test")["copyRefShipmentNo"]
        items = shipments.list_rows()["items"]
        assert {r["customer"]: r["copyRefShipmentNo"] for r in items} == {
            "Alpha": True, "Beta": False, "Unknown": False,
        }
        customers.update_customer(first["id"], CustomerUpdateIn(copyRefShipmentNo=False))
        assert not shipments.get_by_shipment_no("Alpha")["copyRefShipmentNo"]
    finally:
        db.conn.close()
