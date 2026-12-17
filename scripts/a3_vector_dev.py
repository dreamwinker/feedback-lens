"""开发集诊断。保留各候选阈值的误差和无匹配样例。"""

import argparse
import json
from pathlib import Path

from a3_data import examples

from feedback_lens.topics.lexical import KEYWORDS, UNKNOWN, nearest, training
from feedback_lens.topics.vectors import vector


def run():
    train, labels, _ = training()
    rows = list(examples("dev"))
    texts = [t for t, _, _ in rows]
    expected = [y if y in KEYWORDS else UNKNOWN for _, y, _ in rows]
    vectors = [vector(t) for t in texts]
    scores = [[float(v @ vector(t)) for t in train] for v in vectors]
    results = {}
    for floor in [0.80, 0.82, 0.84, 0.86, 0.88, 0.90]:
        predictions = [nearest(s, labels, floor) for s in scores]
        wrong = [
            {"text": t, "prediction": p, "expected": y}
            for t, p, y in zip(texts, predictions, expected, strict=True)
            if p != y
        ]
        results[floor] = {"correct": len(rows) - len(wrong), "errors": wrong}
        print(floor, results[floor]["correct"])
    queries = {}
    for q in [
        "收不到手机验证短信",
        "请问如何寄快递",
        "开播前没人通知我",
        "还有多久能退钱",
        "租房押金怎么办",
        "怎么预订酒店",
    ]:
        queries[q] = sorted(
            [(float(vector(q) @ vector(t, "passage")), t) for t in texts], reverse=True
        )[:5]
        print(q, queries[q][0])
    pairs = []
    for i, (_, y, _) in enumerate(rows):
        if y not in KEYWORDS:
            for j in range(i):
                z = rows[j][1]
                if z not in KEYWORDS:
                    pairs.append(
                        (
                            round(float(vectors[i] @ vectors[j]), 5),
                            y == z and y != "其他",
                            texts[i],
                            texts[j],
                        )
                    )
    for floor in [0.82, 0.84, 0.86, 0.88, 0.90]:
        print(
            "pairs",
            floor,
            sum(s >= floor and same for s, same, *_ in pairs),
            sum(s >= floor and not same for s, same, *_ in pairs),
        )
    return {"classification": results, "search": queries, "unknown_pairs": pairs}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.write_text(json.dumps(run(), ensure_ascii=False, indent=2), encoding="utf8")
