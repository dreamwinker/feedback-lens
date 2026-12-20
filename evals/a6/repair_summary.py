"""只读汇总返修复跑输出，缺文件或检查失败即停止，不更改历史标准。"""

import json
import sys
from pathlib import Path


def summarize(root):
    def read(path):
        return json.loads((root / path).read_text(encoding="utf-8-sig"))

    result = {}
    for name in ["sqlite", "postgresql"]:
        log = (root / "rc" / (name + ".txt")).read_text(encoding="utf-8-sig")
        assert "245 passed" in log and "84/84 ranges matched" in log
        if name == "postgresql":
            assert "(PostgreSQL) 16.4" in log and "No new upgrade operations detected" in log
        for mode in [False, True]:
            rows = read(f"rc/{name}-{mode}.json")
            assert len({(r["q"], r["follow"]) for r in rows}) == len(rows) == 22
            assert all(
                r["passed"] and r["before"] == r["after"] and r["codes"] == [400, 400] for r in rows
            )
            boundary = read(f"rc/boundary-{name}-{mode}.json")
            assert len(boundary) == 11 and all(
                x["passed"] and x["codes"] == [400, 400] and x["before"] == x["after"]
                for x in boundary
            )
            result[f"{name}-{'local' if mode else 'rules'}"] = {
                "queries": len(rows),
                "additional_clarifications": len(boundary),
                "report_rejections": 2 * (len(rows) + len(boundary)),
                "model_requests": sum(r["model_requests"] for r in rows),
                "clarifications": sum(r["status"] == "needs_input" for r in rows),
            }
    for name in ["rules", "qwen", "chrome"]:
        cases = read(f"rc/business/extra/{name}.json")
        assert all(x["passed"] for x in cases) and len(cases) == (14 if name == "chrome" else 16)
        result["extra-" + name] = len(cases)
        if name != "chrome":
            score = read(f"rc/business/{name}/score.json")["summary"]
            result[name] = {k: score[k] for k in ("passed", "failed", "raw_action")}
            result[name]["sample"] = read(f"models/sample-{name}/scores.json")["metrics"]["投诉"]
    result["open_rules"] = sum(row["hit"] for row in read("challenge/predictions.json"))
    model = read("challenge/qwen.json")
    result["open_local"] = {
        "hits": sum(row["hit"] for row in model["items"]),
        "status": model["status"],
    }
    ui = read("rc/chrome/browser.json")
    assert len(ui["3.2ids"]) == 85 and len(ui["3.1ids"]) == 64
    assert ui["review"] == 1 and ui["undo"] == 2 and len(set(ui["versions"])) == 3
    assert read("rc/paths/ui.json")["verified"]
    browser = read("rc/paths/chrome.json")
    assert len(browser) == 12
    for _, _, button, codes in browser:
        assert codes == ([200, 202] if button else [400, 400])
    history = read("verified/history.json")
    assert history["verified"]
    result["merged"] = [v["merged"]["C"] for v in history["views"].values()]
    scope = read("scope/scope.json")
    assert scope["same_id"] and len(scope["pages"]) == 108
    result["pages"] = len(scope["pages"])
    original = Path(__file__).resolve().parents[2] / "docs/acceptance/evidence/a6"
    for file in ("audit.json", "inject/cases.json", "inject/baseline.json"):
        ref = original / file.replace("inject/", "inject-final/")
        assert read(file) == json.loads(ref.read_text(encoding="utf8"))
    result["unchanged"] = {
        "injection_cases": len(read("inject/cases.json")),
        "audit_unique": read("audit.json")["unique"],
    }
    return result


if __name__ == "__main__":
    root = Path(sys.argv[1])
    result = summarize(root)
    with (root / "summary.json").open("x", encoding="utf8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False))
