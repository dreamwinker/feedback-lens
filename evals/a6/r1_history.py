"""先用前一版真实代码写入错误运行计划，再在原 SQLite 上重试。"""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

EXPECTED = "e40b90468b44a47273d6106e8c069688bd250dc32c659c453cf908910256e755"


TAIL = "8d95ecb7f4f9b726d101d1508a7a5f59a2c8901ac7edb7bc8b4cfee7bda77b42"


def exercise(root, old, question="只看满分评价"):
    from fastapi.testclient import TestClient
    from sqlalchemy import func, select

    from feedback_lens.agent.plan import OfflinePlanner
    from feedback_lens.api import create_app
    from feedback_lens.ingest.service import confirm
    from feedback_lens.storage.db import DATA, database
    from feedback_lens.storage.schema import (
        drafts,
        jobs,
        metadata,
        report_evidence,
        report_tasks,
        reports,
        tickets,
    )

    db = database(f"sqlite:///{root.as_posix()}/prior.db")

    def counts():
        with db.connect() as c:
            return [
                c.scalar(select(func.count()).select_from(t))
                for t in (report_tasks, jobs, reports, report_evidence, drafts, tickets)
            ]

    metadata.create_all(db)
    file = root / "ids.json"
    with TestClient(create_app(db, OfflinePlanner())) as c:
        if old:
            sid = confirm(db, (DATA / "reviews.csv").read_bytes())
            session = c.post("/sessions").json()["session_id"]
            url = f"/sessions/{session}/runs"
            pair = {
                "snapshot_id": sid,
                "base": "3.1",
                "target": "3.2",
                "start": "2026-11-02",
                "end": "2026-11-08",
                "platform": "",
            }
            ids = []
            for q in ["只看两星", question, "切换安卓", "切换苹果"]:
                r = c.post(
                    url, json={"question": q, "confirmed": pair if len(ids) < 2 else None}
                ).json()
                assert r["status"] == "completed", r
                ids.append(r["run_id"])
            file.write_text(json.dumps([url, ids]))
        url, ids = json.loads(file.read_text())
        rows = []
        for rid in ids[1:]:
            r = c.get("/runs/" + rid).json()
            before = counts()
            codes = [
                c.post("/reports" + suffix, json={"run_id": rid}).status_code
                for suffix in ["", "/tasks"]
            ]
            rows.append(
                {
                    "id": rid,
                    "question": r["question"],
                    "answer": r["answer"],
                    "before": before,
                    "codes": codes,
                    "after": counts(),
                }
            )
            assert codes == ([200, 202] if old else [400, 400])
            if not old:
                assert before == counts()
        if not old:
            follow = c.post(url, json={"question": "切换到全部平台"}).json()
            assert follow["status"] == "needs_input"
            rows.append({"follow": follow["answer"]})
            fresh = c.post(url, json={"question": "查询低分率"}).json()
            assert c.post("/reports", json={"run_id": fresh["run_id"]}).status_code == 200
            rows.append({"fresh": fresh["answer"], "report": 200})
    db.dispose()
    return rows


if __name__ == "__main__":
    if sys.argv[1] == "--old":
        root = Path(sys.argv[2])
        (root / "before.json").write_text(
            json.dumps(exercise(root, True, sys.argv[3]), ensure_ascii=False)
        )
    else:
        package = Path(sys.argv[1])
        digest = hashlib.sha256(package.read_bytes()).hexdigest()
        if digest not in (EXPECTED, TAIL):
            raise ValueError("不是已核对的交付包")
        question = "查看差评和热门反馈" if digest == TAIL else "只看满分评价"
        with TemporaryDirectory() as tmp, ZipFile(package) as z:
            root = Path(tmp)
            for name in z.namelist():
                if name.startswith(("src/", "data/fixtures/")):
                    z.extract(name, root)
            subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), "--old", tmp, question],
                cwd=tmp,
                env={**os.environ, "PYTHONPATH": str(root / "src")},
                check=True,
            )
            result = {
                "sha256": digest,
                "before": json.loads((root / "before.json").read_text()),
                "after": exercise(root, False),
            }
            with Path(sys.argv[2]).open("x", encoding="utf8") as f:
                json.dump(result, f, ensure_ascii=False, indent=1)
