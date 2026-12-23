import sqlite3
import threading
import unittest
from types import SimpleNamespace
from .db.task_history import ensure_schema, save_task, list_tasks, record_event, finish_event, list_events
from .db.task_history import shipment_operations
from .db.connection import Database
from .db.shipments_repository import ShipmentsRepository
from .schemas.shipments import ShipmentUpdateIn


def test_shipment_operation_scope_and_redaction(tmp_path):
    db = Database(tmp_path / 'history.sqlite')
    try:
        repo = ShipmentsRepository(db)
        row = repo.insert_row({'shipment_no': 'A', 'ctns': 1})
        payload = ShipmentUpdateIn(refShipmentNo='private', ctns=1).to_payload()
        updated = repo.update_row(row['id'], payload, edit_action='编辑运单')
        assert updated['refShipmentNo'] == 'private'
        repo.update_row(row['id'], payload, edit_action='编辑运单')
        repo.update_row(row['id'], {'ctns': 2}, edit_action='批量修改')
        record_event(db, 'task', 'B', {}, {'referenceId': 'private'})
        record_event(db, 'task', 'A', {}, {'referenceId': 'private'})
        mark = record_event(db, 'other', 'A', {}, {'type': 0, 'markIds': ['private']})
        finish_event(db, mark, {'ok': True, 'message': 'private'})
        items = shipment_operations(db, row['id'], 'A')
        assert len(items) == 4
        assert 'private' not in str(items)
        assert {i['fields'] for i in items} == {'ref_shipment_no', 'ctns', None}
        assert {i['result'] for i in items} == {'结果待确认', '成功', '已保存'}
        assert repo.delete_row(row['id'])
        assert db.conn.execute("SELECT COUNT(*) FROM shipment_edit_events").fetchone()[0] == 0
    finally:
        db.conn.close()

class TaskHistoryTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        self.db = SimpleNamespace(conn=self.conn, lock=threading.RLock())
        ensure_schema(self.conn)
    def tearDown(self):
        self.conn.close()
    def test_upsert_and_pagination(self):
        save_task(self.db, {'id':'a','started':1,'state':'running'})
        save_task(self.db, {'id':'a','started':1,'state':'done','details':'example'})
        save_task(self.db, {'id':'b','started':2,'state':'failed'})
        self.assertEqual(len(list_tasks(self.db)),2)
        self.assertEqual(list_tasks(self.db,1)[0]['id'],'b')
        self.assertEqual(list_tasks(self.db,1,1)[0]['state'],'done')
    def test_audit_survives_absent_final_result(self):
        event = record_event(self.db,'task','EXAMPLE',{'shipmentId':'OLD'}, {'shipmentId':'NEW','force':True})
        row = list_events(self.db,'task')[0]
        self.assertEqual(row['before']['shipmentId'],'OLD')
        self.assertEqual(row['result'],{})
        finish_event(self.db,event,{'ok':False,'message':'timeout'})
        self.assertEqual(list_events(self.db,'task')[0]['result']['message'],'timeout')
        self.assertEqual(list_events(self.db,'other'),[])
