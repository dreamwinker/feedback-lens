import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from evals.a6.probe import scope
from evals.a6.special import SOURCE, seed
from feedback_lens import quality, records, semantics
from feedback_lens.agent.model import LocalPlanner, OfflinePlanner
from feedback_lens.analytics.ratings import AnalysisScope, read
from feedback_lens.api import create_app
from feedback_lens.ingest.service import confirm
from feedback_lens.storage.schema import (
    drafts,
    jobs,
    report_evidence,
    report_tasks,
    reports,
    reviews,
    tickets,
)


def data(text, rating=5, n=1):
    return (
        "app,channel,external_id,version,posted_at,platform,rating,language,text\n"
        + "\n".join(f"a,b,r{i},v,2026-11-05T15:{i:02}:00,iOS,{rating},zh,{text}" for i in range(n))
    ).encode()


def counts(db):
    with db.connect() as c:
        return [
            c.scalar(select(func.count()).select_from(t))
            for t in (report_tasks, jobs, reports, report_evidence, drafts, tickets)
        ]


@pytest.mark.parametrize("local", [False, True])
def test_rating_writes(engine, demo, local):
    if local and not os.getenv("A6_LOCAL"):
        pytest.skip("需设置 A6_LOCAL 并启动本机模型")
    client = TestClient(create_app(engine, LocalPlanner() if local else OfflinePlanner()))
    cases = {
        "只看两星": [11, 21],
        "只看两星差评": [11, 21],
        "只看3分": [60, 89],
        "只看5颗星": [64, 85],
        "只看五星以下": None,
        "只看一星以上的评论": None,
        "只看好评和无评分": None,
        "不要两星": None,
        "找提到两星的评论": None,
        "只看三到四颗星": [116, 161],
        "只看4分": [56, 72],
    }
    rows = []
    for follow in [False, True]:
        for q, goal in cases.items():
            sid = client.post("/sessions").json()["session_id"]
            url = f"/sessions/{sid}/runs"
            body = {"confirmed": dict(scope, snapshot_id=demo)}
            if follow:
                prior = client.post(url, json=dict(body, question="查看登录原文")).json()
                assert prior["evidence"]["total"] == 13
                body = {}
            before = counts(engine)
            r = client.post(url, json=dict(body, question=q)).json()
            codes = [
                client.post("/reports" + suffix, json={"run_id": r["run_id"]}).status_code
                for suffix in ["", "/tasks"]
            ]
            after = counts(engine)
            hits = [g["hit"] for g in r.get("ratings", {}).get("groups", [])]
            ok = (
                (hits == goal and r.get("kind") == "ratings.v1")
                if goal
                else r["status"] == "needs_input"
            )
            rows.append(
                {
                    "q": q,
                    "follow": follow,
                    "status": r["status"],
                    "answer": r["answer"],
                    "hits": hits,
                    "codes": codes,
                    "before": before,
                    "after": after,
                    "model_requests": r.get("model_requests"),
                    "passed": ok and codes == [400, 400] and before == after,
                }
            )
    if os.getenv("A6_EVIDENCE"):
        p = Path(os.environ["A6_EVIDENCE"]) / f"{engine.dialect.name}-{local}.json"
        with p.open("x") as f:
            json.dump(rows, f, ensure_ascii=False, indent=1)
    assert all(r["passed"] for r in rows), [r["q"] for r in rows if not r["passed"]]
    for q in ["一星和二星合计占比", "查看登录原文"]:
        r = client.post(
            url, json={"question": q, "confirmed": dict(scope, snapshot_id=demo)}
        ).json()
        assert [
            client.post("/reports" + suffix, json={"run_id": r["run_id"]}).status_code
            for suffix in ["", "/tasks"]
        ] == [200, 202]


def test_repeat_quote(engine):
    sid = confirm(engine, data("以前播放卡住，但是现在播放卡住"))
    with engine.begin() as c:
        key = semantics.start(c, sid, "rules")
        rid = c.scalar(select(reviews.c.id))
        op = {"topic": "播放", "intent": "投诉", "quote": "播放卡住"}
        with pytest.raises(ValueError):
            records.decide(c, key, sid, 0, "1", [rid], [op], "上下文")
        records.decide(c, key, sid, 0, "2", [rid], [dict(op, quote="现在播放卡住")], "上下文")
        assert records.history(c, key)[0]["body"]["decision"]["opinions"][0]["start"] > 5


@pytest.mark.parametrize(
    "rating,flag,bad,good",
    [
        (5, "高星投诉", "课程", "播放"),
        (1, "低星表扬", "播放", "课程"),
        ("", "无星投诉", "课程", "播放"),
    ],
)
def test_joint(engine, rating, flag, bad, good):
    sid = confirm(engine, data("课程讲得好，但是倍速播放会卡。", rating))
    with engine.begin() as c:
        key = semantics.start(c, sid, "rules")
    semantics.step(engine)
    with engine.begin() as c:
        rid = c.scalar(select(reviews.c.id))
        records.decide(
            c,
            key,
            sid,
            0,
            "first",
            [rid],
            [
                {"topic": "课程", "intent": "表扬", "quote": "课程讲得好"},
                {"topic": "播放", "intent": "投诉", "quote": "倍速播放会卡"},
            ],
            "复核",
        )
        version = semantics.publish(c, key, False, True)
        group = quality.run(c, sid)
        for view in ["prediction", "human", "merged"]:
            for topic, n in [(bad, 0), (good, 1)]:
                s = AnalysisScope(
                    snapshot_id=sid, view=view, flag=flag, topic=topic, release=version
                )
                d = read(c, s)
                assert d["count"] == d["semantic"]["C"] == n
                frozen = records.load(c, quality.freeze(c, s, group)).body
                assert all(col["count"] == n for col in frozen["columns"].values())


def test_unknown(engine):
    sid = confirm(engine, data("看不懂"))
    with engine.begin() as c:
        key = semantics.start(c, sid, "rules")
    semantics.step(engine)
    with engine.begin() as c:
        s = AnalysisScope(
            snapshot_id=sid,
            view="prediction",
            release=semantics.publish(c, key),
            topic="播放",
            intent="投诉",
        )
        assert read(c, s)["semantic"]["D"] == 0


def test_again(engine):
    sid = confirm(engine, data("课程根本无法正常使用", 1, 5), source=SOURCE)
    with engine.begin() as c:
        key = quality.run(c, sid)
        ids = records.load(c, key).body["groups"][0]["members"]
        records.decide(c, key, sid, 0, "first", ids, "排除", "检查")
        assert quality.run(c, sid) == key
        assert (
            quality.compare(c, AnalysisScope(snapshot_id=sid), key)["columns"]["human"]["removed"]
            == 5
        )


def test_manifest(engine):
    f = data("课程根本无法正常使用", 1, 5)
    confirm(engine, f, source=SOURCE)
    with pytest.raises(ValueError):
        confirm(engine, f, source=dict(SOURCE, complete=False, sampled=True))


def test_time(engine):
    with pytest.raises(ValueError):
        confirm(engine, data("课程"), source=dict(SOURCE, zone="UTC"))


def test_zero(engine, demo):
    with engine.begin() as c:
        k = quality.freeze(c, AnalysisScope(snapshot_id=demo), quality.run(c, demo))
    client = TestClient(create_app(engine))
    for api in ["record", "export"]:
        for sid in [0, -1, demo + 1]:
            assert client.get(f"/analysis/{api}/{k}?sid={sid}").status_code in [400, 422]


def test_old(engine):
    sid = confirm(engine, data("以前"))
    with engine.connect() as c:
        rid = c.scalar(select(reviews.c.id))
    confirm(engine, data("后来"))
    rows = TestClient(create_app(engine)).get(f"/analysis/revision/{sid}/{rid}").json()
    assert [r["text"] for r in rows] == ["以前"]


def test_projection(engine):
    sid = seed(engine)
    with engine.begin() as c:
        key = quality.run(c, sid)
    client = TestClient(create_app(engine))
    for params, base, hit in [
        ({"platform": "Android"}, 0, 0),
        ({"mode": "single", "versions": ["3.1"]}, 0, 0),
        ({"stars": [5]}, 10, 0),
        ({"stars": [1]}, 10, 10),
    ]:
        d = client.post("/analysis/compare/" + key, json=dict(snapshot_id=sid, **params)).json()
        col = d["columns"]["scenario"]
        assert (
            len(col["excluded"]) == hit and col["removed"] == base and col["matched_removed"] == hit
        )
        assert len(d["sets"]["scenario"]) == hit


def test_conflict(engine, demo):
    r = TestClient(create_app(engine)).post(
        "/ratings", json={"snapshot_id": demo, "intent": "表扬", "flag": "高星投诉"}
    )
    assert r.status_code == 422 and "冲突" in r.text


def test_explicit_utc(engine):
    confirm(
        engine, data("课程").replace(b"15:00:00", b"15:00:00Z"), source=dict(SOURCE, zone="UTC")
    )
    with engine.connect() as c:
        assert c.scalar(select(reviews.c.posted_at)).hour == 23


def test_prefix(engine):
    f = data("课程根本无法正常使用", 1, 7)
    for i in (5, 6):
        f = f.replace(f"15:0{i}:00,iOS,1".encode(), f"15:0{i}:00,iOS,3".encode())
    sid = confirm(engine, f, source=SOURCE)
    with engine.begin() as c:
        (g,) = records.load(c, quality.run(c, sid)).body["groups"]
        assert (g["extreme"], g["rated"], g["suspect"]) == (5, 7, False)
        assert [(w["rated"], w["suspect"]) for w in g["earlier_windows"]] == [(5, True), (6, True)]


def test_freeze_projection(engine):
    sid = seed(engine)
    s = AnalysisScope(snapshot_id=sid, stars=[5])
    with engine.begin() as c:
        key = quality.run(c, sid)
        legacy = quality.raw_compare(c, s, key)
        old = records.store(c, sid, "comparison", dict(legacy, scope=s.model_dump(mode="json")))
        frozen = quality.freeze(c, s, key)
        records.decide(c, key, sid, 0, "change", legacy["sets"]["scenario"], "排除", "改判")
    client = TestClient(create_app(engine))
    for owner in (old, frozen):
        r = client.get(f"/analysis/record/{owner}?sid={sid}").json()
        assert r["verified"] and r["body"]["sets"]["scenario"] == []
        assert r["body"]["columns"]["human"]["removed"] == 0
        assert client.get(f"/analysis/export/{owner}?sid={sid}").is_success


def test_filter_boundaries():
    from feedback_lens.agent.plan import Clarify, score_filter

    assert score_filter("剔除未评分的记录后，低分率多少") is None
    assert score_filter("只看低星") is None  # 低星沿用既有低分合计
    assert score_filter("评分为２") == [2]
    assert score_filter("无星级") == [0]
    for q in [
        "只看低分或无评分",
        "不要低分",
        "非五星",
        "一、三、五星",
        "两星或低分",
        "只看两星及以上",
        "只看两星和6分",
        "只看一星半",
        "不含低星",
        "只看评分小于4",
        "只看3分到5分以外",
    ]:
        with pytest.raises(Clarify):
            score_filter(q)


def test_previous_misroute(engine, demo):
    from sqlalchemy import update

    from feedback_lens.storage.schema import runs

    client = TestClient(create_app(engine, OfflinePlanner()))
    sid = client.post("/sessions").json()["session_id"]
    rid = client.post(
        f"/sessions/{sid}/runs",
        json={"question": "低分率", "confirmed": dict(scope, snapshot_id=demo)},
    ).json()["run_id"]
    with engine.begin() as c:
        c.execute(update(runs).where(runs.c.id == rid).values(question="只看两星"))
    before = counts(engine)
    for suffix in ["", "/tasks"]:
        assert client.post("/reports" + suffix, json={"run_id": rid}).status_code == 400
    assert counts(engine) == before


def test_joint_history(engine):
    text = "以前课程打不开，朋友说课程打不开，竞品课程打不开，课程讲得好，播放会卡"
    sid = confirm(engine, data(text))
    with engine.begin() as c:
        job = semantics.start(c, sid, "rules")
        rid = c.scalar(select(reviews.c.id))
        ops = [
            {
                "topic": "课程" if "课程" in q else "播放",
                "intent": "表扬" if "讲得好" in q else "投诉",
                "quote": q,
            }
            for q in text.split("，")
        ]
        records.decide(c, job, sid, 0, "op", [rid], ops, "核对主语与时态")
        release = semantics.publish(c, job, True, True)
        s = AnalysisScope(snapshot_id=sid, release=release, flag="高星投诉", topic="课程")
        assert read(c, s)["count"] == 0
        assert read(c, s.model_copy(update={"topic": "播放"}))["count"] == 1
        key = quality.run(c, sid)
        legacy = quality.calculate(
            c, s, key, 1, 0, {"original": [], "scenario": [], "human": []}, legacy=True
        )
        assert legacy["columns"]["original"]["count"] == 1
        old = records.store(c, sid, "comparison", dict(legacy, scope=s.model_dump(mode="json")))
        new = quality.freeze(c, s, key)
    client = TestClient(create_app(engine))
    for owner, n in [(old, 1), (new, 0)]:
        record = client.get(f"/analysis/record/{owner}?sid={sid}").json()
        assert record["verified"] and record["body"]["columns"]["original"]["count"] == n
        assert ("warning" in record) == (owner == old)


def test_concurrent_detection_and_semantic_impact(engine):
    from concurrent.futures import ThreadPoolExecutor

    sid = confirm(engine, data("课程讲得好，但是倍速播放会卡。", 1, 5), source=SOURCE)
    client = TestClient(create_app(engine))

    def detect(_):
        response = client.post(
            "/analysis/command/detect",
            headers={"X-Lens-Confirm": "1"},
            json={"scope": {"snapshot_id": sid}},
        )
        assert response.status_code == 200
        return response.json()

    with ThreadPoolExecutor(4) as pool:
        keys = list(pool.map(detect, range(4)))
    assert len(set(keys)) == 1
    key = keys[0]
    with engine.begin() as c:
        job = semantics.start(c, sid, "rules")
    for _ in range(5):
        semantics.step(engine)
    with engine.begin() as c:
        release = semantics.publish(c, job, False, True)
        ids = records.load(c, key).body["groups"][0]["members"]
        records.decide(c, key, sid, 0, "review", ids, "排除", "模拟复核")
    for topic, n in [("课程", 5), ("播放", 0)]:
        scope = AnalysisScope(
            snapshot_id=sid, stars=[1], release=release, topic=topic, flag="低星表扬"
        )
        result = client.post("/analysis/compare/" + key, json=scope.model_dump(mode="json")).json()
        assert result["columns"]["original"]["count"] == n
        for name in ("human", "scenario"):
            col = result["columns"][name]
            assert col["removed"] == 5 and col["matched_removed"] == len(col["excluded"]) == n
            assert col["count"] == 0
        assert bool(result["history"]) == bool(result["groups"]) == bool(n)
        print(
            engine.dialect.name,
            "concurrent detection",
            keys,
            "topic",
            topic,
            "base",
            5,
            "matched",
            n,
        )


@pytest.mark.parametrize("local", [False, True])
def test_unbound_score_expressions(engine, demo, local):
    if local and not os.getenv("A6_LOCAL"):
        pytest.skip("需设置 A6_LOCAL 并启动本机模型")
    client = TestClient(create_app(engine, LocalPlanner() if local else OfflinePlanner()))
    rows = []
    for q in [
        "只看评分为0",
        "只看评分是6",
        "只看评级为2",
        "只看打了2的评价",
        "只看5颗",
        "只看评分在2到4之间",
        "只看差评以外",
        "只看包含五星的评论",
        "只看好评但去除五星",
        "只看2星到4",
        "只看有评分的评论",
    ]:
        sid = client.post("/sessions").json()["session_id"]
        before = counts(engine)
        r = client.post(
            f"/sessions/{sid}/runs",
            json={"question": q, "confirmed": dict(scope, snapshot_id=demo)},
        ).json()
        codes = [
            client.post("/reports" + suffix, json={"run_id": r["run_id"]}).status_code
            for suffix in ["", "/tasks"]
        ]
        after = counts(engine)
        rows.append(
            {
                "question": q,
                "status": r["status"],
                "answer": r["answer"],
                "codes": codes,
                "before": before,
                "after": after,
                "passed": r["status"] == "needs_input" and codes == [400, 400] and before == after,
            }
        )
    if os.getenv("A6_EVIDENCE"):
        p = Path(os.environ["A6_EVIDENCE"]) / f"boundary-{engine.dialect.name}-{local}.json"
        with p.open("x") as f:
            json.dump(rows, f, ensure_ascii=False, indent=1)
    assert all(x["passed"] for x in rows), [x["question"] for x in rows if not x["passed"]]
