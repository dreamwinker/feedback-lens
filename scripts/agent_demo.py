"""同一条验收对话，使用本地合成数据。记录每一轮，失败也写入结果。"""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from feedback_lens.agent.model import LocalPlanner, OfflinePlanner
from feedback_lens.api import create_app
from feedback_lens.seed import seed
from feedback_lens.storage.db import ROOT, database
from feedback_lens.storage.schema import metadata

CASES = [
    ("新版差评是不是更多了", lambda r: r["status"] == "needs_input" and bool(r.get("choices"))),
    (
        "确认主样本同周两版",
        lambda r: r["metrics"]["delta"] == 8 and r["plan"]["end_exclusive"] == "2026-11-09",
    ),
    (
        "主要集中在哪",
        lambda r: (
            r["metrics"]["summary"]["change"] == 7 and r["tools"][-1]["name"] == "explain_delta"
        ),
    ),
    (
        "只看 Android",
        lambda r: r["metrics"]["delta"] == 8.69 and r["scope"]["platform"] == "Android",
    ),
    (
        "只看 3.2 的卡顿原文",
        lambda r: (
            r["evidence"]["total"] == 15
            and all(
                t["platform"] == "Android" and t["version"] == "3.2" for t in r["evidence"]["rows"]
            )
        ),
    ),
    (
        "就是播放器改版造成的吗",
        lambda r: "无法确认" in r["answer"] and "播放失败日志" in r["answer"],
    ),
    ("比较 3.1 和 9.9 的差评", lambda r: r["status"] == "needs_input" and "3.2" in r["answer"]),
    (
        "比较 2026-12-01 至 2026-12-07 的低分率",
        lambda r: r["status"] == "insufficient_data" and r["metrics"]["delta"] is None,
    ),
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--out", type=Path, default=ROOT / "work/agent.json")
    args = parser.parse_args()
    args.out.parent.mkdir(exist_ok=True, parents=True)
    planner = LocalPlanner() if args.local else OfflinePlanner()
    records = []
    with TemporaryDirectory(dir=args.out.parent) as folder:
        db = database(f"sqlite:///{folder}/test.db")
        seed_info = None
        try:
            metadata.create_all(db)
            seed_info = seed(db)["reviews"]
            with TestClient(create_app(db, planner)) as client:
                sid = client.post("/sessions").json()["session_id"]
                for q, check in CASES:
                    r = client.post(f"/sessions/{sid}/runs", json={"question": q}).json()
                    try:
                        passed = bool(check(r))
                    except (KeyError, IndexError, TypeError):
                        passed = False
                    records.append({"passed": passed, "run": r})
                    print(passed, q, r.get("proposal"), r.get("answer"))
        finally:
            db.dispose()
    result = {
        "model": planner.name,
        "fixture": seed_info,
        "requests": sum(x["run"].get("model_requests", 0) for x in records),
        "passed": sum(x["passed"] for x in records),
        "total": len(CASES),
        "records": records,
    }
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if result["passed"] != len(CASES):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
