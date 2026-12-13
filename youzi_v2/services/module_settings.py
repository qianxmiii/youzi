"""全局模块开关。"""

from ..db.app_settings_table import get_setting, set_setting
from ..db.connection import Database


ORDER_FLOW_MODULE = "order-flow"
MODULE_NAMES = {ORDER_FLOW_MODULE: "订单流转"}


def module_enabled(database: Database, module_id: str) -> bool:
    with database.lock:
        return get_setting(database.conn, f"module.enabled.{module_id}") == "1"


def list_modules(database: Database) -> list[dict]:
    with database.lock:
        return [
            {"id": module_id, "name": name, "enabled": module_enabled(database, module_id)}
            for module_id, name in MODULE_NAMES.items()
        ]


def save_module_enabled(database: Database, module_id: str, enabled: bool) -> dict:
    name = MODULE_NAMES[module_id]
    with database.lock, database.conn:
        set_setting(database.conn, f"module.enabled.{module_id}", "1" if enabled else "0")
    return {"id": module_id, "name": name, "enabled": enabled}
