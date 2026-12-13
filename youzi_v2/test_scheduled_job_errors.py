import sqlite3
from threading import Lock
from types import SimpleNamespace

from .db.tracking_sync_jobs_repository import TrackingSyncJobsRepository
from .db.tracking_sync_jobs_table import ensure_schema


def test_scheduled_job_errors():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    try:
        ensure_schema(conn)
        repo = TrackingSyncJobsRepository(SimpleNamespace(conn=conn, lock=Lock()))
        assert repo.job_errors("missing") is None
        job = repo.create_job("carrier", "manual")
        repo.finish_job(
            job, status="partial", total_shipments=60, updated_shipments=0, new_log_count=0,
            errors=[f"DEMO{i}: timeout https://example.invalid/?key=sample Bearer sample" for i in range(60)],
        )
        summary = repo.list_jobs()["items"][0]
        assert summary["errorCount"] == 60 and len(summary["errors"]) == 5
        detail = repo.job_errors(job)
        assert detail["errorCount"] == 60 and len(detail["errors"]) == 50
        assert "sample" not in str(detail) and "sample" not in str(summary)
        assert detail["errors"][0].startswith("DEMO0: timeout")
    finally:
        conn.close()
