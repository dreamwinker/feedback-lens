import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from feedback_lens.api import create_app
from feedback_lens.storage.db import DATA
from feedback_lens.storage.schema import reviews


@pytest.fixture
def client(engine):
    with TestClient(create_app(engine)) as c:
        yield c


def test_import_api(engine, client):
    assert client.get("/").status_code == 200
    file = (DATA / "reviews.csv").read_bytes().replace(b"rating", b"stars")
    payload = {"files": {"file": ("a.csv", file)}, "data": {"mapping": '{"rating":"stars"}'}}
    missing = client.post(
        "/imports/preview",
        files=payload["files"],
        data={"mapping": '{"rating":"stars","version":"missing"}'},
    )
    assert missing.status_code == 400
    preview = client.post("/imports/preview", **payload).json()
    assert preview["counts"]["新增"] == 500
    with engine.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(reviews)) == 0
    path = "/imports/" + preview["token"] + "/confirm"
    assert client.post(path, **payload).status_code == 403
    headers = {"X-Lens-Confirm": "1"}
    snap = client.post(path, **payload, headers=headers).json()["snapshot_id"]
    assert client.post(path, **payload, headers=headers).status_code == 409
    assert client.post("/imports/preview", **payload).json()["replay"] == snap
    assert client.get("/").status_code == 200


def test_validation(client, demo):
    body = {
        "snapshot_id": demo,
        "base": "3.1",
        "target": "3.2",
        "start": "2026-11-02",
        "end": "2026-11-08",
    }
    assert client.post("/compare", json=body).json()["delta"] == 8
    for bad in [
        {"target": "3.1"},
        {"sql": "anything"},
        {"end": "2026-11-01"},
        {"mode": "上线前后"},
    ]:
        assert client.post("/compare", json=body | bad).status_code == 422
    assert client.post("/evidence?version=4.1", json=body).status_code == 400
    assert client.post("/imports/preview", files={"file": ("bad.csv", b"\xff")}).status_code == 400


def test_revised_evidence_uses_historical_labels(client, demo):
    body = {
        "snapshot_id": demo,
        "base": "3.1",
        "target": "3.2",
        "start": "2026-11-02",
        "end": "2026-11-08",
    }
    path = "/evidence?version=3.2&issue=播放卡顿"
    row = client.post(path, json=body).json()["rows"][0]
    content = f"""app,channel,external_id,version,posted_at,platform,rating,text
learn,demo,{row["external_id"]},3.2,2026-11-05,iOS,1,修订内容"""
    files = {"file": ("revision.csv", content.encode())}
    token = client.post("/imports/preview", files=files).json()["token"]
    newer = client.post(
        f"/imports/{token}/confirm", files=files, headers={"X-Lens-Confirm": "1"}
    ).json()
    assert client.post(path, json=body | newer).json()["total"] == 29
    old = client.post(path, json=body).json()
    assert old["total"] == 30 and old["rows"][0] == row
