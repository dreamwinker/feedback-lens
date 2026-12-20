"""只读核对 R1 的原始记录。单独汇总正对照，不能以全部拒绝取得通过。"""

import json
import sys
from collections import Counter
from pathlib import Path


def verify(folder):
    def read(rel):
        return json.loads((folder / rel).read_text(encoding="utf-8-sig"))

    def blocked(row):
        return row["codes"] == [400, 400] and row["before"] == row["after"]

    result = {}
    parts = Counter()
    for db in ("sqlite", "postgresql"):
        log = (folder / f"{db}.txt").read_text(encoding="utf-8-sig")
        assert "250 passed" in log and "84/84 ranges matched" in log
        if db == "postgresql":
            assert "(PostgreSQL) 16.4" in log and "No new upgrade operations detected" in log
        for mode in ("rules", "qwen"):
            rows = read(f"{db}-{mode}.json")
            assert len(rows) == len({(r["entry"], r["q"]) for r in rows}) == 64
            assert all(r["ok"] for r in rows)
            for r in rows:
                legacy = r["codes"] == [200, 202]
                assert legacy or blocked(r)
                if legacy:
                    assert r["core"] and r["entry"] != "analysis"
                category = (
                    "additional"
                    if not r["core"]
                    else "analysis"
                    if r["entry"] == "analysis"
                    else "main"
                )
                parts[category] += 1
                parts["legal"] += int(legacy)
                parts["blocked"] += int(not legacy)
            result[f"{db}-{mode}"] = {
                "cases": len(rows),
                "queries_with_model": sum(r["calls"] for r in rows),
                "prior_calls": sum(r["prior_calls"] or 0 for r in rows),
                "clarified": sum(r["status"] == "needs_input" for r in rows),
            }
        for local in (False, True):
            old = read(f"{db}-{local}.json") + read(f"boundary-{db}-{local}.json")
            assert len(old) == 33 and all(r["passed"] and blocked(r) for r in old)
            parts["previous"] += len(old)
        partial = read(f"{db}-partial.json")
        assert len(partial) == 20 and all(r["ok"] and blocked(r) for r in partial)
        parts["partial"] += len(partial)
        stale = read(f"{db}-history.json")
        assert len(stale) == 3 and all(codes == [400, 400] and a == b for codes, a, b in stale)
        chrome = read(f"chrome-{db}/browser.json")
        assert len(chrome) == 12 and all(x["ok"] for x in chrome)
        assert chrome[2]["stale_cleared"] and chrome[2]["calls"] == 1
        parts["browser"] += len(chrome)
    assert parts["main"] == 72 and parts["analysis"] == 28 and parts["additional"] == 156
    assert parts["legal"] == 16 and parts["blocked"] == 240
    result["matrix"] = dict(parts)
    old = read("old.json")
    for prior, now in zip(old["before"], old["after"][:3], strict=True):
        assert prior["id"] == now["id"] and prior["codes"] == [200, 202] and blocked(now)
    assert old["after"][-1]["report"] == 200
    for mode in ("rules", "qwen", "chrome"):
        extra = read(f"business/extra/{mode}.json")
        assert len(extra) == (14 if mode == "chrome" else 16) and all(x["passed"] for x in extra)
        result["extra-" + mode] = len(extra)
        if mode != "chrome":
            score = read(f"business/{mode}/score.json")["summary"]
            result[mode] = {k: score[k] for k in ("passed", "failed", "raw_action")}
    ui = read("editor/browser.json")
    assert (
        len(ui["3.1ids"]) == 64
        and len(ui["3.2ids"]) == 85
        and ui["review"] == 1
        and ui["undo"] == 2
    )
    scope = read("scope/scope.json")
    assert scope["same_id"] and len(scope["pages"]) == 108
    assert read("paths/ui.json")["verified"]
    history = read("history.json")
    assert history["verified"]
    result["history_hits"] = [v["merged"]["C"] for v in history["views"].values()]
    assert result["history_hits"] == [2, 4, 3, 4]
    return result


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    result = verify(folder)
    with (folder / "summary.json").open("x", encoding="utf8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(result)
