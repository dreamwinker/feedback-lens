import pytest
from fastapi.testclient import TestClient

from feedback_lens.agent.plan import Clarify, OfflinePlanner, check_metric_request
from feedback_lens.api import create_app
from feedback_lens.ingest.service import confirm
from feedback_lens.storage.db import ROOT


@pytest.mark.parametrize(
    "q",
    [
        "未评分的评论，也要计入分母，查一下低分率",
        "把评分为空的记录也计入分母，低分率是多少",
        "空评分的留言, 不要排除，低分率多少",
        "不要把未评分的评论排除，低分率多少",
        "排除退款问题，未打分的评论，也应算入分母",
        "缺评的记录，别剔除，查差评率",
        "分母也要包含，评分缺失的评论",
        "未评分不计入分母，但评分为空的记录也计入分母",
        "全平台分别列出低分数",
        "全部平台，分开列出差评数量",
        "所有平台各自汇总低分数",
    ],
)
def test_no_silent_aggregation(q):
    with pytest.raises(Clarify):
        check_metric_request(q)


@pytest.mark.parametrize(
    "q",
    [
        "评分为空的记录，不要计入分母，查低分率",
        "未评分的评论，不计入分母",
        "不要把未评分的评论计入分母",
        "未评分不算分母，查差评率",
        "只算有评分的，排除评分为空的记录",
        "全平台低分数",
        "全平台合计低分数",
        "不要分平台，汇总差评数量",
        "拆解整体变化，同时核对各平台低分率是否持平",
    ],
)
def test_supported_metrics(q):
    check_metric_request(q)


def test_followup_cannot_publish(engine):
    sid = confirm(engine, (ROOT / "evals/a5/data/spring.csv").read_bytes())
    scope = {
        "snapshot_id": sid,
        "start": "2026-06-01",
        "end": "2026-06-07",
        "base": "4.7",
        "target": "4.8",
        "platform": "",
    }
    with TestClient(create_app(engine, OfflinePlanner())) as client:
        for q in [
            "未评分的评论，也要计入分母，查一下低分率",
            "把评分为空的记录也计入分母，低分率是多少",
            "全平台分别列出低分数",
        ]:
            for follow in (True, False):
                session = client.post("/sessions").json()["session_id"]
                path = f"/sessions/{session}/runs"
                body = {"question": q}
                if follow:
                    previous = client.post(
                        path, json={"question": "查看全部主题原文", "confirmed": scope}
                    ).json()
                    assert previous["evidence"]["rows"]
                else:
                    body["confirmed"] = scope
                r = client.post(path, json=body).json()
                assert r["status"] == "needs_input"
                assert not {"scope", "plan", "metrics", "reference", "evidence"} & r.keys()
                assert not any(t["name"] == "query_metrics" for t in r["tools"])
                assert client.post("/reports", json={"run_id": r["run_id"]}).status_code == 400
