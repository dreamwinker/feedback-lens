from fastapi.testclient import TestClient

from feedback_lens.agent.plan import OfflinePlanner
from feedback_lens.api import create_app
from feedback_lens.ingest.service import confirm
from feedback_lens.storage.db import ROOT


def test_scope_guards(engine):
    sid = confirm(engine, (ROOT / "evals/a5/data/spring.csv").read_bytes())
    week = {
        "snapshot_id": sid,
        "start": "2026-06-01",
        "end": "2026-06-07",
        "base": "4.7",
        "target": "4.8",
        "platform": "",
    }
    with TestClient(create_app(engine, OfflinePlanner())) as client:
        session = client.post("/sessions").json()["session_id"]

        def ask(q, scope=None):
            return client.post(
                f"/sessions/{session}/runs", json={"question": q, "confirmed": scope}
            ).json()

        assert ask("所选七天的低分率", week)["metrics"]["delta"] == 4.58
        assert ask("查看全部主题原文")["evidence"]["rows"]
        for question, hint in [
            ("所选七天的首日差评率", "单日"),
            ("末日低分率", "单日"),
            ("选中的七天的最后一天低分率", "单日"),
            ("一星和二星合计占比，未评分也计入分母", "1–5"),
            ("分母包括缺评分记录的低分率", "1–5"),
            ("不要排除没打分的差评率", "1–5"),
            ("不要各平台汇总，分别列出低分数", "平台"),
            ("各端差评数量", "平台"),
            ("按平台分别统计低分", "平台"),
        ]:
            for scope in (week, None):
                r = ask(question, scope)
                assert r["status"] == "needs_input" and hint in r["answer"]
                assert not {"plan", "scope", "metrics", "reference", "evidence"} & r.keys()
                assert not any(t["name"] == "query_metrics" for t in r["tools"])
                assert "22/120" not in r["answer"]
                assert client.post("/reports", json={"run_id": r["run_id"]}).status_code == 400
        for q in [
            "一星和二星合计占有效星评的百分之几",
            "未评分不计入分母，查询低分率",
            "排除缺评后比较差评率",
            "各平台合计低分数",
            "拆解整体变化，同时核对各平台低分率是否持平",
        ]:
            assert ask(q, week)["metrics"]["delta"] == 4.58
        for day, q, pairs, delta in [
            ("01", "首日差评率", [(7, 19), (6, 22)], -9.57),
            ("07", "末日差评率", [(3, 15), (6, 21)], 8.57),
        ]:
            date = "2026-06-" + day
            m = ask(q, dict(week, start=date, end=date))["metrics"]
            assert [(g["low"], g["rated"]) for g in m["groups"]] == pairs
            assert m["delta"] == delta
