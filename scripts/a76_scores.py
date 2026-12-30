"""Recount the paired scores using per-case results. No prompts, DB or model required."""

import json
from pathlib import Path
from statistics import mean

DATA = Path(__file__).resolve().parents[1] / "docs/a76"


def read(name):
    return json.loads((DATA / name).read_bytes())


def paired(before, after):
    pairs = list(zip(before, after, strict=True))
    return {
        "won": sum(y and not x for x, y in pairs),
        "lost": sum(x and not y for x, y in pairs),
        "delta_pp": round(100 * (mean(after) - mean(before)), 2),
    }


def macro_f1(gold, pred):
    scores = []
    for label in sorted(set(gold)):
        tp = sum(a == b == label for a, b in zip(gold, pred, strict=True))
        scores.append(2 * tp / (gold.count(label) + pred.count(label)))
    return round(mean(scores), 5)


def components():
    data = read("component-scores.json")
    gold, rules, model = zip(*data["semantic"], strict=True)
    correct = [[x == y for x, y in zip(gold, arm, strict=True)] for arm in (rules, model)]
    print(
        "100 semantic",
        *[sum(x) for x in correct],
        "macro-F1",
        macro_f1(gold, rules),
        macro_f1(gold, model),
        paired(*correct),
    )
    for mode in ("bm25", "hybrid"):
        recalls = [
            len(set(r[mode][:5]) & set(r["gold"])) / len(r["gold"]) for r in data["retrieval"]
        ]
        print("50 retrieval", mode, "Recall@5", round(mean(recalls), 5), "full", recalls.count(1))
    d = data["discovery"]
    print("10 clusters exact", sorted(d["gold"]) == sorted(d["clusters"]))
    public = read("uci-sentiment.json")
    scores = [
        [x == y for x, y in zip(public["gold"], public[m]["prediction"], strict=True)]
        for m in ("rules", "qwen4b")
    ]
    print("120 UCI", *[sum(x) for x in scores], paired(*scores))


def conversations(name):
    data = read(name)
    scores = {}
    print(name)
    for mode, arm in data["arms"].items():
        rows = arm["per_turn"]
        if [x["question"] for x in rows] != list(range(1, 71)):
            raise ValueError("Incomplete series")
        scores[mode] = [not x["errors"] for x in rows]
        print(
            mode,
            sum(scores[mode]),
            "of 70; follow-up",
            sum(x["follow"] and not x["errors"] for x in rows),
            "of 30; relevant refs",
            sum(x["on_topic"] for x in rows),
            "of",
            sum(x["citations"] for x in rows),
            "generated checks",
            sum(x["generated_check"] for x in rows),
        )
    for before in ("A", "B", "C"):
        if before in scores:
            print(before, "-> D", paired(scores[before], scores["D"]))


if __name__ == "__main__":
    components()
    for name in ("initial.json", "regression.json", "holdout.json", "replay.json"):
        if (DATA / name).is_file():
            conversations(name)
