from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select, update

from feedback_lens.api import create_app
from feedback_lens.reports import jobs as worker
from feedback_lens.storage.schema import jobs, report_evidence, report_tasks, reports


@pytest.fixture
def queued(engine, demo):
    scope = {
        "snapshot_id": demo,
        "base": "3.1",
        "target": "3.2",
        "start": "2026-11-02",
        "end": "2026-11-08",
        "platform": "",
        "label_version": "fixed-v1",
    }
    with TestClient(create_app(engine)) as c:
        result = c.post("/evidence?save=true", json=scope).json()
        selected = {"search_id": result["search_id"], "revisions": [result["rows"][0]["id"]]}
        response = c.post("/reports/tasks", json={"scope": scope, "sources": [selected]})
        assert response.status_code == 202
        tid = response.json()["task_id"]
        url = f"/reports/tasks/{tid}"
        assert c.get(url).json()["status"] == "queued"
        yield c, tid, url


def counts(engine):
    with engine.connect() as conn:
        return [
            conn.scalar(select(func.count()).select_from(t)) for t in [reports, report_evidence]
        ]


def test_takeover(engine, queued):
    c, tid, url = queued
    old = worker.claim(engine)
    assert old[0] == tid and not worker.claim(engine)
    assert c.get(url).json()["status"] == "running"
    with engine.begin() as conn:
        conn.execute(update(jobs).values(lease_until=datetime.now() - timedelta(days=1)))
    new = worker.claim(engine)
    assert new[1] != old[1]
    assert not worker.execute(engine, *old)
    assert counts(engine) == [0, 0]
    assert worker.execute(engine, *new)
    result = c.get(url).json()
    assert result["status"] == "completed" and result["attempts"] == 2
    assert not worker.execute(engine, *old)
    assert not worker.claim(engine)
    assert counts(engine) == [1, 1]
    with TestClient(create_app(engine)) as restarted:
        assert restarted.get(url).json() == result
        assert restarted.get(f"/reports/{result['report_id']}/verify").json()["verified"]
    print("stale rejected before and after", result)


@pytest.mark.parametrize("running", [True, False])
def test_cancel(engine, queued, running):
    c, _tid, url = queued
    claim = worker.claim(engine) if running else None
    assert c.post(url + "/cancel", headers={"X-Lens-Confirm": "1"}).json()["status"] == "cancelled"
    if claim:
        assert not worker.execute(engine, *claim)
    assert not worker.claim(engine) and counts(engine) == [0, 0]


def test_worker_rollback(engine, queued):
    c, _tid, url = queued

    def fail(conn, stmt, *args):
        if stmt.is_insert and stmt.table is report_evidence:
            raise RuntimeError("模拟中断")

    claim = worker.claim(engine)
    event.listen(engine, "after_execute", fail)
    try:
        with pytest.raises(RuntimeError, match="模拟中断"):
            worker.execute(engine, *claim)
    finally:
        event.remove(engine, "after_execute", fail)
    assert counts(engine) == [0, 0]
    assert c.get(url).json()["status"] == "failed"
    with engine.connect() as conn:
        assert conn.scalar(select(report_tasks.c.status)) == "queued"
    assert not worker.claim(engine)


def test_incremental_upgrade(tmp_path, monkeypatch):
    import os
    from uuid import uuid4

    from sqlalchemy.engine import make_url
    from sqlalchemy.schema import CreateSchema, DropSchema

    from feedback_lens.storage.db import database
    from scripts.a4_upgrade import check, run_upgrade

    url = os.getenv("LENS_TEST_PG")
    monkeypatch.setenv("LENS_DATABASE_URL", "sqlite://")
    if not url:
        check(tmp_path)
        return
    db = database(url)
    name = "upgrade_" + uuid4().hex
    with db.begin() as conn:
        conn.execute(CreateSchema(name))
    try:
        isolated = make_url(url).update_query_dict({"options": "-csearch_path=" + name})
        monkeypatch.setenv("LENS_DATABASE_URL", isolated.render_as_string(hide_password=False))
        run_upgrade()
    finally:
        with db.begin() as conn:
            conn.execute(DropSchema(name, cascade=True))
        db.dispose()


def test_competing_workers(engine, queued):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    barrier = Barrier(2, timeout=20)

    def pause(conn, stmt, *args):
        if stmt.is_update and stmt.table is jobs:
            barrier.wait()

    event.listen(engine, "before_execute", pause)
    try:
        with ThreadPoolExecutor(2) as pool:
            claims = list(pool.map(worker.claim, [engine, engine]))
    finally:
        event.remove(engine, "before_execute", pause)
    assert claims.count(None) == 1
    assert worker.execute(engine, *next(x for x in claims if x))
    assert counts(engine) == [1, 1]
