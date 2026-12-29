"""Check handoff 34 logs against the demo CSV, then audit the five-row fixture via HTTP."""

import csv
import json
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from feedback_lens.agent.plan import OfflinePlanner
from feedback_lens.api import create_app
from feedback_lens.ingest.service import confirm
from feedback_lens.storage.db import DATA, database
from feedback_lens.storage.schema import metadata


def read(name):
    with (DATA / name).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def audit(path):
    groups = json.loads(path.read_text(encoding="utf8"))
    paired = path.name == "paired.json"
    labels = {x["external_id"]: x["primary"] for x in read("labels-v1.csv")}
    low = [
        r
        for r in read("reviews.csv")
        if r["rating"] in {"1", "2"} and "2026-11-02" <= r["posted_at"][:10] <= "2026-11-08"
    ]
    login = Counter(r["version"] for r in low if labels[r["external_id"]] == "登录")
    assert login == {"3.1": 5, "3.2": 8}
    for i in (0, 1):
        first, follow, report = [t["run"] for t in groups[i]]
        ids = first["tool_results"]["context_details"]["members"]["登录"]
        assert len(ids) == login["3.2"]
        assert follow["tool_results"]["context_details"]["members"]["当前筛选"] == ids
        assert follow["tool_results"]["statistics"]["count"] == len(ids)
        assert report["source_run_id"] == follow["run_id"] == groups[i][-1]["state"]["completed_id"]
        assert report["source"]["scope"] == follow["tool_plan"]["scope"]
        assert report["source"]["scope"]["main_issue"] == "登录"
        assert all(ref["id"] in ids for ref in report["source"]["references"])
    follow = groups[0][1]["run"]
    b = follow["tool_results"]["retrieve_evidence"][0]
    refs = groups[0][2]["run"]["source"]["references"]
    assert b["count"] == 8 and not b.get("rows") and "未找到可确认的支持原文" in follow["answer"]
    actual = []
    for role, rows in b["evidence"].items():
        for row in rows:
            topics = {
                labels[r["external_id"]]
                for r in low
                if r["version"] == "3.2" and r["text"] == row["text"]
            }
            assert topics == {"登录"} and set(row["member_ids"]) <= set(
                groups[0][0]["run"]["tool_results"]["context_details"]["members"]["登录"]
            )
            actual.append({"id": row["id"], "role": role, "scope_key": b["scope_key"]})
    assert actual == refs
    pair = groups[4 if paired else 8][-1]["run"]["tool_results"]["retrieve_evidence"]
    assert [b["count"] for b in pair] == [5, 8]
    for i in [2, 3, 5, 6] if paired else [4, 5]:
        for turn in groups[i][1:]:
            assert turn["run"]["status"] == "needs_input" and not turn["run"]["tools"]
            assert not turn["state"]["completed_id"] and "source_run_id" not in turn["run"]
    print(path.name, len(groups), sum(map(len, groups)), login, refs)
    print(
        Counter(
            t["run"]["model_trace"]["decision"]
            for g in groups
            for t in g
            if t["run"].get("model_requests")
        )
    )


def detail(db):
    metadata.create_all(db)
    lines = ["app,channel,external_id,version,posted_at,platform,rating,language,text"]
    for j, star in enumerate([2, 4, 5, "", ""]):
        lines.append(f"cx,cy,m{j},3.2,2026-11-04,Android,{star},zh,独立记录{j}")
    snap = confirm(db, "\n".join(lines).encode())
    client = TestClient(create_app(db, OfflinePlanner()))
    sid = client.post("/sessions").json()["session_id"]
    request = {
        "contract": "a7.3",
        "question": "均分，再给我五星占比",
        "analysis": {"snapshot_id": snap, "mode": "single", "versions": ["3.2"]},
    }
    run = client.post(f"/sessions/{sid}/runs", json=request).json()
    print(run["answer"])
    assert "11/3" in run["answer"] and "1/3" in run["answer"]
    pages = {}
    for key, ids in run["tool_results"]["context_details"]["members"].items():
        page = client.get(
            f"/sessions/{sid}/runs/{run['run_id']}/members",
            params={"scope_key": run["tool_plan"]["scope_key"], "key": key},
        ).json()
        assert [r["id"] for r in page["rows"]] == ids
        pages[key] = page
        print(key, page["count"], [r["rating"] for r in page["rows"]])
    assert sorted(x["rating"] for x in pages["3.2 mean"]["rows"]) == [2, 4, 5]
    assert pages["3.2 share"]["count"] == 1 and pages["3.2 share_denominator"]["count"] == 3
    assert pages["3.2 原始全部"]["count"] == 5
    return {"request": request, "run": run, "members": pages}


if __name__ == "__main__":
    out = Path(sys.argv[1])
    for name in ("independent.json", "paired.json"):
        audit(out / name)
    with TemporaryDirectory() as tmp:
        engine = database(f"sqlite:///{Path(tmp) / 'audit.db'}")
        try:
            (out / "detail.json").write_text(
                json.dumps(detail(engine), ensure_ascii=False, indent=1), encoding="utf8"
            )
        finally:
            engine.dispose()
