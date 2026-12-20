"""同一批记录的未完成发布、重试、人工更正和撤销。人工决定是脚本模拟。"""

import csv
import io
import json
import sys
import tempfile
from pathlib import Path

from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient
from special import SOURCE
from sqlalchemy import select

from feedback_lens import quality, records
from feedback_lens import semantics as sem
from feedback_lens.analytics.ratings import AnalysisScope, read
from feedback_lens.api import create_app
from feedback_lens.ingest.service import confirm
from feedback_lens.storage.db import database
from feedback_lens.storage.schema import metadata, reviews


def replay(db):
    f = io.StringIO()
    writer = csv.writer(f)
    writer.writerow(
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
    texts = (
        ["播放失败", "视频卡住"]
        + ["课程讲得很清楚很棒"] * 5
        + ["看不懂", "不确定", "付款失败", "登录报错"]
    )
    for i, t in enumerate(texts):
        writer.writerow(
            ["learn", "replay", f"r{i}", "3.2", f"2026-11-05T15:{i:02}:00", "iOS", 5, "zh", t]
        )
    # 另用 11 条验证三列联动，5 条同文形成可审组
    sid = confirm(db, f.getvalue().encode(), source=SOURCE)
    with db.begin() as c:
        key = sem.start(c, sid, "rules")
        run = quality.run(c, sid)
        g = next(g for g in records.load(c, run).body["groups"] if g["suspect"])
        rid = c.scalar(select(reviews.c.id).where(reviews.c.external_id == "r0"))
    for _ in range(9):
        sem.step(db)
    token, _, _ = sem.claim(db)
    assert sem.finish(db, token, error="模拟超时")
    with db.begin() as c:
        v1 = sem.publish(c, key, True, True)
        s = AnalysisScope(snapshot_id=sid, stars=[5], release=v1, intent="投诉")
        frozen = quality.freeze(c, s, run)
        before = records.load(c, frozen).body
        sem.control(c, key, "retry")
    while sem.step(db):
        pass
    with db.begin() as c:
        v2 = sem.publish(c, key, False, True)
        records.decide(
            c,
            key,
            sid,
            0,
            "correction",
            [rid],
            [{"topic": "播放", "intent": "无体验", "quote": texts[0]}],
            "模拟人工否定，验证替换",
        )
        v3 = sem.publish(c, key, False, True)
        records.decide(c, run, sid, 0, "remove", g["members"], "排除", "模拟人工排除")
        after = quality.compare(c, s.model_copy(update={"release": v3}), run)
        records.decide(c, run, sid, 1, "cancel", g["members"], "撤销", "模拟改判")
        records.decide(c, key, sid, 1, "undo", [rid], "撤销", "模拟撤销")
        v4 = sem.publish(c, key, False, True)
        views = {
            v: {
                view: read(c, s.model_copy(update={"release": v, "view": view}))["semantic"]
                for view in ["prediction", "human", "merged"]
            }
            for v in [v1, v2, v3, v4]
        }
        assert [views[v]["merged"]["C"] for v in views] == [2, 4, 3, 4]
        assert [a["semantic"]["H"] for a in after["columns"].values()] == [11, 6, 6]
    client = TestClient(create_app(db))
    got = client.get(f"/analysis/record/{frozen}?sid={sid}").json()
    assert got["verified"] and got["body"] == before
    exported = client.get(f"/analysis/export/{frozen}?sid={sid}").json()
    return jsonable_encoder(
        {
            "simulated": True,
            "views": views,
            "before": before,
            "after": after,
            "exported": exported,
            "verified": got["verified"],
        }
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as t:
        db = database(f"sqlite:///{t}/replay.db")
        metadata.create_all(db)
        try:
            data = replay(db)
            with Path(sys.argv[1]).open("x") as out:
                json.dump(data, out, ensure_ascii=False, indent=1)
        finally:
            db.dispose()
