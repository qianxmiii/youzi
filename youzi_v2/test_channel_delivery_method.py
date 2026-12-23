import sqlite3

import pytest

from .db.channels_repository import ChannelsRepository
from .db.code_tables import _migrate_channel_codes
from .db.code_tables_repository import CodeTablesRepository
from .db.connection import Database
from .schemas.channels import ChannelIn, ChannelUpdateIn
from .services.code_table_excel import build_template_bytes, parse_excel_rows


def test_existing_channels_default_to_both():
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE TABLE channel_codes (code TEXT PRIMARY KEY)")
        conn.execute("INSERT INTO channel_codes VALUES ('TEST')")
        _migrate_channel_codes(conn)
        conn.execute("UPDATE channel_codes SET delivery_method = '都可能'")
        _migrate_channel_codes(conn)
        assert conn.execute("SELECT delivery_method FROM channel_codes").fetchone()[0] == "卡派/快递派"
    finally:
        conn.close()


def test_channel_delivery_method(tmp_path):
    db = Database(tmp_path / "test.db")
    try:
        repo = ChannelsRepository(db)
        original = ChannelIn(code="TEST-METHOD", nameZh="测试", deliveryMethod="卡派")
        row = repo.create(original.model_dump())
        assert row["deliveryMethod"] == "卡派"
        update = ChannelUpdateIn(deliveryMethod="快递派")
        row = repo.update(original.code, update.model_dump(exclude_unset=True))
        assert row["deliveryMethod"] == "快递派"
        assert row["nameZh"] == "测试"
        assert repo.update(original.code, {"nameZh": "测试渠道"})["deliveryMethod"] == "快递派"
        assert repo.list_rows(search=original.code, delivery_method="快递派")["total"] == 1
        assert repo.list_rows(search=original.code, delivery_method="卡派")["total"] == 0
        with pytest.raises(ValueError, match="尾端派送方式"):
            repo.update(original.code, {"deliveryMethod": "未知"})
        codes = CodeTablesRepository(db)
        updated, _ = codes.upsert_row("channel_codes", {"code": original.code, "name_zh": "测试"})
        assert updated["deliveryMethod"] == "快递派"
        path = tmp_path / "example.xlsx"
        path.write_bytes(build_template_bytes("channel_codes"))
        rows, errors = parse_excel_rows("channel_codes", path)
        assert not errors
        sample = rows[0][1]
        sample["code"] = "EXAMPLE-DELIVERY"
        inserted, _ = codes.upsert_row("channel_codes", sample)
        assert inserted["deliveryMethod"] == "卡派"
    finally:
        db.conn.close()
