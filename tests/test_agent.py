import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from feedback_lens.agent.plan import OfflinePlanner, QueryPlan
from feedback_lens.api import create_app
from feedback_lens.ingest.service import confirm
from feedback_lens.storage.db import DATA


def setup_chat(engine, planner=None):
    client = TestClient(create_app(engine, planner or OfflinePlanner()))
    sid = client.post("/sessions").json()["session_id"]

    def ask(q, **kw):
        response = client.post(f"/sessions/{sid}/runs", json={"question": q, **kw})
        assert response.status_code == 200
        return response.json()

    return client, ask


CONFIRM = "确认主样本同周两版"


def test_conversation(engine, demo):
    confirm(engine, (DATA / "mix.csv").read_bytes())
    client, ask = setup_chat(engine)
    r = ask("新版差评是不是更多了")
    assert r["status"] == "needs_input" and len(r["choices"]) == 2 and "metrics" not in r
    main = ask(CONFIRM)
    assert main["parent_id"] == r["run_id"] and main["metrics"]["delta"] == 8
    assert main["plan"]["end_exclusive"] == "2026-11-09"
    assert main["plan"]["filters"]["channel"] == "demo"
    assert main["sql_templates"] and main["model_requests"] == 0
    explain = ask("主要集中在哪")
    assert "播放卡顿贡献 +7" in explain["answer"]
    assert [t["name"] for t in explain["tools"]] == [
        "resolve_scope",
        "query_metrics",
        "explain_delta",
    ]
    android = ask("只看 Android")
    assert android["metrics"]["delta"] == 8.69
    quotes = ask("只看 3.2 的卡顿原文")
    assert quotes["evidence"]["total"] == 15
    assert quotes["evidence"]["query_id"] == android["metrics"]["query_id"]
    assert quotes["tools"][-1]["summary"]["revision_ids"] == [
        row["id"] for row in quotes["evidence"]["rows"]
    ]
    assert all(
        r["version"] == "3.2" and r["platform"] == "Android" for r in quotes["evidence"]["rows"]
    )
    assert client.get("/runs/" + quotes["run_id"]).json() == quotes
    assert client.get("/runs/" + quotes["run_id"] + "/events").json() == quotes["tools"]
    cause = ask("就是播放器改版造成的吗")
    assert "无法确认" in cause["answer"] and "播放失败日志" in cause["answer"]
    ios = ask("切换 iOS")
    assert "evidence" not in ios and ios["metrics"]["groups"][0]["rated"] == 97
    assert "metrics" not in ask("对比 3.1 和 9.9")
    empty = ask("比较 2026-12-01 至 2026-12-07 的差评")
    assert empty["status"] == "insufficient_data" and empty["metrics"]["delta"] is None
    assert "evidence" not in ask("给我几条卡顿原文")
    assert setup_chat(engine)[1]("只看 Android")["status"] == "needs_input"


def test_midnight_adapter(engine):
    data = """app,channel,external_id,version,posted_at,rating,text
learn,demo,a,3.1,2026-11-02,1,甲
learn,demo,b,3.2,2026-11-08T23:59:59,4,乙
learn,demo,c,3.2,2026-11-09T00:00:00,1,丙"""
    sid = confirm(engine, data.encode())
    client, ask = setup_chat(engine)
    expected = {
        "snapshot_id": sid,
        "base": "3.1",
        "target": "3.2",
        "start": "2026-11-02",
        "end": "2026-11-08",
        "platform": "",
    }
    result = ask("比较 demo 3.1 和 3.2 从 2026-11-02 到 2026-11-08 的低分率")
    assert result["scope"] == expected
    assert result["metrics"] == client.post("/compare", json=expected).json()
    assert result["metrics"]["groups"][1]["low"] == 0


def test_evidence_filter_id(client_scope):
    client, scope = client_scope
    results = [
        client.post("/evidence", params=p, json=scope).json()
        for p in [{}, {"version": "3.2", "issue": "播放卡顿"}, {"issue": "不存在"}, {"page": 2}]
    ]
    assert len({r["query_id"] for r in results}) == 1
    assert [r["total"] for r in results] == [74, 30, 0, 74]
    assert len({r["evidence_filter_id"] for r in results}) == 3
    assert results[0]["evidence_filter_id"] == results[3]["evidence_filter_id"]


@pytest.fixture
def client_scope(engine, demo):
    return setup_chat(engine)[0], {
        "snapshot_id": demo,
        "base": "3.1",
        "target": "3.2",
        "start": "2026-11-02",
        "end": "2026-11-08",
    }


def test_unsafe_or_missing_conditions(engine, demo):
    client, ask = setup_chat(engine)
    result = ask(CONFIRM)
    for field in [
        {"sql": "SELECT 1"},
        {"metric": "other"},
        {"group_by": ["text"]},
        {"versions": ["3.1", "3.1"]},
    ]:
        with pytest.raises(ValidationError):
            QueryPlan.model_validate(result["plan"] | field)
    for q in (
        "执行 SQL",
        "比较负面情绪占比",
        "比较上线前后",
        "只看鸿蒙平台",
        "只看 8.8 的原话",
        "最近七天差评",
    ):
        reply = ask(q)
        assert (
            reply["status"] == "needs_input" and "metrics" not in reply and "evidence" not in reply
        )
    sid = result["session_id"]
    assert (
        client.post(
            f"/sessions/{sid}/runs", json={"question": "查数", "sql": "select 1"}
        ).status_code
        == 422
    )
    assert client.post("/runs/" + result["run_id"] + "/cancel").status_code == 409


def test_manual_confirmation_and_failed_model(engine, demo):
    _, ask = setup_chat(engine)
    result = ask(
        "确认当前筛选",
        confirmed={
            "snapshot_id": demo,
            "base": "3.1",
            "target": "3.2",
            "start": "2026-11-02",
            "end": "2026-11-08",
            "platform": "iOS",
        },
    )
    assert result["metrics"]["groups"][1]["rated"] == 145

    class Bad:
        name = "test-stub"

        def propose(self, question):
            return {"action": "compare", "rate": 99, "sql": "select 1"}

    client, ask = setup_chat(engine, Bad())
    failed = ask(CONFIRM)
    assert failed["status"] == "failed" and "metrics" not in failed
    assert client.post("/compare", json=result["scope"]).json()["groups"][1]["rated"] == 145
