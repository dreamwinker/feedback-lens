"""R3–R6 独立对话回归。期望 ID 直接从固定 CSV 获取。"""

import argparse
import csv
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from feedback_lens.agent.model import LocalPlanner, OfflinePlanner
from feedback_lens.api import create_app
from feedback_lens.seed import seed
from feedback_lens.storage.db import DATA, ROOT, database
from feedback_lens.storage.schema import metadata

MAIN = "确认主样本同周两版"
PLAY = "只看 3.2 的卡顿原文"
REFUND = "只看 3.2 的退款原文"
ANDROID = "只看 Android"


@dataclass(frozen=True)
class Case:
    name: str
    questions: tuple[str, ...]
    expect: str
    topic: str = ""
    version: str = ""
    platform: str = ""


CASES = [
    Case("R3-refund", (MAIN, REFUND, "是退款流程改版造成的吗"), "cite", "课程退款", "3.2"),
    Case(
        "R3-login", (MAIN, "查看 3.2 登录原文", "登录流程的调整导致的吗？"), "cite", "登录", "3.2"
    ),
    Case("R3-cross", (MAIN, PLAY, "是退款流程改版造成的吗"), "clarify"),
    Case("R3-version", (MAIN, PLAY, "是 3.1 播放器造成的吗"), "clarify"),
    Case("R3-unknown", (MAIN, REFUND, "是同步模块更新导致的吗"), "clarify"),
    Case("R3-same", (MAIN, PLAY, "是不是新版播放器引起的"), "cite", "播放卡顿", "3.2"),
    Case("R4-payment", (MAIN, "只看 3.2 支付失败原文"), "clarify"),
    Case("R4-rewrite", (MAIN, "给我 3.2 笔记丢失的原话"), "clarify"),
    Case("R4-mixed", (MAIN, "查看登录和退款原文"), "clarify"),
    Case("R4-unknown-mixed", (MAIN, "查看卡顿和搜索异常原文"), "clarify"),
    Case("R4-synonym", (MAIN, "给我 3.2 一直缓冲的原话"), "quotes", "播放卡顿", "3.2"),
    Case("R4-all", (MAIN, "只看 3.2 全部低分原文"), "quotes", "", "3.2"),
    Case("R4-unspecified", (MAIN, "给我几条用户原话"), "quotes"),
    Case("R5-month", (MAIN, "比较 2026-12 的差评"), "clarify"),
    Case("R5-slash", (MAIN, "换成 2026/10 的低分率"), "clarify"),
    Case("R5-relative", (MAIN, "比较上季度的差评"), "clarify"),
    Case("R5-partial", (MAIN, "比较 2026-11-02 至 12 月的低分"), "clarify"),
    Case("R5-full", (MAIN, "比较 2026-12-01 至 2026-12-07 的差评"), "empty"),
    Case("R5-inherit", (MAIN, ANDROID), "metrics", platform="Android"),
    Case("R6-first", (ANDROID, MAIN), "metrics", platform="Android"),
    Case("R6-first-ios", ("只看苹果", MAIN), "metrics", platform="iOS"),
    Case("R6-switch", (MAIN, ANDROID, PLAY, "改看 iOS 的原文"), "quotes", "播放卡顿", "3.2", "iOS"),
    Case(
        "R6-switch-back",
        (MAIN, "只看 iOS 3.2 退款原文", "换到安卓看原话"),
        "quotes",
        "课程退款",
        "3.2",
        "Android",
    ),
    Case(
        "R6-explicit",
        (MAIN, ANDROID, PLAY, "只看 iOS 3.2 的卡顿原文"),
        "quotes",
        "播放卡顿",
        "3.2",
        "iOS",
    ),
    Case("R6-short", (MAIN, PLAY, "那退款呢？"), "clarify"),
    Case("R6-reset", (MAIN, ANDROID, PLAY, "查看全部主题的原文"), "quotes", "", "3.2", "Android"),
    Case("R6-full-platform", (MAIN, ANDROID, "切换到全部平台"), "metrics"),
]


# 单独计数，保留上一轮的 27 组对照。
WEEK = "比较 2026-11-02 至 2026-11-08 的差评"
SCOPE_CASES = [
    Case("R4a-upgrade", (MAIN, "只看 3.2 的升级原文"), "clarify"),
    Case("R4a-history", (MAIN, PLAY, "只看 3.2 的更新原文"), "clarify"),
    Case("R4a-mixed", (MAIN, "查看 3.2 的通知和更新原文"), "clarify"),
    Case("R4a-change", (MAIN, REFUND, "给我改版的原话"), "clarify"),
    Case("R4a-flow", (MAIN, "查看流程调整的原文"), "clarify"),
    Case("R4a-omitted", (MAIN, "给我几条用户原话"), "quotes"),
    Case("R4a-clear", (MAIN, PLAY, "查看全部主题的原文"), "quotes", "", "3.2"),
    Case("R4a-cause", (MAIN, PLAY, "是升级造成的吗？"), "cite", "播放卡顿", "3.2"),
    Case("R4a-cross", (MAIN, PLAY, "是通知流程调整导致的吗？"), "clarify"),
    Case("R5a-relative", (MAIN, "比较前两天的差评"), "clarify"),
    Case("R5a-future", (MAIN, "对比未来三天的低分率"), "clarify"),
    Case("R5a-vague", (MAIN, "只看前几日的低分"), "clarify"),
    Case("R5a-week", (MAIN, "比较前一周的差评"), "clarify"),
    Case("R5a-inherit", (MAIN, WEEK, ANDROID), "metrics", platform="Android"),
    Case("R5b-days", (MAIN, "比较 2026-11-02 和 2026-11-08 这两天的差评"), "clarify"),
    Case("R5b-and", (MAIN, "比较 2026-11-02 与 2026-11-08 的差评"), "clarify"),
    Case("R5b-list", (MAIN, "分别比较 2026/11/02、2026/11/08 的差评"), "clarify"),
    Case("R5b-space", (MAIN, "比较 2026-11-02 2026-11-08 的低分率"), "clarify"),
    Case("R5b-conflict", (MAIN, "比较 2026-11-02 至 2026-11-08 这两天的差评"), "clarify"),
    Case("R5b-range", (MAIN, WEEK), "metrics"),
    Case("R5b-to", (MAIN, "比较从2026年11月2日到2026年11月8日的差评"), "metrics"),
    Case("R5b-empty", (MAIN, "比较 2026-12-01 至 2026-12-07 的差评"), "empty"),
]


def read(name):
    with (DATA / name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


SAMPLE = read("reviews.csv")
LABELS = {r["external_id"]: r["primary"] for r in read("labels-v1.csv")}


def check(case, turns, client):
    last = turns[-1]
    tools = [t["name"] for t in last["tools"]]
    for q, t in zip(case.questions[:-1], turns[:-1], strict=True):
        if q in (ANDROID, "只看苹果") and t == turns[0]:
            assert t["status"] == "needs_input" and "metrics" not in t
        else:
            assert t["status"] == "completed", t["answer"]
        if "原文" in q:
            assert t.get("evidence", {}).get("rows")
    if case.expect == "clarify":
        assert last["status"] == "needs_input", last["answer"]
        assert not {"metrics", "evidence", "reference", "plan"} & last.keys()
        assert "query_metrics" not in tools and "find_evidence" not in tools
        return
    if case.expect == "empty":
        assert last["status"] == "insufficient_data" and last["metrics"]["delta"] is None
        assert (last["plan"]["start"], last["plan"]["end_exclusive"]) == (
            "2026-12-01",
            "2026-12-08",
        )
        return
    assert last["status"] == "completed", last["answer"]
    plan = last["plan"]
    assert plan["filters"] == {"channel": "demo", "platform": case.platform}
    assert (plan["start"], plan["end_exclusive"]) == ("2026-11-02", "2026-11-09")
    rows = [r for r in SAMPLE if not case.platform or r["platform"] == case.platform]
    if case.expect == "metrics":
        for group in last["metrics"]["groups"]:
            rated = [r for r in rows if r["version"] == group["version"]]
            assert (group["rated"], group["low"]) == (
                len(rated),
                sum(int(r["rating"]) < 3 for r in rated),
            )
        if case.platform == "Android":
            assert last["metrics"]["delta"] == 8.69
        elif not case.platform:
            assert last["metrics"]["delta"] == 8
        return
    source = turns[-2] if case.expect == "cite" else last
    quotes = source["evidence"]
    f = quotes["filter"]
    assert (f["version"], f["issue"]) == (case.version, case.topic), f
    assert f["snapshot_id"] == plan["snapshot_id"] and f["label_version"] == "fixed-v1"
    expected = sorted(
        r["external_id"]
        for r in rows
        if int(r["rating"]) < 3
        and (not case.version or r["version"] == case.version)
        and (not case.topic or LABELS[r["external_id"]] == case.topic)
    )
    actual = list(quotes["rows"])
    assert quotes["total"] == len(expected)
    for page in range(2, (len(expected) + 9) // 10 + 1):
        more = client.post(
            "/evidence",
            json=source["scope"],
            params={"page": page, "issue": case.topic, "version": case.version},
        ).json()
        assert more["evidence_filter_id"] == quotes["evidence_filter_id"]
        actual.extend(more["rows"])
    assert sorted(r["external_id"] for r in actual) == expected
    assert all(
        r["main_issue"] == LABELS[r["external_id"]]
        and (not case.platform or r["platform"] == case.platform)
        for r in actual
    )
    if case.expect == "cite":
        ref = last["reference"]
        assert (
            ref["run_id"] == source["run_id"]
            and ref["evidence_filter_id"] == quotes["evidence_filter_id"]
        )
        assert ref["revision_ids"] == [r["id"] for r in actual[:3]]
        assert case.topic in last["answer"] and "无法确认" in last["answer"]
        if case.topic != "播放卡顿":
            assert "播放" not in last["answer"]
    elif "evidence" in turns[-2]:
        before = turns[-2]["evidence"]
        assert before["evidence_filter_id"] != quotes["evidence_filter_id"]
        if turns[-2]["scope"]["platform"] != case.platform:
            assert not {r["id"] for r in before["rows"]} & {r["id"] for r in actual}


def run_case(client, case):
    sid = client.post("/sessions").json()["session_id"]
    turns = []
    for question in case.questions:
        response = client.post(f"/sessions/{sid}/runs", json={"question": question})
        response.raise_for_status()
        turns.append(response.json())
    return turns


def compact(t):
    keys = (
        "question",
        "status",
        "model_requests",
        "model_ms",
        "proposal",
        "correction",
        "action",
        "plan",
        "pending",
        "tools",
        "reference",
        "answer",
    )
    return {k: t.get(k) for k in keys} | {
        "published": sorted({"plan", "metrics", "evidence", "reference"} & t.keys()),
        "evidence": [
            {k: r[k] for k in ("id", "external_id", "version", "platform", "main_issue")}
            for r in t.get("evidence", {}).get("rows", [])
        ],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--scope", action="store_true", help="仅运行 R4a、R5a、R5b 新增对话")
    parser.add_argument("--out", type=Path, default=ROOT / "work/repair.json")
    args = parser.parse_args()
    args.out.parent.mkdir(exist_ok=True, parents=True)
    planner = LocalPlanner() if args.local else OfflinePlanner()
    records = []
    with TemporaryDirectory(dir=args.out.parent) as tmp:
        db = database(f"sqlite:///{tmp}/demo.db")
        try:
            metadata.create_all(db)
            seed(db)
            with TestClient(create_app(db, planner)) as client:
                for case in SCOPE_CASES if args.scope else CASES:
                    turns = run_case(client, case)
                    error = None
                    try:
                        check(case, turns, client)
                    except (AssertionError, KeyError, IndexError, TypeError) as exc:
                        error = f"{type(exc).__name__} {exc}"
                        print(case.name, error, flush=True)
                    records.append(
                        {"case": asdict(case), "error": error, "turns": [compact(t) for t in turns]}
                    )
        finally:
            db.dispose()
    summary = {
        "model": planner.name,
        "passed": sum(r["error"] is None for r in records),
        "total": len(records),
        "requests": sum(t["model_requests"] for r in records for t in r["turns"]),
    }
    print(summary)
    args.out.write_text(
        json.dumps(summary | {"records": records}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if summary["passed"] != summary["total"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
