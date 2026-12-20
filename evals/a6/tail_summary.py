"""只读校验第 23 号矩阵与真实历史错轮。输出写到新文件。"""

import json
import sys
from collections import Counter
from pathlib import Path

from r1_history import TAIL


def verify(folder):
    def read(name):
        return json.loads((folder / name).read_text(encoding="utf-8-sig"))

    probe = read("probe.json")
    assert len(probe["rows"]) == 20
    counts = Counter()
    previous = Counter()
    result = {}
    for db in ("sqlite", "postgresql"):
        log = (folder / f"{db}.txt").read_text(encoding="utf-8-sig")
        assert "255 passed" in log and "84/84 ranges matched" in log
        if db == "postgresql":
            assert "(PostgreSQL) 16.4" in log and "No new upgrade operations detected" in log
        verbs = read(f"{db}-verbs.json")
        assert len(verbs) == len({(x["prefix"], x["obj"]) for x in verbs}) == 48
        assert all(x["route"] == "clarify" for x in verbs)
        for suite, n in [("chrome", 12), ("tail-chrome", 6)]:
            ui = read(f"{suite}-{db}/browser.json")
            assert len(ui) == n and all(x["ok"] for x in ui)
            if suite == "tail-chrome":
                assert [x["button"] for x in ui[:4]] == [False, False, True, True]
                assert [x["calls"] for x in ui[:4]] == [0, 0, 1, 1]
        partial = read(f"{db}-partial.json")
        assert len(partial) == 20 and all(x["ok"] for x in partial)
        previous["partial"] += len(partial)
        for mode in ("rules", "qwen"):
            local = mode == "qwen"
            older = read(f"{db}-{local}.json") + read(f"boundary-{db}-{local}.json")
            assert len(older) == 33 and all(x["passed"] for x in older)
            previous["earlier"] += len(older)
            controls = read(f"{db}-{mode}.json")
            assert len(controls) == 64 and all(x["ok"] for x in controls)
            for x in controls:
                if x["codes"] == [200, 202]:
                    previous["allowed"] += 1
                else:
                    assert x["codes"] == [400, 400] and x["before"] == x["after"]
                    previous["blocked"] += 1
            rows = read(f"{db}-tail-{mode}.json")
            assert len(rows) == len({(x["mode"], x["q"]) for x in rows}) == 48
            for row in rows:
                assert row["ok"]
                if row["codes"] == [400, 400]:
                    assert row["before"] == row["after"]
                    counts["blocked"] += 1
                else:
                    assert (
                        row["codes"] == [200, 202]
                        and row["q"] == "低分率是多少"
                        and row["mode"] != "analysis"
                    )
                    counts["allowed"] += 1
                if row["status"] == "needs_input":
                    assert not row["hits"] and not row["calls"]
                    counts["clarified"] += 1
                elif row["hits"]:
                    counts["ratings"] += 1
                counts["calls"] += row["calls"]
                counts["prior_calls"] += row["prior_calls"] or 0
    assert counts == {
        "blocked": 184,
        "allowed": 8,
        "clarified": 156,
        "ratings": 28,
        "calls": 4,
        "prior_calls": 32,
    }
    assert previous == {"partial": 40, "earlier": 132, "allowed": 16, "blocked": 240}
    result["previous"] = dict(previous)
    result["matrix"] = dict(counts)
    old = read("old.json")
    assert old["sha256"] == TAIL and len(old["before"]) == 3
    for a, b in zip(old["before"], old["after"][:3], strict=True):
        assert a["id"] == b["id"] and a["codes"] == [200, 202] and b["codes"] == [400, 400]
        assert b["before"] == b["after"]
    assert old["after"][-1]["report"] == 200
    for mode, n in [("rules", 16), ("qwen", 16), ("chrome", 14)]:
        extra = read(f"business/extra/{mode}.json")
        assert len(extra) == n and all(x["passed"] for x in extra)
        result[f"extra-{mode}"] = n
        if mode != "chrome":
            score = read(f"business/{mode}/score.json")["summary"]
            result[mode] = {k: score[k] for k in ("passed", "failed", "raw_action")}
    return result


if __name__ == "__main__":
    root = Path(sys.argv[1])
    data = verify(root)
    with (root / "summary.json").open("x", encoding="utf8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(data)
