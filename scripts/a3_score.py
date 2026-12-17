"""单独加载预测和评审结果，禁止向分类、聚类回传答案。"""

import argparse
import csv
import json
from itertools import combinations
from pathlib import Path
from statistics import mean

from feedback_lens.storage.db import ROOT
from feedback_lens.topics.lexical import KEYWORDS, UNKNOWN

DATA = ROOT / "data/a3"
HIDDEN = "学习进度"


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def template(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for name, header, rows in [
        (
            "answers.tsv",
            ["id", "text", "target"],
            [(r["id"], r["text"], "") for r in read(DATA / "test.tsv")],
        ),
        (
            "queries.tsv",
            ["query", "relevant"],
            [(q, "") for q in (DATA / "questions.txt").read_text(encoding="utf8").splitlines()],
        ),
    ]:
        with (folder / name).open("x", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f, delimiter="\t")
            w.writerow(header)
            w.writerows(rows)


def classification(gold, predicted):
    if gold.keys() != predicted.keys():
        raise ValueError("预测缺失或多出 ID")
    classes = [*KEYWORDS, UNKNOWN]
    matrix = {y: {p: 0 for p in classes} for y in classes}
    errors = []
    for i, y in gold.items():
        y = y if y in KEYWORDS else UNKNOWN
        p = predicted[i]
        matrix[y][p] += 1
        if y != p:
            errors.append({"id": i, "expected": y, "predicted": p})
    report = {}
    for y in classes:
        support = sum(matrix[y].values())
        count = sum(row[y] for row in matrix.values())
        report[y] = {
            "support": support,
            "predicted": count,
            "f1": 2 * matrix[y][y] / (support + count) if support + count else 0,
        }
    return {
        "classes": report,
        "matrix": matrix,
        "errors": errors,
        "macro_f1": mean(r["f1"] for r in report.values()),
        "unknown_rate": report[UNKNOWN]["predicted"] / len(gold),
    }


def clustering(gold, run):
    pool = run["ids"]
    groups = [{pool[i] for i in g["members"]} for g in run["groups"]]
    noise = {pool[i] for i in run["noise"]}
    if set(pool) != noise.union(*groups) or sum(map(len, groups)) + len(noise) != len(pool):
        raise ValueError("聚类分区不完整")
    hidden = {i for i, y in gold.items() if y == HIDDEN}
    # 评价时才匹配隐藏主题。最大交集相同则优先误并较少的一组。
    best = max(groups, key=lambda g: (len(g & hidden), -len(g)), default=set())
    if not best & hidden:
        best = set()
    pairs = {"tp": 0, "fp": 0, "fn": 0, "tn": 0}
    for a, b in combinations(pool, 2):
        same = gold[a] == gold[b] and gold[a] != "其他"
        joined = any(a in g and b in g for g in groups)
        pairs[
            {(True, True): "tp", (True, False): "fn", (False, True): "fp", (False, False): "tn"}[
                same, joined
            ]
        ] += 1
    return {
        "hidden_support": len(hidden),
        "unknown_pool": len(pool),
        "groups": len(groups),
        "noise": sorted(noise),
        "hit": sorted(best & hidden),
        "wrong_merge": sorted(best - hidden),
        "missed": sorted(hidden - best),
        "lost_before_clustering": sorted(hidden - set(pool)),
        "pairs": pairs,
    }


def retrieval(relevant, pred):
    if pred.keys() != relevant.keys():
        raise ValueError("查询不全")
    rows = []
    for q, expected in relevant.items():
        hits = pred[q]
        found = {x["id"] for x in hits}
        if len(hits) > 5 or len(found) != len(hits):
            raise ValueError("返回超限或重复")
        rows.append(
            {
                "query": q,
                "recall": len(expected & found) / len(expected) if expected else None,
                "missed": sorted(expected - found),
                "outside_qrels": sorted(found - expected),
            }
        )
    recalls = [r["recall"] for r in rows if r["recall"] is not None]
    negative = [r for r in rows if r["recall"] is None]
    return {
        "recall_at_5": mean(recalls) if recalls else None,
        "n": len(recalls),
        "empty_correct": sum(not r["outside_qrels"] for r in negative),
        "negative_n": len(negative),
        "queries": rows,
    }


def score(pred, folder=DATA):
    answers = read(folder / "answers.tsv")
    docs = read(DATA / "test.tsv")
    gold = {r["id"]: r["target"].strip() for r in answers}
    if (
        set(gold) != {r["id"] for r in docs}
        or len(gold) != len(answers)
        or not set(gold.values()) <= set(KEYWORDS) | {HIDDEN, "其他"}
    ):
        raise ValueError("标注不全、重复或主题无效")
    queries = read(folder / "queries.tsv")
    relevant = {}
    for r in queries:
        value = r["relevant"].strip()
        if not value and folder != DATA:
            raise ValueError("人工标注无匹配时填写 NONE，空白表示未评")
        ids = set() if value == "NONE" else set(value.split())
        if not ids <= gold.keys() or r["query"] in relevant:
            raise ValueError("相关集错误")
        relevant[r["query"]] = ids
    return {
        "source": "synthetic-codex-v1" if folder == DATA else "external-unverified",
        "classification": {m: classification(gold, c) for m, c in pred["classification"].items()},
        "clustering": {m: clustering(gold, c) for m, c in pred["clustering"].items()},
        "retrieval": {m: retrieval(relevant, c) for m, c in pred["search"].items()},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--template", type=Path)
    parser.add_argument("--annotations", type=Path, default=DATA)
    parser.add_argument("--predictions", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.template:
        template(args.template)
    elif args.predictions and args.out:
        result = score(json.loads(args.predictions.read_text(encoding="utf8")), args.annotations)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
        for m, c in result["classification"].items():
            print(m, "F1", c["macro_f1"], "unknown", c["unknown_rate"], "errors", len(c["errors"]))
        for m, c in result["clustering"].items():
            print(
                m,
                c["unknown_pool"],
                c["groups"],
                [len(c[k]) for k in ("hit", "wrong_merge", "missed", "noise")],
                c["pairs"],
            )
        for m, c in result["retrieval"].items():
            print(m, c["recall_at_5"], c["empty_correct"], "/", c["negative_n"])
    else:
        parser.error("需要 --template 或 --predictions 与 --out")
