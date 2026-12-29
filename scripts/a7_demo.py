"""Run one public demo against an isolated synthetic corpus, without a web server."""

import json
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from feedback_lens.agent.hybrid import Hybrid, Qwen
from feedback_lens.api import create_app
from feedback_lens.ingest.service import confirm
from feedback_lens.storage.db import DATA, database
from feedback_lens.storage.schema import metadata


def run(db, mode, use_model, out):
    metadata.create_all(db)
    snapshot = confirm(db, (DATA / "reviews.csv").read_bytes())
    scope = {
        "snapshot_id": snapshot,
        "mode": "pair",
        "versions": ["3.1", "3.2"],
        "start": "2026-11-02",
        "end": "2026-11-08",
    }
    planner = Hybrid(Qwen() if use_model else None)
    with TestClient(create_app(db, planner), headers={"X-Lens-Confirm": "1"}) as c:

        def post(url, **data):
            response = c.post(url, json=data)
            response.raise_for_status()
            return response.json()

        def ask(sid, question, **extra):
            r = post(f"/sessions/{sid}/runs", contract="a7.4", question=question, **extra)
            print("\n", question, "\n", r["answer"])
            if r["status"] != "completed":
                raise RuntimeError(r["answer"])
            return r

        sid = post("/sessions")["session_id"]
        first = ask(sid, "什么类型的差评最多了？", analysis=scope)
        assert "播放卡顿" in first["answer"] and "36/74" in first["answer"]
        ask(sid, "是新版才出现的吗？")
        last = ask(sid, "这个问题是不是更新导致的？")
        assert "6/200" in last["answer"] and "30/300" in last["answer"]
        receipt = post(
            "/reports",
            contract="a7.4",
            session_id=sid,
            run_id=last["run_id"],
            operation_key=last["run_id"],
        )
        link = "/reports/" + receipt["report_id"]
        exported = c.get(link + "/markdown")
        exported.raise_for_status()
        verification = c.get(link + "/verify").json()
        assert verification["verified"] and not verification["differences"]
        assert verification["sha256"] == sha256(exported.content).hexdigest()
        assert receipt["source_run_id"] == last["run_id"]
        if out:
            out.mkdir(parents=True, exist_ok=True)
            with (out / "report.md").open("xb") as f:
                f.write(exported.content)
        print("\n报告核验通过，冻结引用", len(verification["citations"]), "条。")
        # This separate retrieval uses the same snapshot, without changing the frozen report.
        search = post(
            "/analysis/evidence/search",
            scope=scope,
            query="播放两分钟就卡住",
            topic="播放",
            intent="投诉",
            mode=mode,
        )
        print("独立证据检索", mode, "范围", search["count"], "过阈值", search["qualified"])
        for key in ("support", "counter"):
            rows = search["evidence"][key]
            print(key, [(item["id"], item["span"]["quote"]) for item in rows])
            assert rows
        if use_model:
            fresh = post("/sessions")["session_id"]
            r = ask(fresh, "新版评分的算术均值", analysis=scope)
            assert "3.52" in r["answer"] and r["model_requests"] == 1
            print("本地提议", json.dumps(r["model_trace"]["proposal"], ensure_ascii=False))


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--mode", choices=["tfidf", "hybrid"], default="tfidf")
    parser.add_argument("--qwen", action="store_true")
    parser.add_argument("--out", type=Path)
    options = parser.parse_args()
    with TemporaryDirectory() as directory:
        engine = database("sqlite:///" + (Path(directory) / "sample.db").as_posix())
        try:
            run(engine, options.mode, options.qwen, options.out)
        finally:
            engine.dispose()
