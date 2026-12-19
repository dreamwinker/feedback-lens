"""在仓库根目录读取 CSV 原始行，不向产品数据库写入。"""

import csv
from collections import Counter
from pathlib import Path


def read(p):
    with p.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


labels = {r["external_id"]: r["primary"] for r in read(Path("data/fixtures/labels-v1.csv"))}
for folder in ["data/fixtures", "data/a3", "evals/a5/data"]:
    for p in sorted(Path(folder).glob("*.csv")):
        rows = read(p)
        if not rows or "posted_at" not in rows[0]:
            continue
        days = sorted(r["posted_at"][:10] for r in rows)
        low = [r for r in rows if r["rating"] in ("1", "2")]
        print(
            p.stem,
            len(rows),
            len({r["text"] for r in rows}),
            len(low),
            sum(r["rating"] == "" for r in rows),
            days[0],
            days[-1],
            sorted({r["version"] for r in rows}),
            Counter(labels.get(r["external_id"], "未分类") for r in low),
        )
