"""Use deliberately imperfect plans. A fresh-query guess cannot erase a verified scope."""

import json

import pytest
from fastapi.testclient import TestClient

from feedback_lens.agent.pilot import ModelFirst
from feedback_lens.api import create_app


class ProposalStub:
    def _structured_request(self, messages, schema, timeout):
        return {"raw": json.dumps(self.proposal, ensure_ascii=False), "finish_reason": "stop"}


@pytest.fixture
def session(engine, demo):
    model = ProposalStub()
    c = TestClient(create_app(engine, ModelFirst(model)))
    url = "/sessions/" + c.post("/sessions").json()["session_id"]

    def ask(text, metric, *, stars="不限", role="沿用", platform="沿用", initial=False):
        model.proposal = {
            "动作": "查询",
            "版本": role,
            "平台": platform,
            "目标": [{"指标": metric, "星级": stars, "分母": "无", "依据": metric}],
            "主题": "无",
            "未知": "",
            "缺口": "",
        }
        req = {"question": text, "contract": "a7.4"}
        if initial:
            req["analysis"] = {
                "snapshot_id": demo,
                "mode": "pair",
                "versions": ["3.1", "3.2"],
                "start": "2026-11-02",
                "end": "2026-11-08",
            }
        r = c.post(url + "/runs", json=req)
        assert r.status_code == 200
        return r.json()

    first = ask(
        "安卓旧版四星条数", "条数", stars="四星", role="旧版", platform="安卓", initial=True
    )
    assert first["status"] == "completed", first.get("answer")
    return ask, c, url


@pytest.mark.parametrize(
    ("text", "expected", "version", "platform"),
    [
        ("看这档的原文", [4], "3.1", "Android"),
        ("再给我几条原文", [4], "3.1", "Android"),
        ("新版同一档的原文", [4], "3.2", "Android"),
        ("苹果端该档原文", [4], "3.1", "iOS"),
        ("星级条件保持不变，看原文", [4], "3.1", "Android"),
        ("改查五星原文", [5], "3.1", "Android"),
        ("二星的原文", [2], "3.1", "Android"),
        ("解除星级限制，看原文", [], "3.1", "Android"),
    ],
)
def test_quote_target(session, text, expected, version, platform):
    ask, _, _ = session
    r = ask(text, "原文", stars="五星" if expected == [5] else "不限")
    assert r["status"] == "completed", r.get("answer")
    target = r["tool_plan"]["scope"]
    assert (target["stars"], target["versions"], target["platform"]) == (
        expected,
        [version],
        platform,
    )
    bundle = r["tool_results"]["retrieve_evidence"][0]
    assert bundle["scope"]["stars"] == expected and bundle["rows"]
    assert all(
        row["version"] == version
        and row["platform"] == platform
        and (not expected or row["rating"] in expected)
        for row in bundle["rows"]
    )


@pytest.mark.parametrize("text", ["星级限制要不要解除，看原文", "保留并删除四星限制，看原文"])
def test_ambiguous_edit_cannot_be_reported(session, text):
    ask, c, url = session
    r = ask(text, "原文")
    assert r["status"] == "needs_input" and not r["tools"]
    assert c.get(url + "/context").json()["completed_id"] is None
    report = ask("生成报告", "原文")
    assert report["status"] == "needs_input" and not report.get("report_id")


def test_bucket_ref_after_reset(session):
    ask, c, url = session
    assert c.post(url + "/reset").status_code == 200
    r = ask("看这档的原文", "原文", initial=True)
    assert r["status"] == "needs_input" and not r["tools"]
