"""在独立 SQLite 上用 Qwen 队列处理同一压力集。失败不重试，单列原始结果。"""

import csv
import io
import json
import sys
import tempfile
import time
from pathlib import Path

from feedback_lens import records, semantics
from feedback_lens.ingest.service import confirm
from feedback_lens.language import decision
from feedback_lens.storage.db import database
from feedback_lens.storage.schema import metadata


def check(out, folder):
    rows = json.loads((out / "predictions.json").read_text())
    f = io.StringIO()
    w = csv.writer(f)
    w.writerow(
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
    for i, r in enumerate(rows):
        w.writerow(
            ["example", "synthetic", str(i), "", "2026-11-05", "Android", "", "zh", r["text"]]
        )
    db = database(f"sqlite:///{folder}/worker.db")
    metadata.create_all(db)
    sid = confirm(db, f.getvalue().encode())
    with db.begin() as c:
        job = semantics.start(c, sid, "qwen")
    started = time.perf_counter()
    while semantics.step(db):
        pass
    with db.begin() as c:
        release = semantics.publish(c, job, partial=True)
        data = records.load(c, release).body["data"]
        result = {
            "elapsed": time.perf_counter() - started,
            "status": semantics.progress(c, job),
            "items": [],
        }
        for i, row in enumerate(rows, 1):
            item = data[str(i)]
            doc = item["prediction"]
            intent = row["intent"]
            hit = False
            if doc:
                hit = (
                    any(
                        o["topic"] == row["topic"] and o["intent"] == intent
                        for o in doc["opinions"]
                    )
                    if intent == "不确定"
                    else bool(decision(doc, row["topic"], intent))
                )
            result["items"].append(dict(id=i, hit=hit, **item))
        with (out / "qwen.json").open("x") as dest:
            json.dump(result, dest, ensure_ascii=False, indent=1)
        print(result["status"], sum(x["hit"] for x in result["items"]))
    db.dispose()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        check(Path(sys.argv[1]), d)
