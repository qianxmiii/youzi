"""持久任务摘要与批量更新审计；业务数据仅存本地数据库。"""
import json
from .datetime_util import now_str

def ensure_schema(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS task_history_deleted (id TEXT PRIMARY KEY)")
    conn.execute("CREATE TABLE IF NOT EXISTS task_history (id TEXT PRIMARY KEY, started INTEGER NOT NULL, payload TEXT NOT NULL, updated_at TEXT NOT NULL)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_task_history_started ON task_history(started DESC)")
    conn.execute("CREATE TABLE IF NOT EXISTS task_operation_events (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, shipment_no TEXT NOT NULL, recorded_at TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL, result_json TEXT NOT NULL)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_task_events_task ON task_operation_events(task_id, id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_task_events_shipment ON task_operation_events(shipment_no, recorded_at DESC)")
    conn.execute("""CREATE TABLE IF NOT EXISTS shipment_edit_events (
        id INTEGER PRIMARY KEY, shipment_id TEXT NOT NULL REFERENCES shipments(id) ON DELETE CASCADE,
        recorded_at TEXT NOT NULL, action TEXT NOT NULL, fields TEXT NOT NULL
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_shipment_edits ON shipment_edit_events(shipment_id, recorded_at DESC)")


def shipment_operations(database, shipment_id, shipment_no):
    """仅展示单票操作摘要，不返回任务载荷、字段值或推送原文。"""
    with database.lock:
        rows = database.conn.execute("""
            SELECT recorded_at, action, fields, NULL, NULL, id FROM shipment_edit_events WHERE shipment_id=?
            UNION ALL
            SELECT recorded_at, NULL, NULL, after_json, result_json, id FROM task_operation_events
            WHERE shipment_no=?
            ORDER BY 1 DESC, 6 DESC LIMIT 100
        """, (shipment_id, shipment_no)).fetchall()
    items = []
    for time, action, fields, after, result, _ in rows:
        outcome = "已保存"
        if after is not None:
            data = json.loads(after)
            action = "批量任务"
            if "markIds" in data:
                action = {0: "增加标识", 1: "移除标识", 2: "编辑标识"}.get(data.get("type"), "更新标识")
            elif "referenceId" in data:
                action = "补录货件号与预约号并推送"
            outcome = {True: "成功", False: "未成功"}.get(json.loads(result).get("ok"), "结果待确认")
        items.append(dict(recordedAt=time, action=action, fields=fields, result=outcome))
    return items

def save_task(database, task):
    with database.lock:
        if database.conn.execute("SELECT 1 FROM task_history_deleted WHERE id=?", (task["id"],)).fetchone():
            return
        database.conn.execute("INSERT INTO task_history VALUES (?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload, updated_at=excluded.updated_at", (task['id'], task['started'], json.dumps(task, ensure_ascii=False), now_str()))
        database.conn.commit()

def list_tasks(database, limit=50, offset=0):
    with database.lock:
        rows = database.conn.execute("SELECT payload FROM task_history ORDER BY started DESC LIMIT ? OFFSET ?", (limit, offset)).fetchall()
    return [json.loads(row[0]) for row in rows]

def record_event(database, task_id, shipment_no, before, after):
    with database.lock:
        cur = database.conn.execute("INSERT INTO task_operation_events (task_id,shipment_no,recorded_at,before_json,after_json,result_json) VALUES (?,?,?,?,?,?)", (task_id,shipment_no,now_str(),json.dumps(before,ensure_ascii=False),json.dumps(after,ensure_ascii=False),'{}'))
        database.conn.commit()
        return cur.lastrowid

def finish_event(database, event_id, result):
    with database.lock:
        database.conn.execute("UPDATE task_operation_events SET result_json=? WHERE id=?", (json.dumps(result,ensure_ascii=False),event_id))
        database.conn.commit()

def list_events(database, task_id):
    with database.lock:
        rows = database.conn.execute("SELECT shipment_no, recorded_at, before_json, after_json, result_json FROM task_operation_events WHERE task_id=? ORDER BY id", (task_id,)).fetchall()
    return [{'shipmentNo':r[0], 'recordedAt':r[1], 'before':json.loads(r[2]), 'after':json.loads(r[3]), 'result':json.loads(r[4])} for r in rows]


def delete_task(database, task_id):
    """真正删除任务和关联操作明细，墓碑阻止延迟快照重新生成记录。"""
    with database.lock:
        row = database.conn.execute('SELECT payload FROM task_history WHERE id=?',(task_id,)).fetchone()
        if row is None: raise KeyError(task_id)
        if json.loads(row[0]).get('resumable'):
            raise ValueError('每日同步尚未完成，请先继续未完成任务')
        if json.loads(row[0]).get('state') == 'running':
            raise ValueError('运行中或结果待确认的记录不能删除，可先核对结果')
        try:
            database.conn.execute('INSERT OR IGNORE INTO task_history_deleted VALUES (?)',(task_id,))
            database.conn.execute('DELETE FROM task_operation_events WHERE task_id=?',(task_id,))
            database.conn.execute('DELETE FROM task_history WHERE id=?',(task_id,))
            database.conn.commit()
        except Exception:
            database.conn.rollback()
            raise
