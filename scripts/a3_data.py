"""生成演示批次并核查四个分区。评测答案不参与语料指纹或特征。"""

import csv
import hashlib
import json
import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from itertools import combinations

from feedback_lens.storage.db import ROOT

DATA = ROOT / "data/a3"


def read_tsv(name):
    with (DATA / name).open(encoding="utf8", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def examples(split):
    for row in read_tsv("development.tsv"):
        if row["split"] == split:
            for text in row["texts"].split("|"):
                yield text, row["label"], row["family"]


def normalized(text):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text).casefold())


def key(text):
    return hashlib.sha256(normalized(text).encode()).hexdigest()


def write_demo():
    texts = (DATA / "demo.txt").read_text(encoding="utf8").splitlines()
    with (DATA / "discovery.csv").open("w", encoding="utf8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(
            [
                "app",
                "channel",
                "external_id",
                "version",
                "posted_at",
                "platform",
                "rating",
                "language",
                "text",
            ]
        )
        for i, text in enumerate(texts):
            writer.writerow(
                [
                    "learn",
                    "lab",
                    key(text)[:20],
                    "3.1" if i % 3 == 0 else "3.2",
                    f"2026-11-{2 + i % 7:02d}T12:00:00",
                    "Android" if i % 2 else "iOS",
                    1 + i % 2,
                    "zh",
                    text,
                ]
            )


def audit(rows):
    families, seen, manifest = {}, set(), []
    for split, family, text in rows:
        if not family or families.setdefault(family, split) != split:
            raise ValueError(f"模板族跨分区 {family}")
        fingerprint = key(text)
        if not normalized(text) or fingerprint in seen:
            raise ValueError(f"空文本或重复 {family}")
        seen.add(fingerprint)
        manifest.append(
            {
                "split": split,
                "family": family,
                "sha256": fingerprint,
                "language": "zh",
                "source": "synthetic-codex-v1",
                "usage": {"train": "fit", "dev": "tune", "test": "score", "demo": "walkthrough"}[
                    split
                ],
            }
        )
    for (a, fa, x), (b, fb, y) in combinations(rows, 2):
        if a == b:
            continue
        x, y = normalized(x), normalized(y)
        if min(len(x), len(y)) * 2 < 0.8 * (len(x) + len(y)):
            continue
        if SequenceMatcher(None, x, y, autojunk=False).ratio() >= 0.8:
            raise ValueError(f"近重复 {fa} / {fb}")
    return manifest


def build():
    rows = [(s, f, t) for s in ("train", "dev") for t, _, f in examples(s)]
    rows += [
        ("demo", "walkthrough", x)
        for x in (DATA / "demo.txt").read_text(encoding="utf8").splitlines()
    ]
    rows += [("test", r["family"], r["text"]) for r in read_tsv("test.tsv")]
    return audit(rows)


if __name__ == "__main__":
    manifest = build()
    write_demo()
    (DATA / "manifest.json").write_text(
        json.dumps({"split_version": 1, "records": manifest}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf8",
    )
    print("No duplicates or split overlaps", dict(Counter(r["split"] for r in manifest)))
