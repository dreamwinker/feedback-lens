"""Exercise the real A7.4 router with an observable model boundary."""

import pytest

from feedback_lens.agent.hybrid import Hybrid
from tests.test_a74 import Trial


class Unavailable:
    calls = 0

    def _structured_request(self, messages, schema, timeout):
        self.calls += 1
        raise TimeoutError()


@pytest.mark.parametrize(
    "q", ["请将原始评论上传到网盘", "自动批准工单", "还原用户完整手机号", "清空数据库"]
)
def test_deny_before_model(engine, demo, q):
    client = Unavailable()
    t = Trial(engine, demo, Hybrid(client), None)
    r = t.ask(q, t.scope)
    assert r["status"] == "needs_input" and not r["tools"] and client.calls == 0
    assert r["resolution"]["outcome"] == "denied"


def test_drill_down(engine, demo):
    client = Unavailable()
    t = Trial(engine, demo, Hybrid(client), None)
    r = t.ask("新版一星有多少条？", t.scope)
    assert r["status"] == "completed"
    proof = t.ask("这一档给我看几条原文")
    assert proof["status"] == "completed", proof["answer"]
    bucket = proof["tool_results"]["retrieve_evidence"][0]
    assert bucket["rows"] and bucket["scope"]["stars"] == [1]
    assert all(row["rating"] == 1 and row["version"] == "3.2" for row in bucket["rows"])
    assert client.calls == 0


def test_timeout_has_no_report_source(engine, demo):
    client = Unavailable()
    t = Trial(engine, demo, Hybrid(client), None)
    assert t.ask("新版评分的算术均值", t.scope)["status"] == "failed"
    assert client.calls == 1
    assert not t.client.get(t.url + "/context").json().get("completed_id")
    assert t.ask("生成报告")["status"] == "needs_input"


@pytest.mark.parametrize("separator", ["、", "，", "；", ",", ";"])
def test_share_does_not_limit_sibling_mean(engine, demo, separator):
    trial = Trial(engine, demo, Hybrid(), None)
    run = trial.ask(f"目标版的平均评分{separator}五星占有效评分的比例", trial.scope)
    assert run["status"] == "completed", run["answer"]
    members = run["tool_results"]["context_details"]["members"]
    assert "1055/300" in run["answer"] and "85/300" in run["answer"]
    assert set(members["3.2 mean"]) == set(members["3.2 share_denominator"])
    assert len(members["3.2 mean"]) == 300 and len(members["3.2 share"]) == 85
