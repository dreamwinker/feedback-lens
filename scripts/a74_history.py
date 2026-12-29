"""A populated SQLite upgrade followed by a separate, model-off replay."""

import argparse
import json
import os
import socket
from hashlib import sha256
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from feedback_lens.agent.model import LocalPlanner
from feedback_lens.agent.plan import OfflinePlanner
from feedback_lens.api import create_app
from feedback_lens.ingest.service import confirm
from feedback_lens.storage.db import DATA, database


def check(client, rid):
    path = "/reports/" + rid
    verified = client.get(path + "/verify")
    verified.raise_for_status()
    assert verified.json()["verified"]
    body = client.get(path + "/markdown")
    body.raise_for_status()
    result = verified.json()
    checksum = sha256(body.content).hexdigest()
    assert checksum == result.get("sha256", checksum)
    return {"id": rid, "sha256": checksum, "verified": result}


def create(db, client):
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "d20ea54a5ef7")
    sid = confirm(db, (DATA / "reviews.csv").read_bytes())
    scope = {
        "snapshot_id": sid,
        "start": "2026-11-02",
        "end": "2026-11-08",
        "platform": "",
        "label_version": "fixed-v1",
    }
    old = client.post("/reports", json={"scope": dict(scope, base="3.1", target="3.2")})
    old.raise_for_status()
    legacy = check(client, old.json()["id"])
    command.upgrade(cfg, "head")
    command.check(cfg)
    assert legacy == check(client, legacy["id"])
    session = client.post("/sessions").json()["session_id"]
    url = "/sessions/" + session + "/runs"
    turn = client.post(
        url,
        json={
            "contract": "a7.4",
            "analysis": dict(scope, mode="pair", versions=["3.1", "3.2"]),
            "question": "播放卡顿是不是更新导致的",
        },
    )
    turn.raise_for_status()
    run = turn.json()
    assert run["status"] == "completed", run
    new = client.post(url, json={"contract": "a7.4", "question": "帮我出报告"})
    new.raise_for_status()
    client.post("/sessions/" + session + "/reset").raise_for_status()
    return [legacy, check(client, new.json()["report_id"])]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["create", "verify"])
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    creating = args.mode == "create"
    folder = args.folder.resolve()
    if creating:
        folder.mkdir(parents=True, exist_ok=False)
    path = folder / "archive.db"
    if not creating and not path.is_file():
        raise FileNotFoundError(path)
    manifest = folder / "before.json"
    with socket.socket() as probe:
        probe.settimeout(2)
        available = probe.connect_ex(("127.0.0.1", 18765)) == 0
    assert available == creating, "create 要求本地模型在线，verify 要求模型已停"
    os.environ["LENS_DATABASE_URL"] = "sqlite:///" + path.as_posix()
    db = database()
    try:
        client = TestClient(create_app(db, LocalPlanner() if creating else OfflinePlanner()))
        if creating:
            data = create(db, client)
            manifest.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf8")
        else:
            before = json.loads(manifest.read_text(encoding="utf8"))
            data = [check(client, item["id"]) for item in before]
            assert before == data
        print(
            json.dumps(
                {
                    "model_port_open": available,
                    "mode": args.mode,
                    "reports": [[r["id"], r["sha256"]] for r in data],
                },
                ensure_ascii=False,
            )
        )
    finally:
        db.dispose()


if __name__ == "__main__":
    main()
