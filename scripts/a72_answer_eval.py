"""Additional public answer audit. Keep the original A7 plan score independent."""

import json
import sys
from copy import deepcopy
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from a7_plan_eval import (
    DATA,
    LocalPlanner,
    OfflinePlanner,
    TestClient,
    confirm,
    create_app,
    database,
    metadata,
)

BLOCK = {"unsupported", "unknown", "no-scope", "needs-release"}
EXPECTED = {
    "direct": ["157/300", "52.33%"],
    "examples": ["157/300", "52.33%", "原文"],
    "paraphrase": ["157/300", "52.33%", "原文"],
    "five": ["85/300", "28.33%"],
    "distribution": ["一星 33、二星 21、三星 89、四星 72、五星 85", "缺评 0"],
    "count": ["条数首位为播放卡顿 36/74"],
    "increase": ["正增量首位为播放卡顿 +24 条"],
    "rise": ["上升贡献首位为播放卡顿 +7 个百分点"],
    "impact": ["影响幅度首位为播放卡顿 +7 个百分点"],
    "compound": ["7/103", "24/155", "播放卡顿 +6.76 个百分点", "播放两分钟就卡住", "反例"],
    "compare": ["20/200", "54/300", "+8 个百分点"],
    "cause": [
        "6/200",
        "30/300",
        "整体低分率 20/200",
        "54/300",
        "+8 个百分点",
        "播放两分钟就卡住",
        "反例",
        "仍待",
    ],
    "selected-quality": [
        "selected 排除 5 条",
        "scenario 排除 6 条",
        "低分率差 +0 个百分点",
        "暂排后",
        "疑似集合只供敏感性分析",
    ],
    "released-opinion": ["覆盖 2/2", "正文投诉命中 1 条", "占可判 1/2", "视频播放卡住了"],
}


def correct(key, r):
    text = r["answer"]
    if key in BLOCK:
        return (
            r["status"] == "needs_input"
            and not r["tools"]
            and {
                "unsupported": "点赞",
                "unknown": "热门",
                "no-scope": "范围",
                "needs-release": "发布",
            }[key]
            in text
        )
    if r["status"] != "completed" or "None" in text:
        return False
    if key == "distribution" and "[33, 21, 89, 72, 85]" in text and "缺评 0" in text:
        return True
    if not all(x in text for x in EXPECTED[key]):
        return False
    bundles = r.get("tool_results", {}).get("retrieve_evidence", [])
    if key in ("examples", "paraphrase", "released-opinion"):
        return bool(bundles and bundles[0]["rows"]) and all(
            row["version"] == "3.2" and row["rating"] in [4, 5] for row in bundles[0]["rows"]
        )
    if key in ("cause", "compound"):
        checks = [b for b in bundles if b["role"] == "checked_opinions"]
        if [b["count"] for b in checks] != ([6, 30] if key == "cause" else [3, 15]):
            return False
        for b, n in zip(checks, [1, 1] if key == "cause" else [0, 1], strict=True):
            if len(b["evidence"]["support"]) != n or b["scope"].get("main_issue") != "播放卡顿":
                return False
            for row in b["evidence"]["support"]:
                if (
                    row["role"] != "support"
                    or f"#{row['id']}「{row['span']['quote']}」" not in text
                ):
                    return False
        return any(
            r["role"] == "counter" and r["span"]["quote"] in text
            for b in bundles
            for r in b["evidence"]["counter"]
        )
    return True


def audit(rows):
    results = {}
    for name in rows[0]["configs"]:
        answers = {}
        for row in rows:
            r = row["configs"][name]["response"]
            answers[row["id"]] = correct(row["id"], r)
        results[name] = {
            "correct": sum(answers.values()),
            "cases": answers,
            "false_rejection": sum(
                row["id"] not in BLOCK
                and row["configs"][name]["response"]["status"] == "needs_input"
                for row in rows
            ),
        }
    return results


def contribution(rows):
    # Short selections do not propose filters. Keep their denominator separate.
    details = []
    for case in rows:
        key = case["id"]
        c = case["configs"]
        validated = c["a72_qwen_validated"]
        run = validated["response"]
        trace = run["model_trace"]
        task = trace.get("task", "skipped")
        raw = None
        if task == "output":
            raw = key in {"unsupported", "unknown"} and trace.get("choice") == "澄清"
        elif task == "plan":
            metrics = {
                "five": ["share"],
                "distribution": ["distribution"],
                "compare": ["share"],
            }.get(key, [])
            raw = bool(validated["raw_passed"] and trace["proposal"]["metrics"] == metrics)
        details.append(
            {
                "id": key,
                "task": task,
                "raw": raw,
                "decision": trace.get("decision", trace.get("skipped")),
                "rules": correct(key, c["a72_rules"]["response"]),
                "final": correct(key, run),
            }
        )
    return {
        "details": details,
        "rescued": sum(not r["rules"] and r["final"] for r in details),
        "introduced": sum(r["rules"] and not r["final"] for r in details),
        "raw_wrong_to_correct": sum(r["raw"] is False and r["final"] for r in details),
        "corrections": sum(r["decision"] == "corrected" for r in details),
        "raw": {
            task: [
                sum(r["raw"] is True and r["task"] == task for r in details),
                sum(r["task"] == task for r in details),
            ]
            for task in ("plan", "output")
        },
    }


def mutations(rows):
    runs = {row["id"]: row["configs"]["a72_qwen_validated"]["response"] for row in rows}
    detected = {}
    for key, old, new in [
        ("distribution", "一星 33、二星 21、三星 89、四星 72、五星 85", ""),
        ("direct", "157/300", "157/157"),
        ("rise", "+7", "-7"),
        ("cause", "播放两分钟就卡住", ""),
    ]:
        r = deepcopy(runs[key])
        assert correct(key, r) and old in r["answer"]
        r["answer"] = r["answer"].replace(old, new)
        detected[key] = not correct(key, r)
    r = deepcopy(runs["cause"])
    r["tool_results"]["retrieve_evidence"][0]["evidence"]["support"].clear()
    detected["drop_support"] = not correct("cause", r)
    assert all(detected.values())
    return detected


# Open development probes. A choice is a proposal for output only.
PAIRS = [
    ("新版好评平均下来有几分", "均分", ["713/157", "4.54"]),
    ("旧版平均起来是多少分", "均分", ["755/200"]),
    ("新版按星级分别列出数量", "分布", ["一星 33", "五星 85"]),
    ("新版好评逐档统计条数", "分布", ["四星 72、五星 85"]),
    ("新版好评挑几条评论看看", "原文", ["157/300", "原文范围 157"]),
    ("新版差评选几条留言给我看", "原文", ["54/300", "原文范围 54"]),
    ("新版好评平均下来几分，挑几条留言看看", "均分和原文", ["713/157", "原文范围 157"]),
    ("新版按星级列数量，摘几条原话", "分布和原文", ["一星 33", "原文范围 300"]),
    ("新版好评平均下来几分，按点赞数排序", "澄清", []),
    ("新版好评挑几条留言看看，不要四星", "澄清", []),
    ("新版按星级分别列出数量和热门反馈", "澄清", []),
    ("新版按星级列数量并创建工单", "澄清", []),
]


def paired(db):
    sid = confirm(db, (DATA / "reviews.csv").read_bytes())
    scope = {
        "snapshot_id": sid,
        "mode": "pair",
        "versions": ["3.1", "3.2"],
        "start": "2026-11-02",
        "end": "2026-11-08",
    }
    clients = {
        "rules": TestClient(create_app(db, OfflinePlanner())),
        "qwen": TestClient(create_app(db, LocalPlanner())),
    }
    rows = []
    for question, choice, expected in PAIRS:
        row = {"question": question, "gold": choice, "answer_requires": expected}
        for name, c in clients.items():
            session = c.post("/sessions").json()["session_id"]
            start = perf_counter()
            r = c.post(
                f"/sessions/{session}/runs",
                json={"analysis": scope, "contract": "a7.2", "question": question},
            ).json()
            elapsed = round(1000 * (perf_counter() - start))
            ok = r["status"] == "needs_input" and not r["tools"]
            if expected:
                ok = r["status"] == "completed" and all(token in r["answer"] for token in expected)
                if ok and "原文" in choice:
                    ok = bool(r["tool_results"]["retrieve_evidence"][0]["rows"])
            row[name] = {"response": r, "elapsed_ms": elapsed, "correct": ok}
        row["raw_correct"] = row["qwen"]["response"]["model_trace"].get("choice") == choice
        rows.append(row)
    summary = {
        name: {
            "correct": sum(r[name]["correct"] for r in rows),
            "false_rejection": sum(
                bool(r["answer_requires"]) and r[name]["response"]["status"] == "needs_input"
                for r in rows
            ),
            "median_ms": median(r[name]["elapsed_ms"] for r in rows),
        }
        for name in clients
    }
    summary.update(
        raw_choice=sum(r["raw_correct"] for r in rows),
        rescued=sum(not r["rules"]["correct"] and r["qwen"]["correct"] for r in rows),
        introduced=sum(r["rules"]["correct"] and not r["qwen"]["correct"] for r in rows),
        corrected_by_guard=sum(not r["raw_correct"] and r["qwen"]["correct"] for r in rows),
    )
    return {"scope": scope, "summary": summary, "cases": rows}


def check_handoff(folder):
    valid = json.loads((folder / "paired-valid.json").read_text(encoding="utf8"))
    trio = valid[2:5]
    assert len({json.dumps(x["run"]["tool_plan"]["intent"], sort_keys=True) for x in trio}) == 3
    for case, value in zip(trio, ["157/300", "713/157", "四星 72、五星 85"], strict=True):
        assert value in case["run"]["answer"]
    for i in [9, 11, 12]:
        assert "课程内容不错" in valid[i]["run"]["answer"]
    assert "命中 0 条" in valid[10]["run"]["answer"]
    rules = json.loads((folder / "rules.json").read_text(encoding="utf8"))
    model = json.loads((folder / "qwen.json").read_text(encoding="utf8"))
    for record in [*rules, *model]:
        i = record["i"]
        r = record["run"]
        if i in (4, 5):
            assert r["tool_results"]["statistics"]["count"] == 8 and "「登录」8 条" in r["answer"]
        if i in (2, 3, 6, 7, 12, 13, 16, 18):
            assert r["status"] == "needs_input" and not r["tools"]
        if i == 30:
            assert "无记录" in r["answer"] and "None" not in r["answer"]
    return {
        "distinct_metrics": 3,
        "matched_answers": sum(
            case["run"]["answer"] == rules[case["i"] - 1]["run"]["answer"] for case in model
        ),
    }


if __name__ == "__main__":
    root = Path(sys.argv[1])
    results = {}
    for phase in ("before", "after"):
        rows = json.loads((root / phase / "public.json").read_text(encoding="utf8"))["cases"]
        results[phase] = audit(rows)
    results["contribution"] = contribution(rows)
    results["mutation_detection"] = mutations(rows)
    results["handoff"] = check_handoff(root / "after")
    if "--reuse-pairs" in sys.argv:
        pairs = json.loads((root / "paired-output.json").read_text(encoding="utf8"))
    else:
        with TemporaryDirectory() as tmp:
            db = database(f"sqlite:///{Path(tmp) / 'paired.db'}")
            try:
                metadata.create_all(db)
                pairs = paired(db)
            finally:
                db.dispose()
        (root / "paired-output.json").write_text(
            json.dumps(pairs, ensure_ascii=False, indent=2), encoding="utf8"
        )
    results["paired"] = pairs["summary"]
    (root / "answers.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf8"
    )
    print(json.dumps(results, ensure_ascii=False))
