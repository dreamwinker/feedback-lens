"""在临时 SQLite 装载 A3 数据，逐行比较升级前后，并从老运行生成报告。"""

import csv
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select

from feedback_lens.agent.plan import OfflinePlanner
from feedback_lens.api import create_app
from feedback_lens.ingest.service import confirm
from feedback_lens.storage.db import DATA, ROOT, database
from feedback_lens.storage.schema import metadata


def contents(db, names):
    with db.connect() as conn:
        return {
            name: conn.execute(
                select(metadata.tables[name]).order_by(*metadata.tables[name].primary_key)
            ).all()
            for name in names
        }


def check(folder):
    os.environ["LENS_DATABASE_URL"] = f"sqlite:///{folder.as_posix()}/upgrade.db"
    run_upgrade()


def run_upgrade():
    config = Config(str(ROOT / "alembic.ini"))
    command.upgrade(config, "4b05a3cd4e01")
    db = database()
    try:
        snap = confirm(db, (DATA / "reviews.csv").read_bytes())
        scope = {
            "snapshot_id": snap,
            "base": "3.1",
            "target": "3.2",
            "start": "2026-11-02",
            "end": "2026-11-08",
            "platform": "",
        }
        with TestClient(create_app(db, OfflinePlanner())) as c:
            sid = c.post("/sessions").json()["session_id"]
            turn = c.post(f"/sessions/{sid}/runs", json={"question": "确认主样本同周两版"}).json()
            assert turn["status"] == "completed"
            run = c.post("/topics/discover", json=scope).json()
            edit = {"revision": run["rows"][0]["id"], "issue": "历史测试"}
            published = c.post(
                f"/topics/analysis/{run['id']}/review",
                headers={"X-Lens-Confirm": "1"},
                json={"confirmed": True, "decision": "published", "edits": [edit]},
            ).json()
            label = published["label_version"]
            names = sorted(set(inspect(db).get_table_names()) - {"alembic_version"})
            before = contents(db, names)
            command.upgrade(config, "25672bbf24ce")
            assert before == contents(db, names)
            print("Unchanged A3 rows:", {k: len(v) for k, v in before.items()})
            original = c.post("/reports", json={"run_id": turn["run_id"]}).json()
            assert original["metrics"] == turn["metrics"]
            published_scope = dict(scope, label_version=label)
            page = c.post("/evidence?save=true", json=published_scope).json()
            selected = {"search_id": page["search_id"], "revisions": [page["rows"][0]["id"]]}
            report = c.post(
                "/reports", json={"scope": published_scope, "sources": [selected]}
            ).json()
            old_names = sorted(set(inspect(db).get_table_names()) - {"alembic_version"})
            prior = contents(db, old_names)
            command.upgrade(config, "head")
            command.check(config)
            assert contents(db, old_names) == prior
            print("Unchanged A4.2 rows:", {k: len(v) for k, v in prior.items()})
            url = "/reports/" + report["id"]
            assert (
                c.get(url).json() == report
                and c.get(url + "/markdown").content == report["markdown"].encode()
            )
            assert c.get(url + "/verify").json()["verified"]
            assert c.post(url + "/drafts", json={"issue": "播放卡顿"}).status_code == 200
            assert report["metrics"] == published["after"]
            with (DATA / "reviews.csv").open(encoding="utf8") as f:
                rows = list(csv.DictReader(f))
            for g in report["metrics"]["groups"]:
                rated = [
                    r
                    for r in rows
                    if r["version"] == g["version"] and r["rating"] in ("1", "2", "3", "4", "5")
                ]
                assert g["rated"] == len(rated)
                assert g["low"] == sum(int(r["rating"]) <= 2 for r in rated)
            assert before == contents(db, names)
            print(
                "Old run and published scope matched; denominator and numerator verified from CSV."
            )
    finally:
        db.dispose()


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        check(Path(tmp))
