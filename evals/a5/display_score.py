"""R3 在原断言基础上核对用户可见模板，不重写历史分数。"""

import re
import sys
from decimal import Decimal
from pathlib import Path

from common import DATA, load, save
from display_mutations import mutations
from score import check, grade

AMOUNT = r"([+-]\d+(?:\.\d+)?) 个百分点"


def visible(run, expected):
    if run["status"] != "completed" or "gold" not in expected:
        return None
    g = expected["gold"]
    answer = run["answer"]
    if expected["action"] == "evidence":
        platform = g["scope"]["platform"] or "全部平台"
        version = g["version"] or "两版"
        topic = g["topic"] or "全部主问题"
        check(
            answer == f"{platform} · {version} · {topic}，共 {g['total']} 条低分原文。",
            "原文范围或条数",
        )
        return "evidence"
    if expected["action"] == "explain" and g["summary"]:
        summary = g["summary"]
        pattern = re.escape(summary["issue"]) + "贡献 " + AMOUNT + "，其余合计 " + AMOUNT + "。"
        found = re.fullmatch(pattern, answer.partition("。")[2])
        check(found is not None, "缺失或多余的贡献摘要")
        for key, word in zip(("change", "rest"), found.groups(), strict=True):
            actual = Decimal(word)
            wanted = Decimal(str(summary[key]))
            check(
                actual.is_signed() == wanted.is_signed()
                and abs(actual - wanted) <= Decimal("0.01"),
                key + " 方向或数值",
            )
        return "summary"
    return None


def supplement(out, y):
    result = grade(out, y)
    result["checked"] = []
    for i, (entry, e) in enumerate(zip(out["turns"], y["turns"], strict=False), 1):
        try:
            kind = visible(entry["run"], e)
            if kind:
                result["checked"].append(kind)
        except (KeyError, TypeError, ValueError) as exc:
            result["errors"].append(f"{i} {exc}")
            result["passed"] = False
    return result


def rescore(folder):
    historical = load(folder / "score.json")
    results = []
    for y, prior in zip(load(DATA / "test-gold.json"), historical["results"], strict=True):
        raw = load(folder / (y["id"] + ".json"))
        assert grade(raw, y) == prior
        current = supplement(raw, y)
        results.append(
            {
                "id": y["id"],
                "before": prior["passed"],
                "after": current["passed"],
                "checks": current["checked"],
                "errors": current["errors"],
            }
        )
    return {
        "original": sum(x["before"] for x in results),
        "supplemented": sum(x["after"] for x in results),
        "rows": results,
    }


if __name__ == "__main__":
    dest = Path(sys.argv[1])
    changed = mutations(supplement)
    save(dest / "green/mutations.json", changed)
    assert not any(r["passed"] for r in changed)
    for label, base in [
        ("first", Path("docs/acceptance/evidence/a5/first")),
        ("regression", Path("docs/acceptance/evidence/a5/regression")),
        ("replay", dest / "replay"),
    ]:
        for mode in ("rules", "qwen"):
            data = rescore(base / mode)
            save(dest / f"display-{label}-{mode}.json", data)
            print(label, mode, data["original"], data["supplemented"])
