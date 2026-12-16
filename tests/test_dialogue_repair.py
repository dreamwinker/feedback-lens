import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from feedback_lens.agent.plan import OfflinePlanner
from feedback_lens.api import create_app
from feedback_lens.seed import seed
from feedback_lens.storage.schema import runs
from scripts.repair_checks import CASES, MAIN, PLAY, check, run_case


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_dialogue_scope(engine, case):
    seed(engine)
    with TestClient(create_app(engine, OfflinePlanner())) as client:
        check(case, run_case(client, case), client)


@pytest.mark.parametrize("damage", ["label", "filter", "row", "revision", "query"])
def test_cause_revalidates_parent(engine, demo, damage):
    with TestClient(create_app(engine, OfflinePlanner())) as client:
        sid = client.post("/sessions").json()["session_id"]
        url = f"/sessions/{sid}/runs"
        client.post(url, json={"question": MAIN})
        rid = client.post(url, json={"question": PLAY}).json()["run_id"]
        with engine.begin() as c:
            parent = c.scalar(select(runs.c.result).where(runs.c.id == rid))
            quotes = parent["evidence"]
            if damage == "label":
                quotes["filter"]["label_version"] = "old"
            elif damage == "filter":
                quotes["evidence_filter_id"] = "stale"
            elif damage == "row":
                quotes["rows"][0]["main_issue"] = "登录"
            elif damage == "revision":
                quotes["rows"][0]["id"] += 10000
            else:
                quotes["query_id"] = "other"
            c.execute(update(runs).where(runs.c.id == rid).values(result=parent))
        reply = client.post(url, json={"question": "是播放器引起的吗"}).json()
        assert reply["status"] == "needs_input" and "reference" not in reply


def test_snapshot_change_recomputes_evidence(engine):
    seed(engine)
    with TestClient(create_app(engine, OfflinePlanner())) as client:
        sid = client.post("/sessions").json()["session_id"]
        url = f"/sessions/{sid}/runs"
        client.post(url, json={"question": MAIN})
        old = client.post(url, json={"question": PLAY}).json()["evidence"]
        other = client.post(url, json={"question": "确认 volume 两版 2026-11-05"}).json()
        assert other["status"] == "completed" and "reference" not in other
        new = client.post(url, json={"question": "给我几条用户原话"}).json()["evidence"]
        assert new["filter"]["snapshot_id"] == other["plan"]["snapshot_id"]
        assert new["filter"]["issue"] == new["filter"]["version"] == ""
        assert new["evidence_filter_id"] != old["evidence_filter_id"]
        assert new["rows"] and not {r["id"] for r in old["rows"]} & {r["id"] for r in new["rows"]}


@pytest.mark.parametrize("expr", ["2026年12月", "2026-12-01 至 12/07", "下周", "近7天", "2026年"])
def test_other_time_hints(engine, demo, expr):
    with TestClient(create_app(engine, OfflinePlanner())) as client:
        sid = client.post("/sessions").json()["session_id"]
        url = f"/sessions/{sid}/runs"
        client.post(url, json={"question": MAIN})
        reply = client.post(url, json={"question": f"比较{expr}的差评"}).json()
        assert reply["status"] == "needs_input" and "plan" not in reply
        assert not any(t["name"] == "query_metrics" for t in reply["tools"])


def test_pending_survives_invalid_turn(engine, demo):
    with TestClient(create_app(engine, OfflinePlanner())) as client:
        sid = client.post("/sessions").json()["session_id"]
        url = f"/sessions/{sid}/runs"
        for question in ["只看 Android", "比较 2026-12 的差评"]:
            assert client.post(url, json={"question": question}).json()["status"] == "needs_input"
        reply = client.post(url, json={"question": MAIN}).json()
        assert reply["plan"]["filters"]["platform"] == "Android"


def test_explicit_week_replaces_empty_window(engine, demo):
    with TestClient(create_app(engine, OfflinePlanner())) as client:
        sid = client.post("/sessions").json()["session_id"]
        url = f"/sessions/{sid}/runs"
        client.post(url, json={"question": MAIN})
        client.post(url, json={"question": "比较 2026-12-01 至 2026-12-07 的差评"})
        reply = client.post(url, json={"question": MAIN}).json()
        assert reply["plan"]["start"] == "2026-11-02"


def test_clearing_version_keeps_topic_and_platform(engine, demo):
    with TestClient(create_app(engine, OfflinePlanner())) as client:
        sid = client.post("/sessions").json()["session_id"]
        url = f"/sessions/{sid}/runs"
        for question in [MAIN, "只看 Android", PLAY, "给我两版的原文"]:
            reply = client.post(url, json={"question": question}).json()
        assert reply["scope"]["platform"] == "Android"
        assert reply["evidence"]["filter"]["version"] == ""
        assert reply["evidence"]["filter"]["issue"] == "播放卡顿"
        assert reply["evidence"]["total"] == 18
