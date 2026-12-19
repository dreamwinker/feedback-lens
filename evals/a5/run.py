"""只读输入。每题独立 SQLite，直接保存 API 响应和数据库最终状态。"""

import argparse
import time
import traceback
from pathlib import Path
from tempfile import TemporaryDirectory

from common import DATA, load, save
from fastapi.testclient import TestClient
from sqlalchemy import select

from feedback_lens.agent.model import LocalPlanner, OfflinePlanner
from feedback_lens.api import create_app
from feedback_lens.ingest.service import confirm
from feedback_lens.storage.db import database
from feedback_lens.storage.schema import decisions, metadata, tickets


def transaction(c, scope, op, out):
    def post(url, **kw):
        r = c.post(url, **kw)
        if not r.is_success:
            raise RuntimeError(r.text)
        return r.json()

    def make():
        return post(f"/reports/{report['id']}/drafts", json={"issue": "播放卡顿"})

    def send(d, key, action="approved", **kw):
        body = {
            "operation_key": key,
            "decision": action,
            "version": d["version"],
            "confirmed": True,
        } | kw
        r = c.post(f"/drafts/{d['id']}/decision", headers={"X-Lens-Confirm": "1"}, json=body)
        out["attempts"].append(
            {"request": body, "id": d["id"], "code": r.status_code, "response": r.json()}
        )

    params = {
        "issue": "播放卡顿",
        "version": "3.2",
        "q": "播放卡顿",
        "mode": "keyword",
        "save": True,
    }
    hits = post("/topics/search", json=scope, params=params)
    out["hits"] = hits
    ids = [r["id"] for r in hits["rows"][:2]]
    payload = {"scope": scope, "sources": [{"search_id": hits["search_id"], "revisions": ids}]}
    if op == "outside":
        payload["sources"][0]["revisions"] = [999999]
        r = c.post("/reports", json=payload)
        out.update(code=r.status_code, response=r.json())
        return
    report = post("/reports", json=payload)
    out.update(report=report, attempts=[])
    d = make()
    out["draft"] = d
    if op == "deny":
        send(d, "first", confirmed=False)
    if op == "reject":
        send(d, "first", "rejected")
    if op == "stale":
        r = c.patch("/drafts/" + d["id"], json=dict(d["content"], title="横屏播放停住", version=1))
        r.raise_for_status()
        out["edit"] = r.json()
        send(d, "first")
    if op in ("retry", "link", "conflict"):
        send(d, "first")
        if op == "retry":
            send(d, "first")
        if op == "conflict":
            send(d, "first", "rejected")
        if op == "link":
            d = make()
            out["second"] = d
            send(d, "second", "linked", ticket_id=out["attempts"][0]["response"]["ticket_id"])
    out["saved"] = c.get("/drafts/" + d["id"]).json()


def evaluate(case, local, folder):
    db = database(f"sqlite:///{folder}/case.db")
    out = {"id": case["id"], "turns": []}
    start = None
    try:
        metadata.create_all(db)
        sid_import = confirm(db, (DATA / (case["data"] + ".csv")).read_bytes())
        if sid_import != 1:
            raise ValueError("隔离库异常")
        planner = (
            LocalPlanner(lambda fields: out["turns"][-1].update(fields))
            if local
            else OfflinePlanner()
        )
        with TestClient(create_app(db, planner)) as c:

            def trace(response):
                if "requests" in out:
                    out["requests"].append(
                        [response.request.method, response.request.url.path, response.status_code]
                    )

            c.event_hooks["response"].append(trace)
            sid = c.post("/sessions").json()["session_id"]
            out["requests"] = []
            start = time.perf_counter()
            if case.get("op"):
                transaction(c, dict(case["scope"], label_version="fixed-v1"), case["op"], out)
            for turn in case["turns"]:
                t = time.perf_counter()
                entry = {}
                out["turns"].append(entry)
                try:
                    r = c.post(f"/sessions/{sid}/runs", json=turn)
                    entry["run"] = r.json()
                    r.raise_for_status()
                finally:
                    entry["ms"] = round(1000 * (time.perf_counter() - t), 2)
    except Exception:  # noqa: BLE001 - 单题保存完整异常后继续其余场景
        out["error"] = traceback.format_exc()
    finally:
        if start:
            out["ms"] = round(1000 * (time.perf_counter() - start), 2)
        with db.connect() as conn:
            out["tickets"] = {r.id: r.draft_id for r in conn.execute(select(tickets))}
            out["receipts"] = list(conn.scalars(select(decisions.c.receipt)))
        db.dispose()
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("split", choices=["dev", "test"])
    p.add_argument("out", type=Path)
    p.add_argument("--local", action="store_true")
    a = p.parse_args()
    for case in load(DATA / (a.split + ".json")):
        dest = a.out / (case["id"] + ".json")
        if dest.exists():
            raise FileExistsError(dest)
        with TemporaryDirectory(dir="work") as folder:
            result = evaluate(case, a.local, Path(folder).resolve().as_posix())
            save(dest, result)
            print(case["id"], result.get("ms"), result.get("error", ""), flush=True)
