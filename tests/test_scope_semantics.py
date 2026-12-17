"""R4a / R5a / R5b。只通过 HTTP 提问，核对是否执行工具及下一轮能否恢复。"""

import pytest
from fastapi.testclient import TestClient

from feedback_lens.agent.plan import Clarify, OfflinePlanner, dates_in
from feedback_lens.api import create_app
from feedback_lens.seed import seed
from scripts.repair_checks import MAIN, PLAY, SCOPE_CASES, WEEK, check, run_case


@pytest.mark.parametrize("case", SCOPE_CASES, ids=lambda c: c.name)
def test_scope_semantics(engine, case):
    seed(engine)
    with TestClient(create_app(engine, OfflinePlanner())) as client:
        turns = run_case(client, case)
        check(case, turns, client)
        if case.expect == "clarify":
            sid = turns[-1]["session_id"]
            followup = PLAY if case.name.startswith("R4a") else WEEK
            response = client.post(f"/sessions/{sid}/runs", json={"question": followup})
            response.raise_for_status()
            reply = response.json()
            assert reply["status"] == "completed" and reply["metrics"]["delta"] == 8
            if followup == PLAY:
                assert reply["evidence"]["filter"]["issue"] == "播放卡顿"
                assert reply["evidence"]["total"] == 30


def test_clarification_keeps_last_valid_filter(engine, demo):
    with TestClient(create_app(engine, OfflinePlanner())) as client:
        sid = client.post("/sessions").json()["session_id"]
        url = f"/sessions/{sid}/runs"
        for question in (MAIN, PLAY):
            source = client.post(url, json={"question": question}).json()
        rejected = client.post(url, json={"question": "给我升级原文"}).json()
        assert rejected["status"] == "needs_input"
        again = client.post(url, json={"question": "给我几条用户原话"}).json()
        assert again["evidence"]["filter"] == source["evidence"]["filter"]
        assert again["tools"][-1]["name"] == "find_evidence"


@pytest.mark.parametrize(
    "text",
    [
        "分别比较 2026-11-02 至 2026-11-08 的差评",
        "比较两天前的差评",
        "比较 2026-11-02 或 2026-11-08 的差评",
    ],
)
def test_ambiguous_window_requires_confirmation(text):
    with pytest.raises(Clarify):
        dates_in(text)
