import pytest
from fastapi.testclient import TestClient

from feedback_lens.api import create_app

OK = {"X-Lens-Confirm": "1"}


@pytest.fixture
def lab(engine):
    with TestClient(create_app(engine)) as c:
        sid = c.post("/topics/demo", headers=OK).json()["snapshot_id"]
        scope = {
            "snapshot_id": sid,
            "base": "3.1",
            "target": "3.2",
            "start": "2026-11-02",
            "end": "2026-11-08",
            "platform": "",
        }
        yield c, scope


def review(c, run, edits):
    return c.post(
        f"/topics/analysis/{run}/review",
        headers=OK,
        json={"decision": "published" if edits else "rejected", "edits": edits, "confirmed": True},
    )


def test_review_snapshots_and_split_merge(lab, demo):
    c, s = lab
    old = c.post("/compare", json=s).json()
    evidence = c.post("/evidence", json=s).json()
    run = c.post("/topics/discover", json=s).json()
    rid = run["id"]
    post = s | {"label_version": rid}
    assert c.post("/compare", json=post).status_code == 400
    assert c.post("/compare", json=s).json() == old
    group = run["proposal"]["clusters"]["groups"][0]
    edits = [
        {"revision": rev, "issue": "拆分" if i == 0 else "合并"}
        for i, rev in enumerate(group["members"])
    ]
    edits.append({"revision": run["proposal"]["clusters"]["noise"][0], "issue": "合并"})
    assert review(c, rid, edits + edits).status_code == 400
    assert review(c, rid, [{"revision": 999999, "issue": "错误"}]).status_code == 400
    reply = review(c, rid, edits)
    assert reply.status_code == 200, reply.text
    new = c.post("/compare", json=post).json()
    assert new == reply.json()["after"]
    assert new["groups"] == old["groups"] and new["delta"] == old["delta"] and new["checked"]
    assert old["query_id"] != new["query_id"]
    assert {r["issue"] for r in new["issues"]} == {"合并", "拆分", "未分类"}
    assert c.post("/compare", json=s).json() == old
    assert c.post("/evidence", json=s).json() == evidence
    ev = c.post("/evidence", json=post, params={"issue": "合并"}).json()
    assert {r["id"] for r in ev["rows"]} == {r["revision"] for r in edits if r["issue"] == "合并"}
    assert ev["evidence_filter_id"] != evidence["evidence_filter_id"]
    assert review(c, rid, edits).status_code == 400
    assert c.post("/compare", json=post | {"snapshot_id": demo}).status_code == 400
    assert c.get("/topics/analysis/" + rid).json()["status"] == "published"
    assert c.post("/topics/discover", json=post).json()["source_label"] == rid


def test_rejection_is_final(lab):
    c, s = lab
    before = c.post("/compare", json=s).json()
    rid = c.post("/topics/discover", json=s).json()["id"]
    assert (
        c.post(
            f"/topics/analysis/{rid}/review",
            json={"decision": "rejected", "confirmed": True, "edits": []},
        ).status_code
        == 422
    )
    assert review(c, rid, []).json() == {"status": "rejected"}
    assert review(c, rid, []).status_code == 400
    assert c.post("/compare", json=s).json() == before
    assert c.post("/compare", json=s | {"label_version": rid}).status_code == 400


def test_search_scoped_then_ranked(lab):
    c, s = lab
    android = s | {"platform": "Android"}
    params = {"q": "学习进度", "version": "3.2", "issue": "未分类"}
    hits = c.post("/topics/search", json=android, params=params).json()
    assert hits["rows"]
    for row in hits["rows"]:
        assert row["platform"] == "Android" and row["version"] == "3.2"
        url = f"/topics/revision/{row['id']}"
        assert c.get(url, params=android).json() == row_without_score(row)
        assert c.get(url, params=s | {"platform": "iOS"}).status_code == 400
        assert (
            c.get(url, params=s | {"start": "2026-12-01", "end": "2026-12-02"}).status_code == 400
        )
    assert not c.post("/topics/search", json=s, params={"q": "火星保险理赔"}).json()["rows"]
    assert not c.post("/topics/search", json=s, params=params | {"issue": "不存在"}).json()["rows"]
    assert c.post("/topics/search", json=s, params=params | {"version": "9.9"}).status_code == 400


def row_without_score(row):
    return {k: v for k, v in row.items() if k != "score"}


def test_partial_publish_copies_other_platform(lab):
    c, s = lab
    android = s | {"platform": "Android"}
    ios = s | {"platform": "iOS"}
    analysis = c.post("/topics/discover", json=android).json()
    rid = analysis["id"]
    old = c.post("/compare", json=ios).json()
    outside = c.post("/evidence", json=ios).json()["rows"][0]["id"]
    assert review(c, rid, [{"revision": outside, "issue": "越界"}]).status_code == 400
    assert (
        review(c, rid, [{"revision": analysis["rows"][0]["id"], "issue": "新主题"}]).status_code
        == 200
    )
    new = c.post("/compare", json=ios | {"label_version": rid}).json()
    assert old["issues"] == new["issues"] and old["groups"] == new["groups"]


def test_a2_never_silently_drops_requested_label(lab):
    c, s = lab
    run = c.post("/topics/discover", json=s).json()
    rid = run["id"]
    assert (
        review(c, rid, [{"revision": run["rows"][0]["id"], "issue": "新主题"}]).status_code == 200
    )
    sid = c.post("/sessions").json()["session_id"]
    reply = c.post(
        f"/sessions/{sid}/runs",
        json={"question": "确认当前筛选", "confirmed": s | {"label_version": rid}},
    ).json()
    assert reply["status"] == "needs_input"
    assert not {"metrics", "reference", "plan"} & reply.keys()
