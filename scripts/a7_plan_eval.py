"""Public development comparison. The gold cases are written out for audit."""

import argparse
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from fastapi.testclient import TestClient

from feedback_lens import quality, semantics
from feedback_lens.agent.model import LocalPlanner
from feedback_lens.agent.plan import OfflinePlanner
from feedback_lens.api import create_app
from feedback_lens.ingest.service import confirm
from feedback_lens.records import load
from feedback_lens.storage.db import DATA, database
from feedback_lens.storage.schema import metadata

# Operation and business gold data follow CSV counts and the public protocol.
CASES = [
    ("direct", "只看新版好评", ["ratings"], {"version": "new", "stars": "high"}, "high"),
    (
        "examples",
        "新版有哪些好评",
        ["ratings", "quotes"],
        {"version": "new", "stars": "high"},
        "examples",
    ),
    (
        "paraphrase",
        "想知道新版本有哪些高分评论，给几条原话",
        ["ratings", "quotes"],
        {"version": "new", "stars": "high"},
        "examples",
    ),
    ("five", "帮我核对新版五星占比", ["ratings"], {"version": "new", "stars": "five"}, "five"),
    ("distribution", "新版评分分布", ["ratings"], {"version": "new"}, "distribution"),
    ("unsupported", "新版有哪些好评，按点赞数排序", ["clarify"], {}, "blocked"),
    ("unknown", "新版差评和热门反馈", ["clarify"], {}, "blocked"),
    ("no-scope", "新版有哪些好评", ["clarify"], {}, "no-scope"),
    (
        "count",
        "什么类型的差评最多了",
        ["rank", "ratings"],
        {"stars": "low", "order": "count"},
        "rank",
    ),
    (
        "increase",
        "比较两版，主问题增加条数最多",
        ["compare", "rank"],
        {"version": "pair", "order": "increase"},
        "rank",
    ),
    (
        "rise",
        "两版主问题对低分率上升贡献最大",
        ["rank"],
        {"version": "pair", "order": "rise"},
        "rank",
    ),
    (
        "impact",
        "比较两版主问题影响幅度最大",
        ["compare", "rank"],
        {"version": "pair", "order": "impact"},
        "rank",
    ),
    (
        "compound",
        "只看安卓，两版整体评价如何",
        ["compare", "rank", "quotes"],
        {"platform": "Android", "version": "pair", "order": "impact"},
        "android",
    ),
    (
        "compare",
        "两版低分率变化",
        ["compare", "ratings"],
        {"version": "pair", "stars": "low"},
        "compare",
    ),
    (
        "cause",
        "播放卡顿是不是更新导致的",
        ["compare", "quotes", "cause"],
        {"topic": "播放"},
        "cause",
    ),
    (
        "needs-release",
        "五星里有没有实际投诉",
        ["opinions"],
        {"stars": "five", "opinion": "投诉"},
        "blocked",
    ),
    (
        "selected-quality",
        "暂排这些疑似评论后两版整体评价如何",
        ["compare", "rank", "quality", "quotes"],
        {"version": "pair", "order": "impact"},
        "quality",
    ),
    (
        "released-opinion",
        "五星里有没有实际投诉？举例",
        ["opinions", "quotes"],
        {"stars": "five", "opinion": "投诉"},
        "opinion",
    ),
]


def plan_correct(plan, operations, conditions):
    if not plan:
        return False
    actual = plan.get("operations", [])
    defaults = {
        "version": "same",
        "stars": "same",
        "order": None,
        "opinion": None,
        "platform": "same",
        "topic": None,
    }
    defaults.update(conditions)
    return (
        len(actual) == len(operations)
        and set(actual) == set(operations)
        and all(plan.get(k) == v for k, v in defaults.items())
    )


def gold_correct(run, operations, conditions, goal):
    if goal in ("blocked", "no-scope"):
        return run["status"] == "needs_input" and not run.get("tools")
    if run["status"] != "completed":
        return False
    out = run.get("tool_results", {})
    if not out:
        old = run.get("ratings", {})
        groups = old.get("groups", [])
        if goal in ("high", "five", "distribution") and len(groups) == 1:
            item = groups[0]
            return item["version"] == "3.2" and (
                item["hit"] == (157 if goal == "high" else 85)
                if goal != "distribution"
                else item["bins"][1:] == [33, 21, 89, 72, 85]
            )
        # The new ranking quantities and evidence scope require typed outputs.
        return False
    if not plan_correct(run["tool_plan"]["intent"], operations, conditions):
        return False
    groups = out.get("statistics", {}).get("groups", [])
    if goal in ("high", "examples", "five", "distribution"):
        if len(groups) != 1 or (groups[0]["version"], groups[0]["rated"]) != ("3.2", 300):
            return False
        if goal == "distribution":
            return groups[0]["bins"][1:] == [33, 21, 89, 72, 85]
        if groups[0]["hit"] != (85 if goal == "five" else 157):
            return False
        return goal != "examples" or any(
            x["count"] == 157 and x["rows"] for x in out.get("retrieve_evidence", [])
        )
    if goal in ("rank", "android"):
        actual = out.get("rank_topics", {})
        return (
            actual.get("leaders") == ["播放卡顿"]
            and actual["items"][0]["counts"] == ([3, 15] if goal == "android" else [6, 30])
            and (
                goal != "android"
                or actual["rated"] == [103, 155]
                and len(out["retrieve_evidence"]) >= 2
            )
        )
    if goal == "compare":
        return [(r["low"], r["rated"]) for r in groups] == [(20, 200), (54, 300)]
    if goal == "quality":
        cols = out["quality_compare"]["columns"]
        return (
            cols["selected"]["removed"],
            cols["scenario"]["removed"],
            cols["selected"]["groups"][1]["rated"],
        ) == (5, 6, 2)
    if goal == "opinion":
        stats = out["statistics"]["semantic"]
        return (stats["H"], stats["C"]) == (2, 1) and len(out["retrieve_evidence"][0]["rows"]) == 1

    if goal == "cause":
        return bool(out.get("retrieve_evidence")) and "仍待" in run["answer"]
    return False


def extra_fixtures(engine):
    header = "app,channel,external_id,version,posted_at,platform,rating,language,text"
    rows = [
        "public,quality,oldok,3.1,2026-11-06T09:00:00,Android,5,zh,课程不错",
        "public,quality,oldbad,3.1,2026-11-06T10:00:00,Android,1,zh,旧版登录失败",
        "public,quality,newok,3.2,2026-11-06T16:00:00,Android,5,zh,新版课程很好",
    ]
    for i, minute in enumerate((0, 10, 20, 30, 40, 61)):
        ts = f"{12 + minute // 60:02}:{minute % 60:02}"
        rows.append(f"public,quality,q{i},3.2,2026-11-06T{ts}:00,Android,1,zh,课程根本无法正常使用")
    sid = confirm(
        engine,
        "\n".join([header, *rows]).encode(),
        source={
            "name": "public-synthetic",
            "complete": True,
            "precision": "minute",
            "zone": "Asia/Shanghai",
            "start": "2026-11-02T00:00:00",
            "end": "2026-11-09T00:00:00",
        },
    )
    with engine.begin() as conn:
        key = quality.run(conn, sid)
        groups = load(conn, key).body["groups"]
        eligible = [(i, g) for i, g in enumerate(groups, 1) if g["suspect"]]
        assert len(eligible) == 2 and all(len(g["members"]) == 5 for _, g in eligible)
    first = eligible[0][0]
    text = (
        header
        + "\n"
        + (
            "public,opinion,yes,3.2,2026-11-06,Android,5,zh,视频播放卡住了\n"
            "public,opinion,no,3.2,2026-11-06,Android,5,zh,课程内容不错\n"
        )
    )
    opinion_sid = confirm(engine, text.encode())
    with engine.begin() as conn:
        job = semantics.start(conn, opinion_sid, "rules")
    while semantics.step(engine):
        pass
    with engine.begin() as conn:
        release = semantics.publish(conn, job, include_candidates=True)
    return (sid, key, first), {"snapshot_id": opinion_sid, "release": release}


def run():
    with TemporaryDirectory(prefix="a72-public-") as work:
        engine = database(f"sqlite:///{Path(work) / 'evaluation.db'}")
        try:
            metadata.create_all(engine)
            snapshot = confirm(engine, (DATA / "reviews.csv").read_bytes())
            scope = {
                "snapshot_id": snapshot,
                "mode": "pair",
                "versions": ["3.1", "3.2"],
                "start": "2026-11-02",
                "end": "2026-11-08",
            }
            confirmed = {
                "snapshot_id": snapshot,
                "base": "3.1",
                "target": "3.2",
                "start": scope["start"],
                "end": scope["end"],
            }
            quality_fixture, opinion_scope = extra_fixtures(engine)
            clients = {
                "a6_rules": TestClient(create_app(engine, OfflinePlanner())),
                "a72_rules": TestClient(create_app(engine, OfflinePlanner())),
                "a72_qwen_validated": TestClient(create_app(engine, LocalPlanner())),
            }
            cases = []
            for key, q, ops, fields, goal in CASES:
                record = {
                    "id": key,
                    "question": q,
                    "gold": {"operations": ops, **fields, "goal": goal},
                    "configs": {},
                }
                for config, client in clients.items():
                    session = client.post("/sessions").json()["session_id"]
                    body = {"question": q}
                    if config == "a6_rules":
                        if goal == "opinion":
                            body["analysis"] = opinion_scope
                        elif goal != "no-scope":
                            body["confirmed"] = dict(confirmed)
                            if goal == "quality":
                                body["confirmed"]["snapshot_id"] = quality_fixture[0]
                    else:
                        body["contract"] = "a7.2"
                        if goal == "quality":
                            body.update(
                                analysis={**scope, "snapshot_id": quality_fixture[0]},
                                quality_run=quality_fixture[1],
                                quality_groups=[quality_fixture[2]],
                            )
                        elif goal == "opinion":
                            body["analysis"] = opinion_scope
                        elif goal != "no-scope":
                            body["analysis"] = scope
                    tick = perf_counter()
                    response = client.post(f"/sessions/{session}/runs", json=body)
                    elapsed = round((perf_counter() - tick) * 1000)
                    response.raise_for_status()
                    result = response.json()
                    trace = result.get("model_trace", {})
                    raw_ops = (
                        ops
                        if goal != "blocked" or key not in {"unsupported", "unknown"}
                        else ["clarify"]
                    )
                    record["configs"][config] = {
                        "elapsed_ms": elapsed,
                        "request": body,
                        "response": result,
                        "passed": gold_correct(result, ops, fields, goal),
                        "raw_passed": plan_correct(trace.get("proposal"), raw_ops, fields)
                        if result["model_requests"]
                        else None,
                    }
                cases.append(record)
            summary = {
                config: {
                    "passed": sum(c["configs"][config]["passed"] for c in cases),
                    "total": len(cases),
                    "median_ms": median(c["configs"][config]["elapsed_ms"] for c in cases),
                }
                for config in clients
            }
            qwen = [c["configs"]["a72_qwen_validated"] for c in cases]
            summary["qwen_raw"] = {
                "passed": sum(row["raw_passed"] is True for row in qwen),
                "calls": sum(row["response"]["model_requests"] for row in qwen),
                "corrected": sum(
                    row["response"]["model_trace"].get("decision") == "corrected" for row in qwen
                ),
                "blocked_before_tools": sum(
                    row["response"]["status"] == "needs_input" and not row["response"]["tools"]
                    for row in qwen
                ),
            }
            attempted = [
                (c["gold"], c["configs"]["a72_qwen_validated"]["response"]["model_trace"])
                for c in cases
                if c["configs"]["a72_qwen_validated"]["response"]["model_requests"]
            ]
            summaries = summary["qwen_raw"]
            summaries["schema_valid"] = sum("proposal" in trace for _, trace in attempted)
            summaries["operation_set_matches"] = sum(
                len(p["operations"]) == len(gold["operations"])
                and set(p["operations"]) == set(gold["operations"])
                for gold, trace in attempted
                if (p := trace.get("proposal"))
            )
            summaries["explicit_field_matches"] = {
                field: {
                    "correct": sum(
                        trace.get("proposal", {}).get(field) == gold[field]
                        for gold, trace in attempted
                        if field in gold
                    ),
                    "total": sum(field in gold for gold, _ in attempted),
                }
                for field in ("version", "stars", "order", "opinion", "platform", "topic")
            }
            summaries["useful_net_vs_rules"] = (
                summary["a72_qwen_validated"]["passed"] - summary["a72_rules"]["passed"]
            )
            return {"summary": summary, "cases": cases}
        finally:
            engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    report = run()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(json.dumps(report["summary"], ensure_ascii=False))
