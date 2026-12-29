import unittest
from pathlib import Path
from unittest.mock import patch

from youzi_v2.db.connection import Database
from youzi_v2.db.shipments_repository import ShipmentsRepository
from youzi_v2.services import shipment_dps_sync as sync


class BatchCreateTests(unittest.TestCase):
    def setUp(self):
        db = Database(Path(":memory:"))
        self.addCleanup(db.conn.close)
        self.repo = ShipmentsRepository(db)
        self.config = Path("unused.json")
        self.repo.insert_row({"shipment_no": "TEST-OLD", "customer": "original"})

    @patch("youzi_v2.services.commerce_marks.migrate_legacy_catalog")
    @patch.object(sync, "query_shipments_by_order")
    def test_only_requested_new_rows(self, query, _migrate):
        query.return_value = ({"rows": [
            {"odd": "TEST-OLD"}, {"odd": "TEST-OTHER"},
            {"odd": "TEST-NEW"}, {"odd": "TEST-NEW"},
        ]}, None)
        rows = sync.create_missing_shipments(
            self.repo, self.config, ["TEST-OLD", "TEST-NEW", "TEST-MISSING"])
        query.assert_called_once_with(["TEST-NEW", "TEST-MISSING"], self.config)
        self.assertEqual([row["kind"] for row in rows], ["existing", "created", "failed"])
        self.assertEqual(self.repo.get_by_shipment_no("TEST-OLD")["customer"], "original")
        self.assertIsNone(self.repo.get_by_shipment_no("TEST-OTHER"))
        self.assertIsNone(self.repo.get_by_shipment_no("TEST-MISSING"))
        again = sync.create_missing_shipments(self.repo, self.config, ["TEST-NEW"])
        self.assertEqual(again[0]["kind"], "existing")
        self.assertEqual(query.call_count, 1)

    @patch("youzi_v2.services.commerce_marks.migrate_legacy_catalog")
    def test_created_during_query(self, _migrate):
        def query(nos, config):
            self.repo.insert_row({"shipment_no": nos[0], "customer": "manual"})
            return {"rows": [{"odd": nos[0]}]}, None

        with patch.object(sync, "query_shipments_by_order", query):
            rows = sync.create_missing_shipments(self.repo, self.config, ["TEST-RACE"])
        self.assertEqual(rows[0]["kind"], "existing")
        self.assertEqual(self.repo.get_by_shipment_no("TEST-RACE")["customer"], "manual")
