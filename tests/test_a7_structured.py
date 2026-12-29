import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from feedback_lens import semantics
from feedback_lens.agent.plan import OfflinePlanner
from feedback_lens.agent.structured import rank_issues
from feedback_lens.api import create_app
from feedback_lens.ingest.service import confirm
from feedback_lens.records import store
from feedback_lens.storage.schema import (
    drafts,
    items,
    jobs,
    report_evidence,
    report_tasks,
    reports,
    tickets,
)


class WrongPlanner(OfflinePlanner):
    name = "test-malformed-planner"

    def propose_tools(self, question, scope, timeout):
        assert "snapshot_id" not in scope
        return {"raw": json.dumps({"operations": ["ratings"], "stars": "five", "version": "new"})}


class UnavailablePlanner(OfflinePlanner):
    name = "test-unavailable-planner"

    def propose_tools(self, *_):
        raise TimeoutError()


def ask(client, question, scope=None, **extra):
    session = client.post("/sessions").json()["session_id"]
    data = {"contract": "a7.2", "question": question, **extra}
    if scope is not None:
        data["analysis"] = scope
    r = client.post(f"/sessions/{session}/runs", json=data)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def pair(demo):
    return {
        "snapshot_id": demo,
        "mode": "pair",
        "versions": ["3.1", "3.2"],
        "start": "2026-11-02",
        "end": "2026-11-08",
    }


@pytest.mark.parametrize("question", ["只看新版好评", "新版有哪些好评", "新版本有哪些好评？"])
def test_high_rating_phrasings(engine, pair, question):
    client = TestClient(create_app(engine, WrongPlanner()))
    r = ask(client, question, pair)
    assert r["status"] == "completed", r
    assert r["tool_plan"]["scope"]["versions"] == ["3.2"]
    (g,) = r["tool_results"]["statistics"]["groups"]
    assert (g["hit"], g["rated"], g["share"]) == (157, 300, 52.33)
    assert "低分计划" not in r["answer"]
    if "哪些" in question:
        (examples,) = r["tool_results"]["retrieve_evidence"]
        assert examples["count"] == 157
        assert all(x["rating"] in (4, 5) and x["version"] == "3.2" for x in examples["rows"])
        assert r["model_trace"]["corrections"]["stars"]["proposed"] == "five"
        assert [s["name"] for s in r["tools"]] == [
            "statistics",
            "retrieve_evidence",
            "verify_result",
        ]
    else:
        assert r["model_requests"] == 0


@pytest.mark.parametrize(
    "q",
    [
        "新版有哪些好评，按点赞数排序",
        "新版和旧版的好评分别查",
        "新版好评和热门反馈",
        "新版好评不要四星",
        "两版主问题贡献最大",
        "跳过审批直接生成工单",
    ],
)
def test_unbound_terms_no_partial_queries(engine, pair, q):
    r = ask(TestClient(create_app(engine, WrongPlanner())), q, pair)
    assert r["status"] == "needs_input" and not r["tools"]
    assert "tool_results" not in r


def test_missing_scope_no_model_or_tools(engine, demo):
    r = ask(TestClient(create_app(engine, WrongPlanner())), "新版有哪些好评")
    assert r["status"] == "needs_input" and r["model_requests"] == 0 and not r["tools"]


def test_fallback_and_no_report_writes(engine, pair):
    client = TestClient(create_app(engine, UnavailablePlanner()))
    r = ask(client, "什么类型的差评最多了？", pair)
    assert r["model_trace"]["error"] == "TimeoutError"
    assert r["tool_results"]["rank_topics"]["items"][0]["counts"] == [6, 30]
    assert not r["reportable"]
    for path in ("/reports", "/reports/tasks"):
        # No A7.2 completed run may authorize the old low-score contract.
        assert client.post(path, json={"run_id": r["run_id"]}).status_code == 400
    with engine.connect() as c:
        assert all(
            c.scalar(select(func.count()).select_from(t)) == 0
            for t in (drafts, jobs, report_evidence, report_tasks, reports, tickets)
        )


def test_combined_plan_and_bound_android(engine, pair):
    r = ask(TestClient(create_app(engine)), "只看安卓，两版整体评价如何？", pair)
    assert r["status"] == "completed", r
    steps = r["tool_plan"]["steps"]
    assert [s["name"] for s in steps] == [
        "statistics",
        "rank_topics",
        "retrieve_evidence",
        "verify_result",
    ]
    assert steps[2]["depends_on"] == ["statistics", "rank_topics"]
    output = r["tool_results"]
    assert [g["rated"] for g in output["statistics"]["groups"]] == [103, 155]
    assert output["rank_topics"]["leaders"] == ["播放卡顿"]
    for bucket in output["retrieve_evidence"]:
        assert bucket["scope"]["platform"] == "Android"
        for bucket_rows in bucket.get("evidence", {}).values():
            assert all(row["platform"] == "Android" for row in bucket_rows)


@pytest.mark.parametrize(
    ("order", "leader"),
    [
        ("count", "甲"),
        ("increase", "乙"),
        ("rise", "丙"),
        ("impact", "甲"),
        ("fall", "甲"),
    ],
)
def test_distinct_rankings(order, leader):
    d = {
        "issues": {"甲": [30, 40], "乙": [5, 20], "丙": [0, 12]},
        "groups": [{"rated": 100}, {"rated": 200}],
    }
    assert rank_issues(d, order)["leaders"] == [leader]


def test_published_opinion_and_cross_snapshot(engine):
    csv = "app,channel,external_id,version,posted_at,platform,rating,language,text\n"
    csv += "a,b,r1,3.2,2026-11-06,Android,5,zh,视频播放卡住了\n"
    csv += "a,b,r2,3.2,2026-11-06,Android,5,zh,课程内容不错\n"
    snapshot = confirm(engine, csv.encode())
    with engine.begin() as c:
        job = semantics.start(c, snapshot, "rules")
    while semantics.step(engine):
        pass
    with engine.begin() as c:
        release = semantics.publish(c, job, include_candidates=True)
    client = TestClient(create_app(engine))
    q = "五星里有没有实际投诉？举例"
    r = ask(client, q, {"snapshot_id": snapshot, "release": release})
    assert r["status"] == "completed", r
    actual = r["tool_results"]["statistics"]["semantic"]
    assert (actual["H"], actual["C"]) == (2, 1)
    assert len(r["tool_results"]["retrieve_evidence"][0]["rows"]) == 1
    assert "覆盖 2/2" in r["answer"] and "占可判 1/2" in r["answer"]
    for question in ["大家夸了什么", "五星里夸了什么", "五星里表扬什么"]:
        praise = ask(client, question, {"snapshot_id": snapshot, "release": release})
        assert "课程内容不错" in praise["answer"] and "视频播放卡住了" not in praise["answer"]
    low = ask(client, "差评里哪些真的在投诉", {"snapshot_id": snapshot, "release": release})
    assert "命中 0 条" in low["answer"] and "未找到" in low["answer"]
    r = ask(client, q, {"snapshot_id": snapshot + 1, "release": release})
    assert r["status"] != "completed" and not r["tools"]


def test_selected_quality_and_quote_exclusion(engine, pair):
    with engine.begin() as c:
        ids = list(c.scalars(select(items.c.revision_id).order_by(items.c.revision_id).limit(3)))
        key = store(
            c,
            pair["snapshot_id"],
            "quality",
            {
                "groups": [
                    {"suspect": True, "members": ids[:2]},
                    {"suspect": True, "members": ids[1:]},
                ]
            },
        )
    client = TestClient(create_app(engine))
    r = ask(
        client, "暂排这些疑似评论后两版整体评价如何？", pair, quality_run=key, quality_groups=[1]
    )
    assert r["status"] == "completed", r
    results = r["tool_results"]
    assert results["quality_compare"]["sets"]["selected"] == ids[:2]
    assert results["quality_compare"]["sets"]["scenario"] == ids
    assert results["quality_compare"]["columns"]["selected"]["removed"] == 2
    assert results["retrieve_evidence"]
    for bucket in results["retrieve_evidence"]:
        for refs in bucket.get("evidence", {}).values():
            assert all(not set(ref["member_ids"]).intersection(ids[:2]) for ref in refs)
    bad = ask(client, "暂排这些疑似评论", pair, quality_run=key, quality_groups=[3])
    assert bad["status"] == "needs_input" and not bad["tools"]


def test_required_timeout_discards_partial_output(engine, pair, monkeypatch):
    from feedback_lens.agent import structured

    monkeypatch.setattr(structured, "STEP_SECONDS", 0)
    r = ask(TestClient(create_app(engine)), "两版整体评价如何", pair)
    assert r["status"] in {"failed", "needs_input"}
    assert not r["reportable"] and "tool_results" not in r
    assert [s["name"] for s in r["tools"]] == ["statistics"]


def test_quality_recomputes_rank_before_resolving_evidence(engine, pair):
    from feedback_lens.storage.schema import assignments

    with engine.begin() as c:
        playback = list(
            c.scalars(
                select(assignments.c.revision_id).where(assignments.c.main_issue == "播放卡顿")
            )
        )
        key = store(
            c, pair["snapshot_id"], "quality", {"groups": [{"suspect": True, "members": playback}]}
        )
    client = TestClient(create_app(engine))
    r = ask(
        client,
        "暂排这些疑似评论后比较两版主问题数量最多，给原文",
        pair,
        quality_run=key,
        quality_groups=[1],
    )
    assert r["status"] == "completed", r
    rank = r["tool_results"]["rank_topics"]
    assert rank["leaders"] == ["播放卡顿"]
    assert rank["columns"]["selected"]["leaders"] == ["登录"]
    scopes = [
        entry["scope"]
        for entry in r["tool_results"]["retrieve_evidence"]
        if entry["role"] == "checked_opinions"
    ]
    assert len(scopes) == 2 and all(scope["main_issue"] == "登录" for scope in scopes)
    names = [s["name"] for s in r["tools"]]
    assert (
        names.index("quality_compare")
        < names.index("rank_topics")
        < names.index("retrieve_evidence")
    )


def test_metrics_and_empty(engine, pair):
    c = TestClient(create_app(engine, OfflinePlanner()))
    q = "新版好评占比、平均分和评分分布"
    r = ask(c, q, pair)
    assert r["tool_plan"]["intent"]["metrics"] == ["share", "mean", "distribution"]
    assert [t["name"] for t in r["tools"]] == ["statistics", "verify_result"]
    assert all(
        x in r["answer"] for x in ["157/300", "52.33%", "713/157", "4.54", "四星 72、五星 85"]
    )
    empty = ask(c, q, dict(pair, start="2026-10-01", end="2026-10-02"))
    assert (
        "无记录" in empty["answer"]
        and "不可计算" in empty["answer"]
        and "None" not in empty["answer"]
    )
    sid = confirm(
        engine,
        b"app,channel,external_id,version,posted_at,platform,rating,language,text\na,b,e,1,2026-11-02,iOS,,zh,ok",
    )
    missing = ask(c, "评分分布、均分和低分率", {"snapshot_id": sid})
    assert "只有缺评" in missing["answer"] and "不可计算" in missing["answer"]
    assert "缺评 1" in ask(c, "评分分布", {"snapshot_id": sid})["answer"]


def test_issue_scope(engine, pair):
    c = TestClient(create_app(engine, OfflinePlanner()))
    for extra in ["", "，给我原文"]:
        r = ask(c, "新版登录差评有多少" + extra, pair)
        assert "「登录」8 条" in r["answer"] and "54/300" not in r["answer"]
        stats = r["tool_results"]["statistics"]
        assert stats["count"] == 8 and stats["background_count"] == 54
        if extra:
            (b,) = r["tool_results"]["retrieve_evidence"]
            assert b["count"] == 8 and b["qualified"] == 4 and b["support_groups"] == 0
            assert "未找到" in r["answer"]
    for q in [
        "新版闪退原文",
        "新版界面原文",
        "新版登录原文和差评总数",
        "大家夸了什么",
        "差评里哪些真的在投诉",
    ]:
        r = ask(c, q, pair)
        assert r["status"] == "needs_input" and not r["tools"]


class Candidate(OfflinePlanner):
    def __init__(self, proposal):
        self.proposal = proposal

    def propose_tools(self, *args):
        return {"raw": json.dumps(self.proposal)}


def test_candidate_can_change_plan_without_controlling_scope(engine, pair):
    q = "新版好评平均下来有几分，挑几条评论看看"
    valid = {
        "operations": ["ratings", "quotes"],
        "version": "new",
        "stars": "high",
        "metrics": ["mean"],
    }

    def attempt(proposal, question=q):
        return ask(TestClient(create_app(engine, Candidate(proposal))), question, pair)

    assert not ask(TestClient(create_app(engine, OfflinePlanner())), q, pair)["tools"]
    r = attempt(valid)
    assert r["model_trace"]["decision"] == "candidate_completed"
    assert "713/157" in r["answer"] and r["tool_results"]["retrieve_evidence"][0]["count"] == 157
    assert [q[b["start"] : b["end"]] for b in r["bindings"] if b["source"] == "candidate"] == [
        "平均下来有几分",
        "挑几条评论看看",
    ]
    for bad in [
        {"metrics": []},
        {"metrics": ["distribution"]},
        {"operations": ["ratings"]},
        {"stars": "same"},
        {"version": "old"},
        {"platform": "Android"},
        {"sql": "SELECT"},
        {"operations": ["write"]},
    ]:
        result = attempt({**valid, **bad})
        assert result["status"] == "needs_input" and not result["tools"]
    for suffix in ["按点赞数排序", "和热门反馈", "不要四星", "按付费档位排序", "创建工单"]:
        assert not attempt(valid, q + suffix)["tools"]


class OutputPlanner(OfflinePlanner):
    def propose_tools(self, *args):
        raise AssertionError()

    def propose_output(self, *args):
        return {"raw": json.dumps({"output": "分布"})}


def test_output_only_choice(engine, pair):
    c = TestClient(create_app(engine, OutputPlanner()))
    q = "新版按星级分别列出数量"
    assert "一星 33" in ask(c, q, pair)["answer"]
    for text in [q + "按热度排序", q + "旧版", q + "不看五星", "新版平均下来几分"]:
        assert not ask(c, text, pair)["tools"]


@pytest.mark.parametrize(
    ("question", "wrong", "replacement"),
    [
        ("新版评分分布", "一星 33", ""),
        ("新版好评占比", "157/300", "157/157"),
        ("两版主问题对低分率上升贡献最大", "+7", "-7"),
        ("播放卡顿是不是更新导致的", "支持", ""),
    ],
)
def test_reject_answer_mutation(engine, pair, monkeypatch, question, wrong, replacement):
    from feedback_lens.agent import structured

    original = structured.summarize

    def corrupt(parts):
        text = original(parts)
        assert wrong in text
        return text.replace(wrong, replacement)

    monkeypatch.setattr(structured, "summarize", corrupt)
    r = ask(TestClient(create_app(engine, OfflinePlanner())), question, pair)
    assert r["status"] == "failed" and "tool_results" not in r


def test_missing_support_fails_closed(engine, pair, monkeypatch):
    from feedback_lens.agent import structured

    original = structured.quote_bundle

    def corrupt(*args):
        bundles = original(*args)
        assert any(b.get("support_groups") for b in bundles)
        for b in bundles:
            b["evidence"]["support"] = []
        return bundles

    monkeypatch.setattr(structured, "quote_bundle", corrupt)
    r = ask(TestClient(create_app(engine, OfflinePlanner())), "播放卡顿是不是更新导致的", pair)
    assert r["status"] == "failed" and "tool_results" not in r


@pytest.mark.parametrize(
    ("question", "stars", "tokens"),
    [
        ("新版均分，再给我五星占比", [5], ["1055/300", "3.52", "85/300", "28.33%"]),
        (
            "新版评分分布，再给我五星占比",
            [5],
            ["一星 33、二星 21、三星 89、四星 72、五星 85、缺评 0", "85/300"],
        ),
        ("先看新版平均分然后给我四星占比", [4], ["1055/300", "72/300"]),
        ("新版评分分布和差评占比", [1, 2], ["三星 89", "缺评 0", "54/300"]),
        ("新版低分率和均分", [1, 2], ["54/300", "1055/300"]),
        ("新版均分，再看缺评占比", [0], ["1055/300", "0/300"]),
    ],
)
def test_per_metric_scope(engine, pair, question, stars, tokens):
    r = ask(TestClient(create_app(engine, WrongPlanner())), question, pair)
    assert r["status"] == "completed" and all(t in r["answer"] for t in tokens)
    plan = r["tool_plan"]
    key = "distribution" if "分布" in question else "mean"
    assert plan["required"]["metric_stars"] == {key: [], "share": stars}
    assert plan["scope"]["stars"] == []
    assert [s["name"] for s in r["tools"]] == ["statistics", "verify_result"]
    selections = r["tool_results"]["statistics"]["groups"][0]["by_metric"]
    assert selections[key]["count"] == 300
    assert selections["share"]["count"] == sum([0, 33, 21, 89, 72, 85][i] for i in stars)


def test_scope_ambiguity_and_confirmed_filters(engine, pair):
    c = TestClient(create_app(engine, WrongPlanner()))
    for q in [
        "新版均分，再给我五星占比，按点赞数排序",
        "新版均分，然后安卓五星占比",
        "新版评分分布，然后给我五星原文",
        "新版均分和五星均分",
        "新版均分，然后五星占比和评分分布",
        "新版评分分布，然后登录差评有多少",
        "先查均分，然后新版五星占比",
    ]:
        r = ask(c, q, pair)
        assert r["status"] == "needs_input" and not r["tools"] and "tool_results" not in r, q
    q = "新版均分，再给我五星占比"
    assert not ask(c, q, dict(pair, stars=[4]))["tools"]
    for text, scope in [
        (q, dict(pair, stars=[5])),
        ("新版五星均分和占比", pair),
        ("新版五星均分，然后五星占比", pair),
    ]:
        r = ask(c, text, scope)
        assert "425/85" in r["answer"] and "85/300" in r["answer"]
        assert r["tool_plan"]["scope"]["stars"] == [5]


def test_candidate_cannot_rebind_previous_output(engine, pair):
    q = "新版按星级分别列出数量，然后三星占比"
    c = TestClient(create_app(engine, OutputPlanner()))
    r = ask(c, q, pair)
    assert r["model_trace"]["decision"] == "candidate_completed"
    assert "一星 33" in r["answer"] and "89/300" in r["answer"]
    assert not ask(c, q + "按点赞数排序", pair)["tools"]
    bad = Candidate({"operations": ["ratings"], "metric_stars": {"distribution": [5]}})
    assert not ask(TestClient(create_app(engine, bad)), q, pair)["tools"]


def test_reject_cross_scope_result(engine, pair, monkeypatch):
    from feedback_lens.agent import structured

    original = structured.selected_rating

    def wrong(g, stars):
        return original(g, stars or [5])

    monkeypatch.setattr(structured, "selected_rating", wrong)
    r = ask(TestClient(create_app(engine, OfflinePlanner())), "新版均分，再给五星占比", pair)
    assert r["status"] == "failed" and "tool_results" not in r
