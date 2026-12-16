"""独立逐行核对 28 个日期区间 × 3 种平台范围。"""

import csv
from collections import Counter
from datetime import date
from itertools import combinations_with_replacement, product

from fastapi.testclient import TestClient

from feedback_lens.api import create_app
from feedback_lens.storage.db import DATA


def read_csv(name):
    with (DATA / name).open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def test_84_ranges(engine, demo):
    reviews = read_csv("reviews.csv")
    labels = {r["external_id"]: r["primary"] for r in read_csv("labels-v1.csv")}
    windows = combinations_with_replacement([date(2026, 11, d).isoformat() for d in range(2, 9)], 2)
    checked = 0
    with TestClient(create_app(engine)) as api:
        for (start, end), platform in product(windows, ["", "Android", "iOS"]):
            scope = {
                "snapshot_id": demo,
                "base": "3.1",
                "target": "3.2",
                "start": start,
                "end": end,
                "platform": platform,
            }
            rows = [
                r
                for r in reviews
                if start <= r["posted_at"][:10] <= end
                and (not platform or r["platform"] == platform)
                and r["rating"] in "12345"
                and r["rating"]
            ]
            result = api.post("/compare", json=scope).json()
            ids = []
            for i, version in enumerate(["3.1", "3.2"]):
                group = [r for r in rows if r["version"] == version]
                low = [r["external_id"] for r in group if int(r["rating"]) <= 2]
                ids.extend(low)
                actual = result["groups"][i]
                assert (actual["version"], actual["rated"], actual["low"]) == (
                    version,
                    len(group),
                    len(low),
                ), scope
                counts = {t["issue"]: t["counts"][i] for t in result["issues"] if t["counts"][i]}
                assert counts == Counter(labels[k] for k in low), scope
            found = []
            for page in range(1, max(1, (len(ids) + 9) // 10) + 1):
                data = api.post("/evidence", json=scope, params={"page": page}).json()
                assert data["total"] == len(ids), scope
                found.extend(row["external_id"] for row in data["rows"])
            assert sorted(found) == sorted(ids), scope
            checked += 1
    assert checked == 84
    print(f"CSV vs HTTP: {checked}/84 ranges matched")
