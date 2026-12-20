"""第 23 号交接，固定业务条件，替换问法。"""

import os

import pytest
from fastapi.testclient import TestClient

from evals.a6.probe import scope
from feedback_lens.agent.model import LocalPlanner, OfflinePlanner
from feedback_lens.agent.plan import Clarify, parse_request
from feedback_lens.api import create_app
from tests.test_a6_r1 import reports, save

OBJECTS = ["差评和热门反馈", "有广告的差评", "差评率和点赞数"]
PREFIXES = [
    "只看",
    "仅看",
    "只查",
    "仅查",
    "只要",
    "只显示",
    "只统计",
    "查看",
    "查一下",
    "统计",
    "看看",
    "请帮我查",
    "",
    "盘点",
    "梳理一下",
    "帮忙汇总",
]
BAD = [
    "只看差评和热门反馈",
    "查看差评和热门反馈",
    "查一下差评和热门反馈",
    "只看有广告的差评",
    "查看有广告的差评",
    "只看差评率和点赞数",
    "查看差评率和点赞数",
]
FULL = ["只看满分评价", "查看满分评价"]
LOW = "低分率是多少"


def test_invariance(engine):
    rows = []
    for prefix in PREFIXES:
        for obj in OBJECTS:
            try:
                route = parse_request(prefix + obj).route
            except Clarify:
                route = "clarify"
            rows.append({"prefix": prefix, "obj": obj, "route": route})
    save(engine, "verbs", rows)
    assert all(r["route"] == "clarify" for r in rows)


@pytest.mark.parametrize("local", [False, True])
def test_coverage(engine, demo, local):
    if local and not os.getenv("A6_LOCAL"):
        pytest.skip("需要本地 Qwen")
    c = TestClient(create_app(engine, LocalPlanner() if local else OfflinePlanner()))
    rows = []
    for mode in ["confirmed", "follow", "analysis"]:
        for q in (
            BAD
            + FULL
            + [LOW]
            + OBJECTS
            + ["盘点有广告的差评", "梳理一下差评和热门反馈", "帮忙汇总差评率和点赞数"]
        ):
            url = "/sessions/" + c.post("/sessions").json()["session_id"] + "/runs"
            body = {"confirmed": dict(scope, snapshot_id=demo)}
            prior = None
            if mode == "follow":
                prior = c.post(url, json=dict(body, question="查看登录原文")).json()
                assert prior["evidence"]["total"] == 13
                body = {}
            elif mode == "analysis":
                body = {"analysis": {"snapshot_id": demo}}
            r = c.post(url, json=dict(body, question=q)).json()
            codes, a, b = reports(c, engine, r)
            hits = [x["hit"] for x in r.get("ratings", {}).get("groups", [])]
            denied = codes == [400, 400] and a == b
            if q in FULL:
                ok = (
                    denied
                    and hits == ([149] if mode == "analysis" else [64, 85])
                    and r["ratings"]["scope"]["stars"] == [5]
                )
            elif q == LOW:
                ok = (
                    denied and hits == [74]
                    if mode == "analysis"
                    else codes == [200, 202] and r["metrics"]["delta"] == 8
                )
            else:
                ok = (
                    denied
                    and r["status"] == "needs_input"
                    and not r.get("metrics")
                    and not r.get("ratings")
                    and not r.get("plan")
                    and not {"query_metrics", "rating_summary"}
                    & {step["name"] for step in r["tools"]}
                )
            rows.append(
                {
                    "mode": mode,
                    "q": q,
                    "answer": r["answer"],
                    "status": r["status"],
                    "calls": r["model_requests"],
                    "prior_calls": prior and prior["model_requests"],
                    "hits": hits,
                    "codes": codes,
                    "before": a,
                    "after": b,
                    "ok": ok,
                }
            )
    save(engine, "tail-" + ("qwen" if local else "rules"), rows)
    assert all(r["ok"] for r in rows), [r["q"] for r in rows if not r["ok"]]


def test_controls_and_residuals():
    for verb in PREFIXES[:13]:
        assert parse_request(verb + "低分率").route == "low"
        assert parse_request(verb + "满分评价").stars == (5,)
    for q in [
        "差评率和转发量",
        "差评和收藏数",
        "首日有广告的低分",
        "主问题贡献和阅读量",
        "有图片的5星原文",
        "低分率和用户数",
    ]:
        with pytest.raises(Clarify):
            parse_request(q)
