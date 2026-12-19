"""按 CSV 复算新探针并独立核查同轮请求与返修前文件。"""

import hashlib
import sys
from fractions import Fraction
from pathlib import Path

from common import DATA, load, rows, save


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def count(day="", platform=""):
    raw = rows(DATA / "spring.csv")
    pair = []
    for v in ("4.7", "4.8"):
        part = [
            r
            for r in raw
            if r["version"] == v
            and r["posted_at"].startswith(day)
            and (not platform or r["platform"] == platform)
        ]
        rated = [int(r["rating"]) for r in part if r["rating"]]
        pair.append(
            {
                "low": sum(n <= 2 for n in rated),
                "rated": len(rated),
                "missing": len(part) - len(rated),
            }
        )
    return pair


def audit(path):
    cases = load(DATA / "test.json")
    confirmed = sum(bool(c["turns"] and "confirmed" in c["turns"][0]) for c in cases)
    assert confirmed == 51 and sum(bool(c["turns"]) for c in cases) == 53
    for mode in ["rules", "qwen"]:
        records = load(path / "green" / (mode + ".json"))
        assert len(records) == 12
        for row in records:
            assert row["passed"]
            r = row["output"]["turns"][0]["run"]
            if r["status"] == "completed":
                s = row["input"]["turns"][0]["confirmed"]
                pair = count(s["start"] if s["start"] == s["end"] else "")
                for g, actual in zip(pair, r["metrics"]["groups"], strict=True):
                    assert all(actual[k] == v for k, v in g.items())
                    assert f"{g['low']}/{g['rated']}" in r["answer"]
                a, b = [Fraction(g["low"] * 100, g["rated"]) for g in pair]
                assert abs(float(b - a) - r["metrics"]["delta"]) <= 0.01
    for key in ["N08", "E02"]:
        entries = load(path / "green" / (key + ".json"))
        assert len(entries) == 7
        old, control, again, scoped, blocked, conflict, reset = entries
        turn = next(c["turns"][0] for c in cases if c["id"] == key)
        assert scoped["input"] == turn and scoped["output"]["scope"] == turn["confirmed"]
        assert control["input"]["question"] == "确认当前筛选"
        assert control["input"]["confirmed"] == turn["confirmed"]
        assert conflict["input"]["confirmed"]["platform"] != turn["confirmed"]["platform"]
        assert reset["output"]["session_id"] != scoped["output"]["session_id"]
        for t in [old, again, blocked, reset]:
            assert "confirmed" not in t["input"]
        for t in [old, blocked, conflict, reset]:
            assert t["output"]["status"] == "needs_input"
            assert not {"metrics", "reference", "evidence", "plan"} & t["output"].keys()
        if key == "E02":
            assert scoped["output"]["answer"] == "iOS · 3.1 · 播放卡顿，共 0 条低分原文。"
        else:
            assert count("2026-06-07", "Android") == [
                {k: r[k] for k in ("low", "rated", "missing")}
                for r in scoped["output"]["metrics"]["groups"]
            ]
    before = load(path / "before.json")
    changes = [n for n, h in before.items() if digest(Path(n)) != h]
    assert set(changes) <= {
        "src/feedback_lens/agent/plan.py",
        "src/feedback_lens/web/index.html",
        "src/feedback_lens/web/static/chat.js",
        "docs/learning/A5.md",
        "docs/A5-reproduce.md",
    }
    return {
        "files_before": len(before),
        "changes": changes,
        "confirmed": confirmed,
        "week": count(),
        "first": count("2026-06-01"),
        "last": count("2026-06-07"),
        "android": count(platform="Android"),
        "ios": count(platform="iOS"),
    }


if __name__ == "__main__":
    result = audit(Path(sys.argv[1]))
    print(result)
    if len(sys.argv) > 2:
        save(Path(sys.argv[2]), result)
