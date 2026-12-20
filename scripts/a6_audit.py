"""在仓库外对已按白名单映射的评论做离线抽样，仅输出聚合。"""

import csv
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from feedback_lens.ingest.parse import local_time, redact


def audit(rows, cutoff=date(2025, 10, 13), seed="lens-v1"):
    data = []
    for i, row in enumerate(rows):
        t = row["text"].strip()
        if not t or row["rating"] not in ("", "1", "2", "3", "4", "5"):
            continue
        try:
            d = local_time(row["posted_at"]).date()
        except ValueError:
            d = None
        safe = re.sub(r"https?://\S+|@\S+|\d{7,}", "[隐藏]", redact(t))
        data.append((d, i, t, safe, row["rating"]))
    dated = [d for d, *_ in data if d]
    sample = data
    if dated:
        end = min(max(dated), cutoff).replace(day=1)
        start = end
        for _ in range(12):
            start = (start - timedelta(days=1)).replace(day=1)
            sample = [r for r in data if r[0] and start <= r[0] < end]
            if len(sample) >= 500:
                break
    key = lambda r: hashlib.sha256(f"{seed}/{r[1]}".encode()).hexdigest()
    chosen = sorted(sample, key=key)[:1000]
    return {
        "raw": len(rows),
        "isolated": len(rows) - len(data),
        "unselected": len(data) - len(chosen),
        "offline": len(chosen),
        "submitted": 0,
        "eligible": len(sample),
        "stars": dict(Counter(r[4] for r in chosen)),
        "before": len({r[2] for r in chosen}),
        "after": len({r[3] for r in chosen}),
        "fingerprint": hashlib.sha256("".join(map(key, chosen)).encode()).hexdigest(),
    }


if __name__ == "__main__":
    p = Path(sys.argv[1]).resolve()
    if p.is_relative_to(Path(__file__).resolve().parents[1]):
        raise ValueError("仅在仓库外运行")
    with p.open(encoding="utf-8-sig") as f:
        print(
            json.dumps(
                audit(list(csv.DictReader(f)), seed=hashlib.sha256(p.read_bytes()).hexdigest())
            )
        )
