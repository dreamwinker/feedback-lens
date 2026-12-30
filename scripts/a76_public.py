"""Unmodified Amazon review snippets from Kotzias (2015), UCI 331; see docs/a76."""

import hashlib
import json
import random
from argparse import ArgumentParser
from pathlib import Path
from time import perf_counter
from zipfile import ZipFile

from feedback_lens.insights.local import generate
from feedback_lens.insights.meaning import analyze


def corpus(path):
    if hashlib.sha256(path.read_bytes()).hexdigest() != (
        "afc26626d710899948693e1a61405dce197f57ffa719fa1130d346b4cc095343"
    ):
        raise ValueError("Unexpected UCI archive digest")
    with ZipFile(path) as z:
        lines = (
            z.read("sentiment labelled sentences/amazon_cells_labelled.txt").decode().splitlines()
        )
    return lines


def research(path, question):
    from feedback_lens.insights.brief import ask

    # Single source identifier only. UCI supplies neither versions nor stars.
    rows = [
        {"text": line.rsplit("\t", 1)[0], "version": "Amazon", "platform": None, "rating": None}
        for line in corpus(path)
    ]
    answer = ask(rows, question, model=generate)
    return {
        "doi": "10.24432/C57604",
        "subset": "amazon_cells",
        "question": question,
        "metadata": "Amazon is the corpus name. No versions, platforms or ratings.",
        **answer,
    }


def evaluate(path):
    lines = corpus(path)
    sample = random.Random(7601).sample(range(len(lines)), 120)
    texts, labels = zip(*(lines[i].rsplit("\t", 1) for i in sample), strict=True)
    gold = ["positive" if x == "1" else "negative" for x in labels]
    report = {
        "doi": "10.24432/C57604",
        "subset": "amazon_cells",
        "n": len(texts),
        "positive": gold.count("positive"),
        "seed": 7601,
        "row_0based": sample,
        "gold": gold,
    }
    for mode, model in [("rules", None), ("qwen4b", generate)]:
        start = perf_counter()
        result = analyze(list(texts), model)
        matches = [a == b for a, b in zip(result, gold, strict=True)]
        report[mode] = {
            "correct": sum(matches),
            "seconds": round(perf_counter() - start, 2),
            "prediction": result,
        }
        print(mode, sum(matches), len(matches), flush=True)
    pairs = zip(report["rules"]["prediction"], report["qwen4b"]["prediction"], gold, strict=True)
    changes = [int(b == g) - int(a == g) for a, b, g in pairs]
    report.update(gains=changes.count(1), losses=changes.count(-1))
    return report


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--question", help="Ask a qualitative question over all 1000 reviews")
    args = parser.parse_args()
    metrics = research(args.archive, args.question) if args.question else evaluate(args.archive)
    with args.out.open("x", encoding="utf-8") as f:
        json.dump(metrics, f, ensure_ascii=False, indent=2)
        f.write("\n")
