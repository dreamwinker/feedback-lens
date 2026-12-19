import pytest
from fastapi.testclient import TestClient

from feedback_lens.agent.plan import OfflinePlanner
from feedback_lens.api import create_app
from feedback_lens.ingest.service import confirm
from feedback_lens.storage.db import DATA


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


def report(c, scope, *sources):
    response = c.post("/reports", json={"scope": scope, "sources": sources})
    assert response.status_code == 200, response.text
    return response.json()


def test_numbers(case, engine):
    c, s = case
    r = report(c, s)
    m = r["metrics"]
    assert [(g["low"], g["rated"]) for g in m["groups"]] == [(20, 200), (54, 300)]
    assert m["summary"] == {"issue": "播放卡顿", "change": 7, "rest": 1} and m["delta"] == 8
    assert not r["citations"] and "未检索" in r["markdown"]
    short = report(c, dict(s, platform="Android", end="2026-11-04"))["metrics"]
    assert [(g["low"], g["rated"]) for g in short["groups"]] == [(2, 36), (9, 59)]
    assert short["delta"] == 9.70
    assert sum(i["delta"] for i in short["issues"]) == pytest.approx(9.69)
    zero = report(c, dict(s, start="2026-09-01", end="2026-09-02"))
    assert zero["metrics"]["delta"] is None and "不可计算" in zero["markdown"]
    for filename in ("mix", "volume"):
        sid = confirm(engine, (DATA / f"{filename}.csv").read_bytes())
        result = report(c, dict(s, snapshot_id=sid))
        if filename == "mix":
            assert "构成" in result["markdown"]
        else:
            assert result["metrics"]["delta"] == 0


def test_run_and_reference(case):
    c, s = case
    sid = c.post("/sessions").json()["session_id"]

    def ask(q):
        return c.post(f"/sessions/{sid}/runs", json={"question": q}).json()

    full = ask("确认主样本同周两版")
    ask("只看 Android")
    page = ask("只看 3.2 的卡顿原文")
    cause = ask("就是播放器改版造成的吗")
    ask("只看 iOS")
    ask("比较 2026-12-01 至 2026-12-07 的差评")
    empty = ask("给我几条卡顿原文")
    assert empty["status"] == "insufficient_data"
    limited = c.post("/reports", json={"run_id": empty["run_id"]})
    assert limited.status_code == 200, limited.text
    assert limited.json()["metrics"]["delta"] is None and not limited.json()["citations"]
    for turn in [full, page, cause]:
        r = c.post("/reports", json={"run_id": turn["run_id"]}).json()
        original = full if turn == full else page
        assert r["metrics"] == original["metrics"]
        assert r["scope"]["label_version"] == "fixed-v1"
        if turn == full:
            assert r["metrics"]["query_id"] != report(c, s)["metrics"]["query_id"]
        else:
            assert r["metrics"]["delta"] == 8.69
            assert r["sources"][0]["run_id"] == page["run_id"]
            ids = [q["id"] for q in page["evidence"]["rows"]]
            assert [q["id"] for q in r["citations"]] == (ids if turn == page else ids[:3])


def search(c, s, mode="keyword", version="3.2"):
    return c.post(
        "/topics/search",
        params={"version": version, "issue": "播放卡顿", "q": "播放卡顿", "mode": mode},
        json=s,
    ).json()


def pick(result):
    return {"search_id": result["search_id"], "revisions": [q["id"] for q in result["rows"]]}


def test_multi_and_empty(case):
    c, s = case
    a = search(c, s, version="3.1")
    b = search(c, s)
    empty = search(c, s, "tfidf")
    assert b["eligible"] == 30 and len(b["rows"]) == 5 and not empty["rows"]
    r = report(c, s, pick(empty))
    assert "没有可引用样例" in r["markdown"] and "30/300" in r["markdown"]
    assert not r["citations"]
    r = report(c, s, pick(a), pick(b))
    assert [q["id"] for q in r["citations"]] == pick(a)["revisions"] + pick(b)["revisions"]
    assert c.get(f"/reports/{r['id']}/markdown").content == r["markdown"].encode()
    assert c.get(f"/reports/{r['id']}/verify").json()["verified"]
    assert c.get(f"/reports/{r['id']}/evidence").json() == r["citations"]


def test_missing_and_invalid_inputs(case, engine):
    c, s = case
    result = search(c, s)
    sel = pick(result)
    original = dict(s)
    original.pop("label_version")
    for data in [
        {},
        {"scope": original},
        {"scope": s, "metrics": {"delta": 100}},
        {"scope": s, "sources": [dict(sel, text="伪造")]},
        {"scope": s, "sources": [sel, sel]},
        {"scope": s, "run_id": "f" * 32},
    ]:
        assert c.post("/reports", json=data).status_code in (400, 422)
    other = confirm(engine, (DATA / "volume.csv").read_bytes())
    for change in [
        {"snapshot_id": other},
        {"platform": "Android"},
        {"end": "2026-11-07"},
        {"base": "3.2", "target": "3.1"},
    ]:
        assert (
            c.post("/reports", json={"scope": dict(s, **change), "sources": [sel]}).status_code
            == 400
        )
    from sqlalchemy import select

    from feedback_lens.storage.schema import search_results

    with engine.connect() as conn:
        saved = conn.scalar(
            select(search_results.c.payload).where(search_results.c.id == sel["search_id"])
        )
        assert [row["id"] for row in saved["hits"]] == sel["revisions"]


def test_page_and_replacement(case):
    c, s = case

    def page(n, version="3.2", issue="播放卡顿"):
        return c.post(
            "/evidence",
            json=s,
            params={"version": version, "issue": issue, "page": n, "save": True},
        ).json()

    first = page(1)
    second = page(2)
    assert first["evidence_filter_id"] == second["evidence_filter_id"]
    assert first["search_id"] != second["search_id"]
    assert len(first["rows"]) == len(second["rows"]) == 10
    assert set(pick(first)["revisions"]).isdisjoint(pick(second)["revisions"])
    match = search(c, s)
    outside = next(x for x in first["rows"] if x["id"] not in pick(match)["revisions"])
    wrong_issue = next(x for x in page(1, issue="")["rows"] if x["main_issue"] != "播放卡顿")
    for key, wrong in [
        (first, second["rows"][0]),
        (first, page(1, "3.1")["rows"][0]),
        (first, wrong_issue),
        (match, outside),
        (match, {"id": 99999999}),
    ]:
        bad = {"search_id": key["search_id"], "revisions": [wrong["id"]]}
        res = c.post("/reports", json={"scope": s, "sources": [bad]})
        assert res.status_code == 400 and "实际返回" in res.text
    selected = pick(first)
    selected["revisions"].reverse()
    assert [q["id"] for q in report(c, s, selected)["citations"]] == pick(first)["revisions"]


def test_published_scope(case):
    c, s = case
    initial = report(c, s)
    selected = pick(search(c, s))
    for decision in ("rejected", "published"):
        analysis = c.post("/topics/discover", json=dict(s, platform="Android")).json()
        rid = analysis["id"]
        new = dict(s, label_version=rid)
        assert c.post("/reports", json={"scope": new}).status_code == 400
        changes = (
            [{"revision": analysis["rows"][0]["id"], "issue": "测试标签"}]
            if decision == "published"
            else []
        )
        res = c.post(
            f"/topics/analysis/{rid}/review",
            json={"decision": decision, "edits": changes, "confirmed": True},
            headers={"X-Lens-Confirm": "1"},
        )
        assert res.status_code == 200
        if decision == "rejected":
            assert c.post("/reports", json={"scope": new}).status_code == 400
    assert c.post("/reports", json={"scope": new, "sources": [selected]}).status_code == 400
    latest = report(c, new)
    assert latest["metrics"]["groups"] == initial["metrics"]["groups"]
    assert latest["metrics"]["delta"] == 8 and "测试标签" in latest["markdown"]
    assert c.get(f"/reports/{initial['id']}/verify").json()["verified"]
    assert c.get(f"/reports/{initial['id']}").json() == initial


def test_one_empty_denominator_and_redaction(case, engine):
    c, s = case
    sid = confirm(engine, (DATA / "edges.csv").read_bytes())
    scope = dict(s, snapshot_id=sid, end=s["start"])
    page = c.post("/evidence?save=true", json=scope).json()
    r = report(c, scope, pick(page))
    m = r["metrics"]
    assert m["groups"][0]["rated"] == 2 and m["groups"][1]["rated"] == 0
    assert m["unknown"] == m["groups"][1]["missing"] == 1
    assert m["delta"] is None and all(i["delta"] is None for i in m["issues"])
    assert "贡献不可计算" in r["markdown"]
    assert "13800000000" not in str(r) and "demo@example.org" not in str(r)


@pytest.mark.parametrize(
    "change", ["denominator", "contribution", "source", "text", "offset", "version", "issue"]
)
def test_tamper_during_generation(case, engine, change):
    from sqlalchemy import select, update

    from feedback_lens.reports.service import freeze, generate
    from feedback_lens.reports.sources import DiscoveryInput
    from feedback_lens.storage.schema import report_tasks, reports, search_results

    c, s = case
    source = pick(search(c, s))
    other = pick(search(c, s, version="3.1"))
    with engine.begin() as conn:
        tid = freeze(conn, DiscoveryInput(scope=s, sources=[source]))
        task = report_tasks.c.id == tid
        data = conn.scalar(select(report_tasks.c.inputs).where(task))
        if change == "denominator":
            data["metrics"]["groups"][0]["rated"] += 1
        elif change == "contribution":
            data["metrics"]["issues"][0]["delta"] += 1
        elif change == "source":
            data["sources"][0].update(other)
        else:
            lookup = search_results.c.id == source["search_id"]
            payload = conn.scalar(select(search_results.c.payload).where(lookup))
            payload["hits"][0].update(
                {
                    "text": {"text": "伪造"},
                    "offset": {"start": 2},
                    "version": {"version": "3.1"},
                    "issue": {"main_issue": "登录"},
                }[change]
            )
            conn.execute(update(search_results).where(lookup).values(payload=payload))
        conn.execute(update(report_tasks).where(task).values(inputs=data))
        with pytest.raises(ValueError, match="原结果不一致|冻结来源"):
            generate(conn, tid)
        assert conn.scalar(select(reports.c.id)) is None


def test_rollback(case, engine):
    from sqlalchemy import event, select

    from feedback_lens.storage.schema import report_evidence, report_tasks, reports

    c, s = case
    source = pick(search(c, s))

    def fail(conn, statement, *args):
        if statement.is_insert and statement.table is report_evidence:
            raise RuntimeError("模拟证据写入失败")

    event.listen(engine, "after_execute", fail)
    try:
        with pytest.raises(RuntimeError, match="模拟证据写入失败"):
            report(c, s, source)
    finally:
        event.remove(engine, "after_execute", fail)
    with engine.connect() as conn:
        for table in (reports, report_tasks, report_evidence):
            assert not conn.execute(select(table)).first()
    assert report(c, s, source)["citations"]


def test_safe_markdown():
    from feedback_lens.reports.markdown import safe

    text = safe("伪造 | 字段\n# 标题 <script> ![图片](https://example.com)")
    assert all(x not in text for x in ["|", "\n", "# 标题", "<script>", "![", "(https"])


def test_read_integrity(case, engine):
    from sqlalchemy import update

    from feedback_lens.storage.schema import reports

    c, s = case
    saved = report(c, s, pick(search(c, s)))
    with engine.begin() as conn:
        conn.execute(update(reports).values(markdown="已替换"))
    assert c.get(f"/reports/{saved['id']}/markdown").status_code == 400


def test_actual_revision_guard(case, engine):
    from sqlalchemy import select, update

    from feedback_lens.storage.schema import search_results

    c, s = case
    for alteration in ({"text": "冒充原文"}, {"end": 1}, {"main_issue": "登录"}):
        source = pick(search(c, s))
        with engine.begin() as conn:
            clause = search_results.c.id == source["search_id"]
            payload = conn.scalar(select(search_results.c.payload).where(clause))
            payload["hits"][0].update(alteration)
            conn.execute(update(search_results).where(clause).values(payload=payload))
        response = c.post("/reports", json={"scope": s, "sources": [source]})
        assert response.status_code == 400 and "不一致" in response.text


def test_same_day_same_platform_wrong_topic_or_version(case):
    c, s = case
    rows = []
    for n in range(1, 9):
        rows.extend(c.post("/evidence", json=s, params={"page": n}).json()["rows"])
    page = c.post(
        "/evidence", json=s, params={"save": True, "version": "3.2", "issue": "播放卡顿"}
    ).json()
    for field in ("main_issue", "version"):
        other = "version" if field == "main_issue" else "main_issue"
        wrong = next(
            r
            for r in rows
            for h in page["rows"]
            if r["platform"] == h["platform"]
            and r["posted_at"][:10] == h["posted_at"][:10]
            and r[field] != h[field]
            and r[other] == h[other]
        )
        bad = {"search_id": page["search_id"], "revisions": [wrong["id"]]}
        assert c.post("/reports", json={"scope": s, "sources": [bad]}).status_code == 400
