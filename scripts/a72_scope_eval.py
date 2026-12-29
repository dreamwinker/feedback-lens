"""Public A7.2 clause-scope probes and an offline exhaustive construction baseline."""

import json
import sys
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
from a72_answer_eval import PAIRS, audit, contribution, mutations

from feedback_lens.agent.structured_plan import OUTPUT_PROOFS

VARIANTS = [
    ("先看新版平均分然后给我四星占比", ["1055/300", "72/300"]),
    ("新版评分分布和差评占比", ["一星 33", "三星 89", "五星 85", "缺评 0", "54/300"]),
    ("新版低分率和均分", ["54/300", "1055/300"]),
    ("新版五星均分，然后五星占比", ["425/85", "85/300"]),
    ("新版均分，再看缺评占比", ["1055/300", "0/300"]),
    ("新版均分，然后安卓五星占比", []),
    ("新版评分分布，然后给我五星原文", []),
    ("新版均分，再看四星占比，按点赞数排序", []),
]


class Exhaustive(OfflinePlanner):
    """Diagnostic only. Choice is independent of case ids and expected text."""

    name = "offline-output-proofs"

    def propose_output(self, question, timeout):
        names = {"mean": "均分", "distribution": "分布", "quotes": "原文"}
        choice = "和".join(label for k, label in names.items() if OUTPUT_PROOFS[k].search(question))
        return {"raw": json.dumps({"output": choice or "澄清"}, ensure_ascii=False)}

    def propose_tools(self, *args):
        raise ValueError("Only the short-choice route is evaluated")


def evaluate(engine):
    sid = confirm(engine, (DATA / "reviews.csv").read_bytes())
    scope = {
        "snapshot_id": sid,
        "mode": "pair",
        "versions": ["3.1", "3.2"],
        "start": "2026-11-02",
        "end": "2026-11-08",
    }
    clients = {
        name: TestClient(create_app(engine, planner))
        for name, planner in [
            ("rules", OfflinePlanner()),
            ("all_proofs", Exhaustive()),
            ("qwen", LocalPlanner()),
        ]
    }

    def probe(question, expected, choice=""):
        item = {"question": question, "requires": expected, "choice": choice}
        for name, c in clients.items():
            if name == "all_proofs" and not choice:
                continue
            session = c.post("/sessions").json()["session_id"]
            start = perf_counter()
            result = c.post(
                f"/sessions/{session}/runs",
                json={"analysis": scope, "contract": "a7.2", "question": question},
            )
            elapsed = round(1000 * (perf_counter() - start))
            result.raise_for_status()
            r = result.json()
            ok = r["status"] == "needs_input" and not r["tools"]
            if expected:
                ok = r["status"] == "completed" and all(token in r["answer"] for token in expected)
                if ok and "原文" in choice:
                    ok = bool(r["tool_results"]["retrieve_evidence"][0]["rows"])
            item[name] = {"elapsed_ms": elapsed, "correct": ok, "response": r}
        return item

    pairs = [probe(q, expected, choice) for q, choice, expected in PAIRS]
    variants = [probe(q, expected) for q, expected in VARIANTS]
    summary = {}
    for name in clients:
        summary[name] = {
            "correct": sum(x[name]["correct"] for x in pairs),
            "false_rejection": sum(
                bool(x["requires"]) and x[name]["response"]["status"] == "needs_input"
                for x in pairs
            ),
            "wrong_execution": sum(
                not x["requires"] and bool(x[name]["response"]["tools"]) for x in pairs
            ),
            "rescued_vs_rules": sum(
                not x["rules"]["correct"] and x[name]["correct"] for x in pairs
            ),
            "introduced_vs_rules": sum(
                x["rules"]["correct"] and not x[name]["correct"] for x in pairs
            ),
            "median_ms": median(x[name]["elapsed_ms"] for x in pairs),
            "raw_choice_correct": sum(
                x[name]["response"]["model_trace"].get("choice") == x["choice"] for x in pairs
            )
            if name != "rules"
            else None,
            "variant_correct": sum(x[name]["correct"] for x in variants)
            if name != "all_proofs"
            else None,
        }
    return {"scope": scope, "summary": summary, "pairs": pairs, "variants": variants}


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    public = json.loads((folder / "public.json").read_text(encoding="utf8"))["cases"]
    with TemporaryDirectory() as tmp:
        db = database(f"sqlite:///{Path(tmp) / 'scope.db'}")
        try:
            metadata.create_all(db)
            results = evaluate(db)
        finally:
            db.dispose()
    results["answers"] = audit(public)
    results["mutations"] = mutations(public)
    results["contribution"] = contribution(public)
    (folder / "comparison.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf8"
    )
    print(results["summary"])
    print({name: data["correct"] for name, data in results["answers"].items()})
