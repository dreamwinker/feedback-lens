import pytest
from sqlalchemy import func, select

from feedback_lens.ingest.service import confirm
from feedback_lens.storage.db import DATA
from feedback_lens.storage.schema import items, origins, reviews, snapshots
from scripts.a6_audit import audit


def test_origin(engine):
    data = (DATA / "reviews.csv").read_bytes().splitlines()
    first = b"\n".join(data[:3])
    a = confirm(engine, first, source={"name": "demo", "precision": "date"})
    b = confirm(engine, b"\n".join([data[0], data[3]]), source={"name": "demo"})
    for _ in range(2):
        assert confirm(engine, first, source={"name": "demo", "precision": "date"}) == a
    with engine.connect() as c:
        assert c.scalar(select(func.count()).select_from(snapshots)) == 2
        assert sorted(
            r["precision"]
            for r in c.scalars(
                select(origins.c.manifest)
                .join(reviews, reviews.c.batch_id == origins.c.batch_id)
                .join(items, items.c.revision_id == reviews.c.id)
                .where(items.c.snapshot_id == b)
            )
        ) == ["date", "date", "unknown"]
    with pytest.raises(ValueError):
        confirm(engine, first, source={"name": "other"})
    with pytest.raises(ValueError):
        confirm(engine, first, source={"complete": True, "sampled": True})


def test_audit():
    rows = [{"text": f"联系 1390000{i:04}", "rating": "", "posted_at": ""} for i in range(1010)]
    r = audit(rows)
    assert audit(rows) == r and r["before"] == 1000 and r["after"] == 1 and r["offline"] == 1000


from fastapi.testclient import TestClient

from feedback_lens.api import create_app
from feedback_lens.storage.schema import jobs, report_evidence, report_tasks, reports

PAIR = {"mode": "pair", "versions": ["3.1", "3.2"], "start": "2026-11-02", "end": "2026-11-08"}


def test_ratings(engine, demo):
    c = TestClient(create_app(engine))
    s = dict(snapshot_id=demo, **PAIR)
    d = c.post("/ratings", json=s).json()
    assert d["delta"] == 8 and [g["high"] for g in d["groups"]] == [120, 157]
    rev = c.post("/ratings", json={**s, "versions": s["versions"][::-1]}).json()
    assert rev["delta"] == -8 and rev["hash"] != d["hash"]
    for mode, versions in [("all", []), ("single", ["3.2"]), ("pair", s["versions"])]:
        body = {**s, "mode": mode, "versions": versions}
        sid = c.post("/sessions").json()["session_id"]
        url = f"/sessions/{sid}/runs"
        for q in ["只看五星", "只看好评", "只看中评", "只看1星差评", "查看星级分布", "不看五星"]:
            r = c.post(url, json={"analysis": body, "question": q}).json()
            assert r["status"] == ("needs_input" if "不看" in q else "completed"), r
            assert c.get("/runs/" + r["run_id"]).json() == r
            for suffix in ["", "/tasks"]:
                assert c.post("/reports" + suffix, json={"run_id": r["run_id"]}).status_code == 400
    with engine.connect() as conn:
        for table in [report_tasks, reports, report_evidence, jobs]:
            assert not conn.scalar(select(func.count()).select_from(table))


from datetime import timedelta

from sqlalchemy import update

from feedback_lens import semantics as sem
from feedback_lens.analytics.ratings import AnalysisScope, read
from feedback_lens.language import decision, rules
from feedback_lens.records import decide, load, now
from feedback_lens.storage.schema import tasks


def small(engine, texts):
    rows = ["app,channel,external_id,version,posted_at,platform,rating,language,text"]
    for i, t in enumerate(texts):
        rows.append(f"a,b,row{i},3.2,2026-11-05T15:{i:02}:00,iOS,5,zh,{t}")
    return confirm(engine, "\n".join(rows).encode())


def test_lease(engine):
    sid = small(engine, ["课程没开通"])
    with engine.begin() as c:
        key = sem.start(c, sid, "rules")
    a, t, _ = sem.claim(engine)
    with engine.begin() as c:
        c.execute(update(tasks).values(until=now() - timedelta(seconds=1)))
    b, _, _ = sem.claim(engine)
    assert not sem.finish(engine, a, rules(t))
    with engine.begin() as c:
        sem.control(c, key, "cancel")
    assert not sem.finish(engine, b, rules(t))
    with engine.begin() as c:
        sem.control(c, key, "retry")
    token, _, _ = sem.claim(engine)
    assert sem.finish(engine, token, error="timeout")
    with engine.begin() as c:
        assert sem.control(c, key, "retry") == 0
        assert c.scalar(select(tasks.c.errors)) == ["租约到期", "timeout"]


def test_views(engine):
    texts = ["播放失败", "视频卡住"] + ["课程很棒"] * 4 + ["看不懂"] * 2 + ["登录报错"] * 2
    sid = small(engine, texts)
    with engine.begin() as c:
        key = sem.start(c, sid, "rules")
    for _ in range(8):
        assert sem.step(engine)
    token, _, _ = sem.claim(engine)
    sem.finish(engine, token, error="timeout")
    with engine.begin() as c:
        v1 = sem.publish(c, key, True)
        s = AnalysisScope(snapshot_id=sid, release=v1, stars=[5], intent="投诉", view="prediction")
        d = read(c, s)
        m = d["semantic"]
        assert [m[k] for k in ("H", "D", "C", "done", "failed", "pending", "unknown")] == [
            10,
            6,
            2,
            8,
            1,
            1,
            4,
        ]
        sem.control(c, key, "retry")
    while sem.step(engine):
        pass
    with engine.begin() as c:
        v2 = sem.publish(c, key)
        assert read(c, s.model_copy(update={"release": v2}))["semantic"]["C"] == 4
        rid = c.scalar(select(tasks.c.revision_id).order_by(tasks.c.revision_id))
        decide(
            c,
            key,
            sid,
            0,
            "abc",
            [rid],
            [{"quote": texts[0], "topic": "播放", "intent": "无体验"}],
            "复核",
        )
        v3 = sem.publish(c, key)
        for view in ["human", "merged"]:
            m = read(c, s.model_copy(update={"release": v3, "view": view}))["semantic"]
            assert (m["D"], m["C"]) == (1, 0)
        decide(c, key, sid, 1, "def", [rid], "撤销", "误操作")
        assert read(c, s) == d and load(c, v3).body["data"][str(rid)]["human"]


def test_opinions():
    doc = rules("课程讲得好，但是倍速播放会卡。")
    assert decision(doc, "播放") and not decision(doc, "课程") and decision(doc, "课程", "表扬")
    doc = rules("登录失败，付款失败，通知不确定。")
    assert decision(doc) and decision(doc, "付费") and decision(doc, "通知") is None


from evals.a6.special import extra, seed
from feedback_lens.ingest.parse import parse


def test_special(engine):
    assert parse(extra()).counts["隔离"] == 1
    sid = seed(engine)
    with engine.begin() as c:
        s = AnalysisScope(snapshot_id=sid, **PAIR)
        d = read(c, s, size=600)
        assert d["groups"][1]["bins"] == [1, 49, 21, 89, 73, 86]
        rows = {r["external_id"]: r for r in d["rows"] if r["external_id"].startswith("spec")}
        assert len(rows) == 19
        docs = {k: rules(r["text"]) for k, r in rows.items()}
        for k, doc in docs.items():
            for op in doc["opinions"]:
                assert rows[k]["text"][op["start"] : op["end"]] == op["quote"]
        assert decision(docs["spec-00"], "稳定性")
        assert decision(docs["spec-01"], "播放", "表扬") and not decision(docs["spec-01"], "播放")
        assert decision(docs["spec-02"]) is None and decision(docs["spec-03"], "付费")
        assert "引流" in docs["spec-04"]["flags"] and decision(docs["spec-05"], "登录")
        assert decision(docs["spec-06"], "播放") and decision(docs["spec-06"], "课程", "表扬")
        assert "符号" in docs["spec-07"]["flags"] and decision(docs["spec-09"], "下载")
        assert all(decision(docs[f"spec-{i}"], "播放") for i in range(10, 20))
        for exclude, expected in [
            ([], [319, 318, 70, 159, 86, 1080, 12.01]),
            ([0], [318, 317, 70, 158, 85, 1075, 12.08]),
            ([9], [318, 318, 70, 159, 86, 1080, 12.01]),
            (range(10, 20), [309, 308, 60, 159, 86, 1070, 9.48]),
            ([i for i in range(20) if i != 8], [300, 300, 54, 157, 85, 1055, 8]),
        ]:
            result = read(c, s, excluded=[rows[f"spec-{i:02}"]["id"] for i in exclude])
            g = result["groups"][1]
            assert [
                g["total"],
                g["rated"],
                g["low"],
                g["high"],
                g["bins"][5],
                g["score"],
                result["delta"],
            ] == expected


from datetime import datetime

from evals.a6.special import SOURCE
from feedback_lens.quality import compare, detect, freeze, run


def grouped(stars, text="更新以后一直无法进入课程", source=SOURCE):
    return [
        {
            "id": i,
            "text": text,
            "posted_at": datetime(2026, 11, 5, 15),
            "rating": n,
            "platform": "iOS",
            "version": "3.2",
            "manifest": source,
        }
        for i, n in enumerate(stars)
    ]


def test_complete():
    a = detect(grouped([5] * 4 + [3]))[0]
    assert a["S"] and a["extreme"] == 4 and a["rated"] == 5
    b = detect(grouped([5] * 5 + [1] * 5))[0]
    assert not b["S"] and b["B"] is None and not b["suspect"]
    assert not detect(grouped([5] * 6, "登录报错 E42"))[0]["suspect"]
    assert not detect(grouped([5] * 6, source={}))[0]["suspect"]
    assert detect(grouped([5] * 4 + [None]))[0]["S"] is None
    full = dict(SOURCE, start="2026-09-01T00:00:00")
    rows = grouped([3] * 6, source=full)
    rows[-1]["posted_at"] -= timedelta(minutes=1)
    assert detect(rows)[0]["B"] is None
    for i in range(1, 5):
        rows.append(dict(rows[0], id=20 + i, posted_at=rows[0]["posted_at"] - timedelta(weeks=i)))
    assert any(g["B"] and g["suspect"] for g in detect(rows))


def test_actions(engine):
    sid = seed(engine)
    s = AnalysisScope(snapshot_id=sid, **PAIR)
    with engine.begin() as c:
        key = run(c, sid)
        group = max(
            (g for g in load(c, key).body["groups"] if g["suspect"]),
            key=lambda g: len(g["members"]),
        )
        ids = group["members"]
        assert len(ids) == 10
        assert decide(c, key, sid, 0, "x", ids + ids, "排除", "复核") == 1
        assert decide(c, key, sid, 0, "x", ids, "排除", "复核") == 1
        with pytest.raises(ValueError):
            decide(c, key, sid, 0, "y", ids, "暂缓", "冲突")
        with pytest.raises(ValueError):
            decide(c, key, sid + 1, 1, "y", ids, "保留", "越界")
        old = freeze(c, s, key)
        assert load(c, old).body["columns"]["human"]["delta"] == 9.48
        decide(c, key, sid, 1, "z", ids, "撤销", "改判")
        assert compare(c, s, key)["columns"]["human"]["delta"] == 12.01
        assert load(c, old).body["columns"]["human"]["delta"] == 9.48
    client = TestClient(create_app(engine))
    assert client.get(f"/analysis/record/{old}?sid={sid}").json()["verified"]


def test_projection(engine):
    from evals.a6.special import BASE

    data = BASE.decode().splitlines()
    for j, stars in enumerate([[5] * 4 + [3], [5] * 5 + [1] * 5]):
        content = [data[0]] + [
            f"t,c{j},row{i},1,2026-11-05T15:00:00,iOS,{star},zh,上课时一直转圈无法播放"
            for i, star in enumerate(stars)
        ]
        sid = confirm(engine, "\n".join(content).encode(), source=SOURCE)
        with engine.begin() as c:
            key = run(c, sid)
        client = TestClient(create_app(engine))
        d = client.post("/analysis/compare/" + key, json={"snapshot_id": sid, "stars": [5]}).json()
        g = d["groups"][0]
        assert (g["extreme"], g["rated"], len(g["matching"]), g["suspect"]) == [
            (4, 5, 4, True),
            (5, 10, 5, False),
        ][j]


def test_compete(engine):
    from concurrent.futures import ThreadPoolExecutor

    sid = seed(engine)
    c = TestClient(create_app(engine))
    headers = {"X-Lens-Confirm": "1"}
    body = {"scope": {"snapshot_id": sid}}
    key = c.post("/analysis/command/detect", headers=headers, json=body).json()
    ids = c.get("/analysis/record/" + key, params={"sid": sid}).json()["body"]["groups"][0][
        "members"
    ]

    def do(k, seq):
        return c.post(
            "/analysis/command/decide",
            headers=headers,
            json=dict(body, owner=key, ids=ids, decision="保留", seq=seq, reason="复核", key=k),
        ).status_code

    with ThreadPoolExecutor(10) as ex:
        assert list(ex.map(lambda _: do("once", 0), range(10))) == [200] * 10
        assert sorted(ex.map(lambda i: do(str(i), 1), [1, 2])) == [200, 400]


def test_no_versions(engine):
    raw = (DATA / "reviews.csv").read_text().splitlines()
    import csv
    import io

    f = io.StringIO()
    writer = csv.writer(f)
    writer.writerow(raw[0].split(","))
    for i in range(43):
        writer.writerow(["u", "p", i, "", "2026-11-05", "iOS", "", "zh", "闪退"])
    sid = confirm(engine, f.getvalue().encode())
    client = TestClient(create_app(engine))
    all_ids = []
    for page in range(1, 4):
        d = client.post(f"/ratings?page={page}", json={"snapshot_id": sid, "stars": [0]}).json()
        assert d["groups"][0]["mean"] is None and d["count"] == 43 and d["delta"] is None
        all_ids.extend(r["id"] for r in d["rows"])
    assert len(set(all_ids)) == 43
    assert (
        client.post(
            "/ratings", json={"snapshot_id": sid, "mode": "pair", "versions": ["a", "b"]}
        ).status_code
        == 400
    )


def test_csv_matrix(engine, demo):
    import csv
    from datetime import date

    rows = list(csv.DictReader((DATA / "reviews.csv").open(encoding="utf8")))
    with engine.connect() as c:
        for v in [None, "3.1", "3.2"]:
            for platform in ["", "iOS", "Android"]:
                for start in ["2026-11-02", "2026-11-05"]:
                    s = AnalysisScope(
                        snapshot_id=demo,
                        start=date.fromisoformat(start),
                        platform=platform,
                        versions=[v] if v else [],
                        mode="single" if v else "all",
                    )
                    allowed = [
                        r
                        for r in rows
                        if (not v or r["version"] == v)
                        and (not platform or r["platform"] == platform)
                        and r["posted_at"][:10] >= start
                    ]
                    d = read(c, s)
                    assert d["groups"][0]["bins"] == [
                        sum(int(r["rating"]) == i for r in allowed) for i in range(6)
                    ]
                    for stars in [[1], [2], [3], [4], [5], [1, 2], [4, 5], [0]]:
                        matches = {
                            r["external_id"]: r["text"]
                            for r in allowed
                            if int(r["rating"]) in stars
                        }
                        found = read(c, s.model_copy(update={"stars": stars}), size=600)
                        assert len(matches) == found["count"]
                        assert {r["external_id"]: r["text"] for r in found["rows"]} == matches


def test_merged(engine):
    sid = small(
        engine, ["播放失败", "视频卡住"] + ["课程很棒"] * 4 + ["看不懂"] * 2 + ["登录报错"] * 2
    )
    with engine.begin() as c:
        key = sem.start(c, sid, "rules")
    for _ in range(8):
        sem.step(engine)
    token, _, _ = sem.claim(engine)
    sem.finish(engine, token, error="timeout")
    with engine.begin() as c:
        rid = c.scalar(select(tasks.c.revision_id).order_by(tasks.c.revision_id))
        decide(
            c,
            key,
            sid,
            0,
            "human",
            [rid],
            [{"quote": "播放失败", "topic": "播放", "intent": "无体验"}],
            "人工否定",
        )
        release = sem.publish(c, key, True, True)
        for view, D, C in [("prediction", 6, 2), ("human", 1, 0), ("merged", 6, 1)]:
            r = read(c, AnalysisScope(snapshot_id=sid, release=release, view=view, intent="投诉"))
            assert (r["semantic"]["H"], r["semantic"]["D"], r["semantic"]["C"], r["count"]) == (
                10,
                D,
                C,
                C,
            )


def test_time_precision_and_token(engine):
    import json

    c = TestClient(create_app(engine))
    file = b"app,channel,external_id,version,posted_at,platform,rating,language,text\na,b,id,v,2026-11-05,iOS,1,en,test"
    data = {"source": json.dumps(SOURCE)}
    response = c.post("/imports/preview", files={"file": file}, data=data)
    assert response.status_code == 400
    file = file.replace(b"2026-11-05", b"2026-11-05T00:00:00")
    token = c.post("/imports/preview", files={"file": file}, data=data).json()["token"]
    url = "/imports/" + token + "/confirm"
    headers = {"X-Lens-Confirm": "1"}
    assert c.post(url, files={"file": file}, headers=headers).status_code == 409
    assert c.post(url, files={"file": file}, headers=headers, data=data).status_code == 200


def test_transitions(engine, demo):
    c = TestClient(create_app(engine))
    sid = c.post("/sessions").json()["session_id"]
    url = f"/sessions/{sid}/runs"
    pair = {
        "snapshot_id": demo,
        "start": PAIR["start"],
        "end": PAIR["end"],
        "base": "3.1",
        "target": "3.2",
    }
    first = c.post(url, json={"confirmed": pair, "question": "低分率是多少"}).json()
    assert first["metrics"]["delta"] == 8
    for q in ["不要五星", "查看星级分布", "只看中评", "只看好评", "给我几条好评原文"]:
        r = c.post(url, json={"question": q}).json()
        assert r["status"] == ("needs_input" if "不要" in q else "completed")
        assert not r.get("metrics") and not r.get("evidence")
        for suffix in ["", "/tasks"]:
            assert c.post("/reports" + suffix, json={"run_id": r["run_id"]}).status_code == 400
    last = c.post(url, json={"question": "低分率呢"}).json()
    assert last["metrics"]["delta"] == 8
    assert c.post("/reports", json={"run_id": last["run_id"]}).status_code == 200
    assert c.post("/reports", json={"run_id": r["run_id"]}).status_code == 400
    assert c.post("/reports", json={"run_id": first["run_id"]}).status_code == 200
