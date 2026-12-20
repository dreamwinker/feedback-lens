"""第 22 号交接。评分从独立 CSV 计数，报告检查逐轮执行。"""

import csv
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from evals.a6.probe import scope
from feedback_lens.agent.model import LocalPlanner, OfflinePlanner
from feedback_lens.api import create_app
from feedback_lens.storage.db import DATA
from feedback_lens.storage.schema import runs
from tests.test_a6_repair import counts

CASES = {
    "只看满分评价": [5],
    "只看未打星的评价": [0],
    "只看去除差评的评价": None,
    "只看正文包含差评的评价": None,
    "只看1星比2星多多少": None,
    "只看评分为 4 或 5 的评论": [4, 5],
    "只看两星": [2],
    "一星和二星合计占比": "low",
    "查看登录原文": "evidence",
}
MORE = {
    "1分到2分": [1, 2],
    "只看评分是五或四": [4, 5],
    "只看五颗星与四星": [4, 5],
    "只看没打星的评论": [0],
    "不算低分的评论": None,
    "只看提及差评的留言": None,
    "两星和一星相差几条": None,
    "只看表扬": None,
    "只看投诉": None,
    "只看刷屏": None,
    "只看热门反馈": None,
    "只看评分为4或6": None,
    "只看安卓的建议": None,
}


def save(engine, name, rows):
    if os.getenv("A6_R1"):
        p = Path(os.environ["A6_R1"]) / f"{engine.dialect.name}-{name}.json"
        with p.open("x", encoding="utf8") as f:
            json.dump(rows, f, ensure_ascii=False, indent=1)


def reports(client, engine, r):
    before = counts(engine)
    codes = [
        client.post("/reports" + suffix, json={"run_id": r["run_id"]}).status_code
        for suffix in ["", "/tasks"]
    ]
    return codes, before, counts(engine)


@pytest.mark.parametrize("local", [False, True])
def test_contract(engine, demo, local):
    if local and not os.getenv("A6_LOCAL"):
        pytest.skip("需要本地 Qwen")
    client = TestClient(create_app(engine, LocalPlanner() if local else OfflinePlanner()))
    pair = dict(scope, snapshot_id=demo)
    with (DATA / "reviews.csv").open(encoding="utf8") as f:
        raw = list(csv.DictReader(f))
    rows = []
    for entry in ["confirmed", "follow", "analysis"]:
        for q, target in (CASES | MORE).items():
            if entry == "analysis" and isinstance(target, str):
                continue
            sid = client.post("/sessions").json()["session_id"]
            url = f"/sessions/{sid}/runs"
            body = {"confirmed": pair}
            prior = None
            if entry == "follow":
                previous = client.post(url, json=dict(body, question="查看登录原文")).json()
                assert previous["evidence"]["total"] == 13
                prior = previous["model_requests"]
                body = {}
            elif entry == "analysis":
                body = {"analysis": {"snapshot_id": demo}}
            r = client.post(url, json=dict(body, question=q)).json()
            codes, before, after = reports(client, engine, r)
            data = r.get("ratings", {})
            hits = [g["hit"] for g in data.get("groups", [])]
            expected = None
            if isinstance(target, str):
                ok = (
                    r["status"] == "completed"
                    and codes == [200, 202]
                    and (
                        r.get("evidence", {}).get("total") == 13
                        if target == "evidence"
                        else r["metrics"]["delta"] == 8
                    )
                )
            else:
                ok = r["status"] == "needs_input" and not r.get("metrics")
                if target:
                    expected = [
                        sum(
                            int(x["rating"] or 0) in target and (not v or x["version"] == v)
                            for x in raw
                        )
                        for v in ([None] if entry == "analysis" else ["3.1", "3.2"])
                    ]
                    ok = (
                        r["status"] == "completed"
                        and hits == expected
                        and data["scope"]["stars"] == target
                        and data["count"] == sum(expected)
                    )
                ok = ok and codes == [400, 400] and before == after
            rows.append(
                {
                    "entry": entry,
                    "core": q in CASES,
                    "q": q,
                    "expected": expected,
                    "hits": hits,
                    "status": r["status"],
                    "answer": r["answer"],
                    "calls": r["model_requests"],
                    "prior_calls": prior,
                    "codes": codes,
                    "before": before,
                    "after": after,
                    "ok": ok,
                }
            )
    save(engine, "qwen" if local else "rules", rows)
    assert all(x["ok"] for x in rows), [x["q"] for x in rows if not x["ok"]]


def test_legacy_chain(engine, demo):
    client = TestClient(create_app(engine, OfflinePlanner()))
    sid = client.post("/sessions").json()["session_id"]
    url = f"/sessions/{sid}/runs"

    def ask(q):
        return client.post(url, json={"question": q}).json()

    first = client.post(
        url, json={"question": "查看登录原文", "confirmed": dict(scope, snapshot_id=demo)}
    ).json()
    cause = ask("为什么")
    switch = ask("切换安卓")
    for item in [first, cause, switch]:
        assert reports(client, engine, item)[0] == [200, 202], item["answer"]
    with engine.begin() as c:
        c.execute(
            update(runs)
            .where(runs.c.id == first["run_id"])
            .values(question="只看正文包含差评的评价")
        )
    checks = [reports(client, engine, item) for item in [first, cause, switch]]
    save(engine, "history", checks)
    assert all(codes == [400, 400] and a == b for codes, a, b in checks)
    assert reports(client, engine, ask("低分率是多少"))[0] == [200, 202]


def test_partial_filters(engine, demo):
    client = TestClient(create_app(engine, OfflinePlanner()))
    examples = [
        "只看1星和2星哪个多",
        "只看两星跟一星谁更多",
        "只看比二星多的一星",
        "只看内容里有差评的评论",
        "只看带有差评两个字的评价",
        "只看写了低分的评价",
        "只看4星加5",
        "只看评分为4，或5",
        "只看差评和热门反馈",
        "仅看含低分一词的评论",
    ]
    results = []
    for q in examples:
        for entry, scope_data in [
            ("confirmed", dict(scope, snapshot_id=demo)),
            ("analysis", {"snapshot_id": demo}),
        ]:
            session = client.post("/sessions").json()["session_id"]
            r = client.post(
                f"/sessions/{session}/runs", json={"question": q, entry: scope_data}
            ).json()
            codes, a, b = reports(client, engine, r)
            results.append(
                {
                    "q": q,
                    "entry": entry,
                    "answer": r["answer"],
                    "status": r["status"],
                    "before": a,
                    "after": b,
                    "codes": codes,
                    "ok": r["status"] == "needs_input" and a == b and codes == [400, 400],
                }
            )
    save(engine, "partial", results)
    assert all(x["ok"] for x in results)
