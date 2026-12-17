"""只在开发集比较阈值，固定后再由独立入口评分。"""

import argparse
import json
from pathlib import Path

from a3_data import examples

from feedback_lens.topics.lexical import (
    KEYWORDS,
    UNKNOWN,
    keyword,
    lexical_scores,
    nearest,
    training,
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = list(examples("dev"))
    _, labels, _ = training()
    gold = [label if label in KEYWORDS else UNKNOWN for _, label, _ in rows]
    scores = [lexical_scores(text) for text, _, _ in rows]
    variants = {"keyword": [keyword(text) for text, _, _ in rows]}
    for threshold in (0.06, 0.09, 0.12, 0.15, 0.18, 0.21):
        variants[f"tfidf-{threshold}"] = [nearest(s, labels, threshold) for s in scores]
    result = {}
    for method, preds in variants.items():
        errors = [
            {"text": row[0], "expected": y, "predicted": p}
            for row, y, p in zip(rows, gold, preds, strict=True)
            if y != p
        ]
        result[method] = {"correct": len(rows) - len(errors), "total": len(rows), "errors": errors}
        print(method, len(rows) - len(errors), "/", len(rows))
    args.out.parent.mkdir(exist_ok=True, parents=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
