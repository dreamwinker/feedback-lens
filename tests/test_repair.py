import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from feedback_lens.api import create_app
from feedback_lens.ingest.service import confirm
from feedback_lens.storage.db import DATA
from feedback_lens.storage.schema import batches, items, reviews, snapshots


@pytest.fixture
def client(engine):
    with TestClient(create_app(engine)) as api:
        yield api


def body(sid):
    return {
        "snapshot_id": sid,
        "base": "3.1",
        "target": "3.2",
        "start": "2026-11-02",
        "end": "2026-11-08",
    }


@pytest.mark.parametrize("endpoint", ["/compare", "/evidence"])
def test_unknown_before_time_and_platform(client, demo, endpoint):
    r = client.post(
        endpoint,
        json=body(demo)
        | {"target": "9.9", "platform": "不存在", "end": "2026-12-07", "start": "2026-12-01"},
    )
    assert r.status_code == 400 and "3.1" in r.json()["detail"] and "3.2" in r.json()["detail"]
    assert client.post(endpoint, json=body(demo) | {"target": "9.9"}).status_code == 400


def test_whitespace(client, demo):
    s = body(demo) | {"target": " 3.2 "}
    assert client.post("/compare", json=s).json()["delta"] == 8
    assert client.post("/evidence", json=s, params={"version": " 3.2 "}).json()["total"] == 54


@pytest.mark.parametrize("target", [" 3.1 ", "   "])
def test_normalize_then_validate(client, demo, target):
    assert client.post("/compare", json=body(demo) | {"target": target}).status_code == 422


def test_empty_window(client, demo):
    s = body(demo) | {"start": "2026-12-01", "end": "2026-12-07"}
    data = client.post("/compare", json=s).json()
    assert data["delta"] is None and "调整时间" in str(data["warnings"])
    assert client.post("/evidence", json=s).json()["total"] == 0


def test_missing_rating(engine, client):
    sid = confirm(engine, (DATA / "edges.csv").read_bytes())
    result = client.post("/compare", json=body(sid)).json()
    assert result["groups"][1]["missing"] == 1 and "全部缺评分" in str(result["warnings"])


HEADER = "app,channel,external_id,version,posted_at,rating,text\n"
CONFLICT = "learn,demo,a,3.1,2026-11-02,1,甲\nlearn,demo,a,3.1,2026-11-02,2,乙\n"


def upload(client, content):
    files = {"file": ("check.csv", content)}
    p = client.post("/imports/preview", files=files).json()
    response = client.post(
        "/imports/" + p["token"] + "/confirm", files=files, headers={"X-Lens-Confirm": "1"}
    )
    return p, response


def state(engine, sid):
    with engine.connect() as c:
        counts = [
            c.scalar(select(func.count()).select_from(t))
            for t in (reviews, items, snapshots, batches)
        ]
        old = c.execute(
            select(reviews).join(items).where(items.c.snapshot_id == sid).order_by(reviews.c.id)
        ).all()
        return counts, old


@pytest.mark.parametrize("case", ["conflict", "invalid", "replay", "subset", "mixed"])
def test_import_states(case, client, engine, demo):
    original = (DATA / "reviews.csv").read_bytes()
    content = {
        "conflict": (HEADER + CONFLICT).encode(),
        "invalid": (HEADER + "learn,demo,a,3.1,2026-11-02,9,甲").encode(),
        "replay": original,
        "subset": b"\n".join(original.splitlines()[:2]),
        "mixed": (HEADER + CONFLICT + "learn,demo,c,3.2,2026-11-03,1,丙").encode(),
    }[case]
    before = state(engine, demo)
    p, r = upload(client, content)
    counts, old = state(engine, demo)
    assert old == before[1]
    assert counts == ([501, 1001, 2, 2] if case == "mixed" else before[0])
    if case in ("invalid", "conflict"):
        assert not p["can_confirm"] and r.status_code == 400 and "snapshot_id" not in r.json()
        assert "无有效行" in p["message"]
    else:
        assert p["can_confirm"] and r.status_code == 200
        assert (r.json()["snapshot_id"] == demo) == (case != "mixed")
        assert p["status"] == {"mixed": "write", "subset": "unchanged", "replay": "replay"}[case]
        if case == "subset":
            assert "未新增" in p["message"]
        if case == "replay":
            assert p["replay"] == demo and p["counts"]["重复"] == 500


def test_exact_handoff_version(client, demo):
    r = client.post("/compare", json=body(demo) | {"target": "9.9"})
    assert r.status_code == 400


def test_direct_conflict_submit(client, demo):
    _, r = upload(client, (HEADER + CONFLICT).encode())
    assert r.status_code == 400, r.json()
