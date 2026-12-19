"""仅改回答正文，原始指标和引用保持不动。"""

import sys
from pathlib import Path

from common import DATA, load, save
from score import grade


def mutations(scorer):
    gold = {y["id"]: y for y in load(DATA / "test-gold.json")}
    results = []
    for key, old, new in [
        ("X01", "+6.1 个", "+91.1 个"),
        ("X01", "+6.1 个", "-6.1 个"),
        ("X01", "+3.05 个", "+9.05 个"),
        ("X01", "+3.05 个", "-3.05 个"),
        ("E01", "Android", "iOS"),
        ("E01", "3.2", "3.1"),
        ("E01", "通知", "登录"),
        ("E02", "共 0 条", "共 10 条"),
        ("E02", "播放卡顿", "全部主问题"),
        ("E03", "两版", "3.2"),
        ("E03", "全部平台", "Android"),
        ("M06", "全部主问题", "登录"),
    ]:
        r = load(Path("docs/acceptance/evidence/a5/regression/rules") / (key + ".json"))
        assert scorer(r, gold[key])["passed"]
        turn = r["turns"][-1]["run"]
        assert old in turn["answer"]
        turn["answer"] = turn["answer"].replace(old, new)
        result = scorer(r, gold[key])
        results.append(
            {
                "id": key,
                "answer": turn["answer"],
                "passed": result["passed"],
                "errors": result["errors"],
            }
        )
    return results


if __name__ == "__main__":
    results = mutations(grade)
    save(Path(sys.argv[1]), results)
    print(sum(r["passed"] for r in results), "false passes")
