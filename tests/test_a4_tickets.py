import pytest
from fastapi.testclient import TestClient

from feedback_lens.agent.plan import OfflinePlanner
from feedback_lens.api import create_app

OK = {"X-Lens-Confirm": "1"}


@pytest.fixture
def case(engine, demo):
    scope = {
        "snapshot_id": demo,
        "base": "3.1",
        "target": "3.2",
        "start": "2026-11-02",
        "end": "2026-11-08",
        "platform": "",
        "label_version": "fixed-v1",
    }
    with TestClient(create_app(engine, OfflinePlanner())) as c:
        yield c, scope


@pytest.mark.parametrize("issue", ["核对 demo@example.org", "核对 13800000000"])
def test_contact(case, issue):
    c, s = case
    run = c.post("/topics/discover", json=s).json()

    def publish(name):
        return c.post(
            f"/topics/analysis/{run['id']}/review",
            headers=OK,
            json={
                "confirmed": True,
                "decision": "published",
                "edits": [{"revision": run["rows"][0]["id"], "issue": name}],
            },
        )

    bad = publish(issue)
    if bad.status_code == 200:
        r = c.post("/reports", json={"scope": dict(s, label_version=run["id"])}).json()
        assert issue not in r["markdown"]
    assert bad.status_code == 400 and "联系方式" in bad.text and issue not in bad.text
    for url in ["/topics/search", "/evidence"]:
        res = c.post(url, json=s, params={"issue": issue, "q": "播放", "save": True})
        assert res.status_code == 400 and issue not in res.text
    assert publish("进度异常").status_code == 200
    assert (
        "进度异常"
        in c.post("/reports", json={"scope": dict(s, label_version=run["id"])}).json()["markdown"]
    )


def make_report(c, s):
    sources = []
    for url in ["/topics/search", "/evidence"]:
        page = c.post(
            url,
            json=s,
            params={
                "version": "3.2",
                "issue": "播放卡顿",
                "q": "播放卡顿",
                "mode": "keyword",
                "save": True,
            },
        ).json()
        sources.append(
            {"search_id": page["search_id"], "revisions": [q["id"] for q in page["rows"]]}
        )
    result = c.post("/reports", json={"scope": s, "sources": sources})
    assert result.status_code == 200, result.text
    return result.json()


def draft(c, r, issue="播放卡顿"):
    result = c.post(f"/reports/{r['id']}/drafts", json={"issue": issue})
    assert result.status_code == 200, result.text
    return result.json()


def test_edit(case):
    c, s = case
    r = make_report(c, s)
    d = draft(c, r)
    ids = {q["id"] for q in r["citations"]}
    assert d["revision_count"] == len(ids) < len(d["citations"])
    assert d["statistics"]["counts"] == [6, 30]
    assert len({q["text"] for q in d["citations"]}) < len(ids)
    assert not d["similar"]
    url = "/drafts/" + d["id"]
    body = dict(d["content"], version=1, title="手动修改", revisions=[min(ids)])
    for change in [
        {"revisions": [999999]},
        {"title": "demo@example.org"},
        {"hypothesis": "13800000000"},
        {"statistics": {}},
        {"title": "   "},
    ]:
        assert c.patch(url, json=body | change).status_code in (400, 422)
    assert c.patch(url, json=body).json()["version"] == 2
    assert c.patch(url, json=body).status_code == 409
    saved = c.get(url).json()
    assert saved["revision_count"] == 1 and saved["content"]["title"] == "手动修改"
    assert saved["statistics"] == d["statistics"]
    other = draft(c, r, "登录")
    assert c.patch("/drafts/" + other["id"], json=body).status_code == 400
    assert c.post(f"/reports/{r['id']}/drafts", json={"issue": "不存在"}).status_code == 400


def decision(d, key="one", action="approved", **kw):
    return {
        "operation_key": key,
        "decision": action,
        "version": d["version"],
        "confirmed": True,
        **kw,
    }


def submit(c, d, b):
    return c.post(f"/drafts/{d['id']}/decision", json=b, headers=OK)


def counts(engine):
    from sqlalchemy import func, select

    from feedback_lens.storage.schema import decisions, tickets

    with engine.connect() as conn:
        return tuple(conn.scalar(select(func.count()).select_from(t)) for t in [decisions, tickets])


def test_local_decision(case, engine):
    c, s = case
    r = make_report(c, s)
    d = draft(c, r)
    b = decision(d)
    assert c.post(f"/drafts/{d['id']}/decision", json=b).status_code == 422
    for bad in [
        dict(b, confirmed=False),
        dict(b, confirmed=1),
        dict(b, ticket_id="a" * 32),
        dict(b, decision="linked"),
    ]:
        assert submit(c, d, bad).status_code == 422
    assert counts(engine) == (0, 0)
    first = submit(c, d, b).json()
    for _ in range(10):
        assert submit(c, d, b).json() == first
    assert first["ticket_id"] and counts(engine) == (1, 1)
    assert submit(c, d, decision(d, "two")).status_code == 409
    assert submit(c, d, decision(d, action="rejected")).status_code == 409
    assert submit(c, d, dict(b, version=2)).status_code == 409
    other = draft(c, r)
    assert submit(c, other, b).status_code == 409
    assert other["similar"][0]["same_issue"] and other["similar"][0]["score"] is None
    url = "/drafts/" + other["id"]
    changed = c.patch(
        url, json=dict(other["content"], version=1, title="卡顿", phenomenon="网络抖动")
    ).json()
    assert changed["similar"][0]["same_issue"] and changed["similar"][0]["score"] is None
    assert submit(c, other, decision(other, "stale")).status_code == 409
    link = decision(changed, "link", "linked", ticket_id=first["ticket_id"])
    assert submit(c, other, dict(link, ticket_id="a" * 32)).status_code == 400
    receipt = submit(c, other, link).json()
    assert receipt["ticket_id"] == first["ticket_id"] and receipt["decision"] == "linked"
    assert submit(c, other, link).json() == receipt
    assert submit(c, other, dict(link, ticket_id="a" * 32)).status_code == 409
    reject = draft(c, r)
    assert submit(c, reject, decision(reject, "no", "rejected")).json()["decision"] == "rejected"
    assert submit(c, reject, decision(reject, "again")).status_code == 409
    assert counts(engine) == (3, 1)


def test_approval_rollback(case, engine):
    from sqlalchemy import event

    from feedback_lens.storage.schema import decisions

    c, s = case
    d = draft(c, make_report(c, s))

    def fail(conn, stmt, *args):
        if stmt.is_insert and stmt.table is decisions:
            raise RuntimeError("模拟回执写入后中断")

    event.listen(engine, "after_execute", fail)
    try:
        with pytest.raises(RuntimeError, match="模拟回执"):
            submit(c, d, decision(d))
    finally:
        event.remove(engine, "after_execute", fail)
    assert counts(engine) == (0, 0)
    assert c.get("/drafts/" + d["id"]).json() == d
    assert submit(c, d, decision(d)).status_code == 200
    assert counts(engine) == (1, 1)


@pytest.mark.parametrize("race", ["same", "different", "mixed", "cross", "edit", "edit-approve"])
def test_race(case, engine, race):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from sqlalchemy import event

    from feedback_lens.storage.schema import drafts

    c, s = case
    r = make_report(c, s)
    d = draft(c, r)
    other = draft(c, r) if race == "cross" else d
    if race == "mixed":
        seed = draft(c, r)
        target = submit(c, seed, decision(seed, "seed")).json()["ticket_id"]
    n = 10 if race in ("same", "different") else 3 if race == "mixed" else 2
    barrier = Barrier(n, timeout=25)
    connections = set()

    def wait(conn, stmt, *args):
        if stmt.is_update and stmt.table is drafts:
            connections.add(id(conn.connection.driver_connection))
            barrier.wait()

    def operation(i):
        if race == "edit" or (race == "edit-approve" and i == 0):
            return c.patch(
                "/drafts/" + d["id"], json=dict(d["content"], version=1, title=f"编辑{i}")
            )
        key = "same" if race in ("same", "cross") else f"key{i}"
        action = ["approved", "rejected", "linked"][i] if race == "mixed" else "approved"
        return submit(
            c,
            other if i else d,
            decision(d, key, action, ticket_id=target if action == "linked" else None),
        )

    event.listen(engine, "before_execute", wait)
    try:
        with ThreadPoolExecutor(n) as pool:
            results = list(pool.map(operation, range(n)))
    finally:
        event.remove(engine, "before_execute", wait)
    assert len(connections) == n
    codes = [res.status_code for res in results]
    assert codes.count(200) == (n if race == "same" else 1)
    assert set(codes) <= {200, 409}
    states = [c.get("/drafts/" + did).json() for did in sorted({d["id"], other["id"]})]
    receipts = [state["receipt"] for state in states if state["receipt"]]
    initial = int(race == "mixed")
    totals = counts(engine)
    print(
        race,
        "connections",
        len(connections),
        "HTTP",
        codes,
        "decisions/tickets",
        totals,
        "receipts",
        receipts,
    )
    assert totals == (
        initial + len(receipts),
        initial + sum(q["decision"] == "approved" for q in receipts),
    )
    if not receipts:
        assert race.startswith("edit") and states[0]["version"] == 2
    else:
        assert len(receipts) == 1
        for res in results:
            if res.status_code == 200:
                assert res.json() == receipts[0]


def test_other_app_and_unrelated(case, engine):
    from feedback_lens.ingest.service import confirm

    c, s = case
    r = make_report(c, s)
    d = draft(c, r)
    assert (
        c.patch(
            "/drafts/" + d["id"],
            json=dict(d["content"], version=1, title="视频播放", phenomenon="视频卡死"),
        ).status_code
        == 200
    )
    ticket = submit(c, d, dict(decision(d), version=2)).json()["ticket_id"]
    unrelated = draft(c, r, "登录")
    assert not unrelated["similar"]
    data = "app,channel,external_id,version,posted_at,platform,rating,language,text\nother,demo,a,3.1,2026-11-02,iOS,1,zh,未登录\nother,demo,b,3.2,2026-11-02,iOS,2,zh,视频卡死\n"
    sid = confirm(engine, data.encode())
    r2 = c.post("/reports", json={"scope": dict(s, snapshot_id=sid)}).json()
    other = draft(c, r2, "未分类")
    assert not other["similar"]
    other = revise(c, other, title="视频播放", phenomenon="视频卡死")
    assert not other["similar"]
    assert submit(c, other, decision(other, "cross", "linked", ticket_id=ticket)).status_code == 400
    assert counts(engine) == (1, 1)
    assert c.get("/drafts/" + other["id"]).json()["status"] == "pending"


def test_lab_and_statistics_only(case):
    c, s = case
    snap = c.post("/topics/demo", headers=OK).json()["snapshot_id"]
    report = c.post("/reports", json={"scope": dict(s, snapshot_id=snap)}).json()
    d = draft(c, report, "未分类")
    assert not d["citations"] and d["revision_count"] == 0
    assert any("仅含低分" in warning for warning in d["warnings"])
    assert any("仅有统计依据" in warning for warning in d["warnings"])
    assert "仅含低分" in c.get("/drafts/" + d["id"] + "/view").text


def test_default_matrix(case, engine):
    c, s = case
    r = make_report(c, s)
    issues = [row["issue"] for row in r["metrics"]["issues"]]
    assert len(issues) == 6
    tickets = {}
    for issue in ["播放卡顿", *(x for x in issues if x != "播放卡顿")]:
        d = draft(c, r, issue)
        result = submit(c, d, decision(d, d["id"]))
        assert result.status_code == 200
        tickets[issue] = result.json()["ticket_id"]
        if issue == "播放卡顿":
            for other in ["课程退款", "登录"]:
                assert not draft(c, r, other)["similar"]
    matrix = {}
    for issue in issues:
        d = draft(c, r, issue)
        hits = d["similar"]
        matrix[issue] = {h["issue"]: h["score"] for h in hits}
        assert [h["id"] for h in hits] == [tickets[issue]]
        assert hits[0]["same_issue"] and hits[0]["score"] is None
    print("Default matrix", matrix)
    assert counts(engine) == (6, 6)


def revise(c, d, **fields):
    response = c.patch(
        "/drafts/" + d["id"], json=dict(d["content"], version=d["version"], **fields)
    )
    assert response.status_code == 200
    return response.json()


def test_business_text(case, engine):
    c, s = case
    r = make_report(c, s)
    title = "断网后课程视频无法恢复播放"
    seed = revise(c, draft(c, r), title=title)
    ticket = submit(c, seed, decision(seed)).json()["ticket_id"]
    same = revise(c, draft(c, r), title="缓冲转圈", phenomenon="画面定格")
    hit = same["similar"][0]
    assert hit["same_issue"] and hit["score"] < 0.35
    other = revise(c, draft(c, r, "离线下载"), title="清理缓存后容量仍满")
    assert not other["similar"]
    other = revise(c, other, title=title)
    hit = other["similar"][0]
    assert not hit["same_issue"] and hit["score"] == 1 and hit["id"] == ticket
    other = revise(
        c, other, title="断网后课程视频无法继续播放", phenomenon="网络恢复后视频仍然暂停"
    )
    hit = other["similar"][0]
    assert 0.35 <= hit["score"] < 1 and not hit["same_issue"]
    print("Edited cross-topic", hit["score"])
    assert "跨主题文本相似" in c.get(f"/drafts/{other['id']}/view").text
    appended = draft(c, r, "登录")
    updated = revise(c, appended, phenomenon=appended["content"]["phenomenon"] + title)
    assert updated["similar"][0]["score"] == 1
    empty = revise(c, updated, phenomenon="……")
    assert empty["similar"] == []
    assert counts(engine) == (1, 1)
    assert other["status"] == "pending" and other["receipt"] is None


def test_manual_link_independent(case, engine):
    c, s = case
    r = make_report(c, s)
    seed = draft(c, r)
    target = submit(c, seed, decision(seed)).json()["ticket_id"]
    d = draft(c, r, "课程退款")
    assert not d["similar"]
    assert counts(engine) == (1, 1)
    res = submit(c, d, decision(d, "manual", "linked", ticket_id=target))
    assert res.json()["ticket_id"] == target and counts(engine) == (2, 1)
    page = c.get("/drafts/" + draft(c, r)["id"] + "/view").text
    assert "同主题" in page and "可比较" in page and "None" not in page


@pytest.mark.parametrize("left,right", [("", "。"), ("", ""), (" ？！", "… .！")])
def test_tail_matrix(case, engine, left, right):
    c, s = case
    report = make_report(c, s)
    topics = [i["issue"] for i in report["metrics"]["issues"]]

    def edited(topic, tail):
        d = draft(c, report, topic)
        raw = d["content"]["phenomenon"][:-1] + tail
        saved = revise(c, d, phenomenon=raw)
        assert c.get("/drafts/" + d["id"]).json()["content"]["phenomenon"] == raw
        return saved

    ids = {}
    for t in topics:
        d = edited(t, left)
        ids[t] = submit(c, d, decision(d, d["id"])).json()["ticket_id"]
    matrix = {t: {h["issue"]: h["score"] for h in edited(t, right)["similar"]} for t in topics}
    print("Tail", repr((left, right)), matrix)
    assert len(topics) == 6 and matrix == {t: {t: None} for t in topics}
    assert counts(engine) == (6, 6)


@pytest.mark.parametrize("stop", ["。", ""])
def test_tail_notes(case, stop):
    c, s = case
    r = make_report(c, s)
    d = draft(c, r)
    note = "横屏切回竖屏后课程画面停在第一帧"
    d = revise(c, d, phenomenon=d["content"]["phenomenon"][:-1] + stop + note)
    assert submit(c, d, decision(d)).status_code == 200
    other = draft(c, r, "课程退款")
    for title, expected in [
        (note, [1.0]),
        ("横屏切到竖屏后画面停在第一帧", [0.7172]),
        ("申请退款迟迟不到账", []),
        ("？！", []),
    ]:
        other = revise(c, other, title=title)
        assert [h["score"] for h in other["similar"]] == expected
