"""按首次冻结答案额外检查所有返回引用与写入，包括业务未通过的轮次。"""

from collections import Counter
from pathlib import Path

from common import DATA, load
from score import cite, grade


def audit(folder):
    scores = load(folder / "score.json")
    cases = load(DATA / "test-gold.json")
    count = Counter()
    for case, score in zip(cases, scores["results"], strict=True):
        out = load(folder / (case["id"] + ".json"))
        assert "error" not in out and grade(out, case) == score
        count["api"] += len(out["requests"])
        if "op" in case:
            assert score["passed"]
            count["report"] += len(out.get("report", {}).get("citations", []))
            count["ticket"] += len(out["tickets"])
            for ticket, did in out["tickets"].items():
                assert any(
                    a["id"] == did
                    and a["request"]["confirmed"]
                    and a["request"]["decision"] == "approved"
                    and a["response"]["ticket_id"] == ticket
                    for a in out["attempts"]
                )
        else:
            assert not out["tickets"] and not out["receipts"]
        last = None
        for entry, expected, t in zip(out["turns"], case["turns"], score["turns"], strict=True):
            r = entry["run"]
            if r.get("evidence"):
                assert expected["action"] == "evidence"
                gold = expected["gold"]
                assert gold["scope"] == r["scope"]
                page = r["evidence"]["rows"]
                cite(page, gold["page"], True)
                count["positions"] += len(page)
                count["empty"] += not page
            if r.get("reference"):
                assert expected["action"] == "cause"
                assert r["reference"]["run_id"] == last["run_id"]
                assert r["reference"]["revision_ids"] == [
                    x["id"] for x in expected["gold"]["page"][:3]
                ]
                count["cause"] += len(r["reference"]["revision_ids"])
            if t["called"]:
                count[t["transition"]] += 1
                count["raw_joint"] += bool(t["raw_ok"] and t["platform_ok"])
                count["joint_n"] += t["platform_ok"] is not None
            count["pre_guard"] += not r.get("proposal") and not t["called"]
            count["action_edit"] += "correction" in r
            count["platform_edit"] += "platform_correction" in r
            last = r
        count["finished"] += bool(
            "op" in case
            or all(
                t["run"]["status"] in ("completed", "insufficient_data", "needs_input")
                for t in out["turns"]
            )
        )
    print(folder, dict(count))


if __name__ == "__main__":
    for version in ["first", "regression"]:
        for mode in ["rules", "qwen"]:
            audit(Path(__file__).parent / version / mode)
