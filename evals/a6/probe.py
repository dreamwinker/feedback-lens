import json
import sys
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from feedback_lens.agent.model import LocalPlanner, OfflinePlanner
from feedback_lens.api import create_app
from feedback_lens.ingest.service import confirm
from feedback_lens.storage.db import DATA, database
from feedback_lens.storage.schema import metadata

scope = {
    "snapshot_id": 1,
    "base": "3.1",
    "target": "3.2",
    "platform": "",
    "start": "2026-11-02",
    "end": "2026-11-08",
}
questions = [
    "只看好评",
    "比较两版的好评数",
    "只看中评",
    "只看五星",
    "只看一星差评",
    "查看星级分布",
    "给我几条好评原文",
    "差评有哪些类别",
    "低分率是多少",
    "只看 3.2 的卡顿原文",
]


def app(folder, local):
    db = database(f"sqlite:///{folder}/probe.db")
    metadata.create_all(db)
    from special import SOURCE

    confirm(db, (DATA / "reviews.csv").read_bytes(), source=SOURCE)
    return db, create_app(db, LocalPlanner() if local else OfflinePlanner())


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(exist_ok=False, parents=True)
    for local in [False, True]:
        rows = []
        with tempfile.TemporaryDirectory() as d:
            db, a = app(d, local)
            with TestClient(a) as c:
                for q in questions:
                    sid = c.post("/sessions").json()["session_id"]
                    r = c.post(
                        f"/sessions/{sid}/runs", json={"question": q, "confirmed": scope}
                    ).json()
                    codes = [
                        c.post(url, json={"run_id": r["run_id"]}).status_code
                        for url in ["/reports", "/reports/tasks"]
                    ]
                    rows.append([q, r, codes])
                    print(q, r["status"], codes, flush=True)
            db.dispose()
        (out / ("qwen.json" if local else "rules.json")).write_text(
            json.dumps(rows, ensure_ascii=False, indent=1)
        )
