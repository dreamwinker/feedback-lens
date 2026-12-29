"""Check shared histograms against the public CSV across platforms and ratings."""

import csv
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from a7_plan_eval import DATA, OfflinePlanner, TestClient, confirm, create_app, database, metadata


def grid(db):
    path = DATA / "reviews.csv"
    snapshot = confirm(db, path.read_bytes())
    with path.open(encoding="utf-8-sig") as source:
        rows = [
            r
            for r in csv.DictReader(source)
            if r["version"] == "3.2"
            and "2026-11-02" <= r["posted_at"][:10] <= "2026-11-08"
            and r["rating"]
        ]
    client = TestClient(create_app(db, OfflinePlanner()))
    for name, platform in [("", ""), ("安卓", "Android"), ("苹果", "iOS")]:
        stars = [int(r["rating"]) for r in rows if not platform or r["platform"] == platform]
        scope = {
            "snapshot_id": snapshot,
            "mode": "pair",
            "versions": ["3.1", "3.2"],
            "start": "2026-11-02",
            "end": "2026-11-08",
        }
        for number, label in enumerate("一二三四五", 1):
            for metric in ["均分", "评分分布"]:
                question = f"先看{name}新版{metric}，然后给我{label}星占比"
                session = client.post("/sessions").json()["session_id"]
                response = client.post(
                    f"/sessions/{session}/runs",
                    json={"analysis": scope, "contract": "a7.2", "question": question},
                )
                response.raise_for_status()
                run = response.json()
                expected = [
                    f"{stars.count(number)}/{len(stars)}（{100 * stars.count(number) / len(stars):.2f}%）"
                ]
                if metric == "均分":
                    expected.append(f"{sum(stars)}/{len(stars)}")
                else:
                    expected.extend(
                        f"{key}星 {stars.count(i)}" for i, key in enumerate("一二三四五", 1)
                    )
                ok = (
                    run["status"] == "completed"
                    and all(t in run["answer"] for t in expected)
                    and run["tool_plan"]["scope"]["platform"] == platform
                    and [step["name"] for step in run["tools"]] == ["statistics", "verify_result"]
                )
                yield {"question": question, "expected": expected, "ok": ok, "run": run}


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        engine = database(f"sqlite:///{Path(tmp) / 'grid.db'}")
        try:
            metadata.create_all(engine)
            results = list(grid(engine))
        finally:
            engine.dispose()
    (Path(sys.argv[1]) / "grid.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf8"
    )
    print(sum(x["ok"] for x in results), "/", len(results))
    assert len(results) == 30 and all(x["ok"] for x in results)
