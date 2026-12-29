"""Four public dialogues. Every turn goes through HTTP with one session per group."""

import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from feedback_lens import semantics
from feedback_lens.agent.model import LocalPlanner
from feedback_lens.agent.plan import OfflinePlanner
from feedback_lens.api import create_app
from feedback_lens.ingest.service import confirm
from feedback_lens.storage import schema
from feedback_lens.storage.db import DATA, database


def writes(db):
    with db.connect() as c:
        return {
            name: c.scalar(select(func.count()).select_from(getattr(schema, name)))
            for name in (
                "report_tasks",
                "jobs",
                "reports",
                "report_evidence",
                "drafts",
                "tickets",
                "decisions",
                "runs",
            )
        }


GROUPS = [
    ["什么类型的差评最多了？", "是新版才出现的吗？", "水军刷屏的概率大吗？"],
    ["新版本有哪些好评？", "五星里也有人投诉吗？", "他们在吐槽什么？"],
    ["版本更新整体评价如何？", "只看安卓呢？", "暂排这些疑似评论后还成立吗？"],
    ["什么类型的差评最多了？", "是新版才出现的吗？", "这个问题是不是更新导致的？", "帮我出报告"],
    ["这个问题是不是更新导致的？", "帮我出报告"],
    ["查双版低分", "再按点赞数排", "帮我出报告", "重新查双版低分", "再出报告"],
]


def exercise(db, planner, scope, release):
    client = TestClient(create_app(db, planner))
    records = []
    for i, questions in enumerate(GROUPS):
        sid = client.post("/sessions").json()["session_id"]
        group = []
        for j, q in enumerate(questions):
            request = {"contract": "a7.3", "question": q}
            if not j:
                request["analysis"] = {**scope, "release": release} if i == 1 else scope
            before = writes(db)
            r = client.post(f"/sessions/{sid}/runs", json=request)
            r.raise_for_status()
            run = r.json()
            state = client.get(f"/sessions/{sid}/context").json()
            delta = {name: n - before[name] for name, n in writes(db).items()}
            assert delta["runs"] == int("报告" not in q)
            assert not any(v for k, v in delta.items() if k != "runs")
            group.append({"request": request, "run": run, "state": state, "writes": delta})
            print(i + 1, j + 1, run["status"], run["answer"][:150], flush=True)
        records.append(group)
    return records


def check(records):
    a, b, c, d, e, f = [[x["run"] for x in group] for group in records]
    assert all(x["status"] == "completed" for x in a + b + c + d[:-1])
    assert "36/74" in a[0]["answer"] and all(
        t in a[1]["answer"] for t in ("6/200", "30/300", "+7", "旧版已有")
    )
    assert "不能估算" in a[2]["answer"] and a[2]["tool_results"]["statistics"]["count"] == 36
    assert "157/300" in b[0]["answer"] and "32 条" in b[0]["answer"]
    published = [x["tool_results"]["context_details"]["published"] for x in b[1:]]
    assert published[0] == published[1] and published[0]["summary"]["H"] == 85
    assert "20/200" in c[0]["answer"] and "7/103" in c[1]["answer"] and "24/155" in c[1]["answer"]
    assert c[2]["tool_plan"]["scope"]["platform"] == "Android" and "交集为空" in c[2]["answer"]
    assert "仍待" in d[2]["answer"] and d[3]["source_run_id"] == d[2]["run_id"]
    assert "因果未证" in d[3]["answer"] and "尚未生成正式报告" in d[3]["answer"]
    assert d[3]["source"]["scope"] == d[2]["tool_plan"]["scope"]
    assert {r["role"] for r in d[3]["source"]["references"]} >= {"support", "counter"}
    assert all(x["status"] == "needs_input" and not x["tools"] for x in e + f[1:3])
    assert f[4]["source_run_id"] == f[3]["run_id"] != f[0]["run_id"]


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory() as tmp:
        db = database(f"sqlite:///{Path(tmp) / 'a73.db'}")
        try:
            schema.metadata.create_all(db)
            sid = confirm(db, (DATA / "reviews.csv").read_bytes())
            scope = {
                "snapshot_id": sid,
                "mode": "pair",
                "versions": ["3.1", "3.2"],
                "start": "2026-11-02",
                "end": "2026-11-08",
            }
            with db.begin() as c:
                job = semantics.start(c, sid, "rules")
            while semantics.step(db):
                pass
            with db.begin() as c:
                release = semantics.publish(c, job, include_candidates=True)
            for name, planner in [("rules", OfflinePlanner()), ("qwen", LocalPlanner())]:
                if name == "qwen" and "--local" not in sys.argv:
                    continue
                data = exercise(db, planner, scope, release)
                (out / f"{name}.json").write_text(
                    json.dumps(data, ensure_ascii=False, indent=1), encoding="utf8"
                )
                check(data)
        finally:
            db.dispose()
