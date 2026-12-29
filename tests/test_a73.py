import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from feedback_lens import semantics
from feedback_lens.agent.plan import OfflinePlanner
from feedback_lens.api import create_app
from feedback_lens.ingest.service import confirm
from feedback_lens.records import decide, load
from feedback_lens.storage.schema import reviews, runs
from scripts.a7_plan_eval import extra_fixtures


def record(name, data):
    if out := os.environ.get("A73_OUT"):
        folder = Path(out)
        folder.mkdir(exist_ok=True, parents=True)
        (folder / (name + ".json")).write_text(
            json.dumps(data, ensure_ascii=False, indent=1), encoding="utf8"
        )


class Chat:
    def __init__(self, engine, planner=None):
        self.engine = engine
        self.c = TestClient(create_app(engine, planner or OfflinePlanner()))
        self.sid = self.c.post("/sessions").json()["session_id"]
        self.url = "/sessions/" + self.sid
        self.log = []

    def state(self):
        return self.c.get(self.url + "/context").json()

    def ask(self, q, **kwargs):
        req = {"contract": "a7.3", "question": q, **kwargs}
        if "报告" in q:
            from scripts.a73_dialogues import writes

            before = writes(self.engine)
        r = self.c.post(self.url + "/runs", json=req)
        assert r.status_code == 200, r.text
        data = r.json()
        row = {"request": req, "run": data, "state": self.state()}
        if "报告" in q:
            row["writes"] = {k: v - before[k] for k, v in writes(self.engine).items()}
            assert not any(row["writes"].values())
        self.log.append(row)
        return data

    def blocked(self, q, **kwargs):
        r = self.ask(q, **kwargs)
        assert r["status"] == "needs_input" and not r["tools"] and "source_run_id" not in r, r


@pytest.fixture
def pair(demo):
    return {
        "snapshot_id": demo,
        "mode": "pair",
        "versions": ["3.1", "3.2"],
        "start": "2026-11-02",
        "end": "2026-11-08",
    }


def test_scope_recovery_and_members(engine, pair):
    chat = Chat(engine)
    chat.blocked("新版有哪些好评")
    chat.blocked("继续")
    r = chat.ask("按当前筛选", analysis=pair)
    assert "157/300" in r["answer"]
    old = chat.ask("旧版呢")
    assert "120/200" in old["answer"] and old["parent_id"] == r["run_id"]
    assert chat.state()["base"]["versions"] == ["3.1", "3.2"]
    android = chat.ask("只看安卓呢")
    assert "65/103" in android["answer"]
    assert all(
        row["platform"] == "Android"
        for row in android["tool_results"]["retrieve_evidence"][0]["rows"]
    )
    r = chat.ask("重新查双版低分")
    assert "54/300" in r["answer"]
    r = chat.ask("什么类型的差评最多了？")
    params = {"scope_key": r["tool_plan"]["scope_key"], "key": "播放卡顿"}
    url = chat.url + "/runs/" + r["run_id"] + "/members"
    pages = [chat.c.get(url, params={**params, "page": i}).json() for i in [1, 2]]
    assert pages[0]["count"] == 36 and len({x["id"] for page in pages for x in page["rows"]}) == 36
    assert chat.c.get(url, params={**params, "scope_key": "x"}).status_code == 409
    assert chat.c.get(url.replace(chat.sid, Chat(engine).sid), params=params).status_code == 409
    p = chat.ask("它有多少")
    assert p["tool_results"]["statistics"]["count"] == 36
    assert chat.c.get(url, params=params).status_code == 409
    assert "6 条" in chat.ask("旧版呢")["answer"]
    chat.ask("新版均分，再给我五星占比")
    chat.blocked("给我原文")
    chat.blocked("帮我出报告")
    record("scope", chat.log)


def test_change_and_invalid(engine, pair):
    chat = Chat(engine)
    chat.blocked("帮我出报告")
    r = chat.ask("播放卡顿是不是更新导致的", analysis=pair)
    assert r["status"] == "completed"
    assert chat.ask("出报告")["source_run_id"] == r["run_id"]
    with engine.begin() as c:
        body = c.scalar(select(runs.c.result).where(runs.c.id == r["run_id"]))
        body["answer"] = "changed"
        c.execute(update(runs).where(runs.c.id == r["run_id"]).values(result=body))
    assert chat.state()["status"] == "invalid" and "source_check" not in chat.state()
    chat.blocked("出报告")
    assert chat.state()["completed_id"] is None
    r = chat.ask("新版好评")
    assert r["status"] == "completed"
    fail = chat.ask("新版好评", analysis={**pair, "release": "bogus"})
    assert fail["status"] == "failed"
    chat.blocked("再出报告")
    _, other = extra_fixtures(engine)
    switch = chat.ask("旧版呢", analysis=other)
    assert not switch["tools"] and not switch["parent_id"] and not chat.state()["focus"]
    chat.blocked("帮我出报告")
    chat.c.post(chat.url + "/reset")
    assert not any(
        chat.state()[k] for k in ("completed_id", "focus", "base", "pending", "active_id")
    )
    chat.blocked("再出报告")
    record("invalid", chat.log)


def test_published_intersection(engine):
    text = "app,channel,external_id,version,posted_at,platform,rating,language,text\n"
    data = [
        ("3.1", 5, "旧版登录报错"),
        ("3.2", 5, "课讲得好，但登录一直报错，下载也失败"),
        ("3.2", 5, "登录一直报错"),
        ("3.2", 5, "以前登录失败，现在好了"),
        ("3.2", 4, "登录一直报错"),
    ]
    sid = confirm(
        engine,
        (
            text
            + "\n".join(
                f"a,b,r{i},{v},2026-11-05,Android,{star},zh,{s}"
                for i, (v, star, s) in enumerate(data)
            )
        ).encode(),
    )
    with engine.begin() as c:
        job = semantics.start(c, sid, "rules")
    while semantics.step(engine):
        pass
    with engine.begin() as c:
        ids = list(c.scalars(select(reviews.c.id).order_by(reviews.c.id)))
        for i, ops in enumerate(
            [
                [
                    ("课讲得好", "课程", "表扬"),
                    ("登录一直报错", "登录", "投诉"),
                    ("下载也失败", "下载", "投诉"),
                ],
                [("登录一直报错", "登录", "投诉")],
                [("现在好了", "登录", "表扬")],
                [("登录一直报错", "登录", "投诉")],
            ]
        ):
            decide(
                c,
                job,
                sid,
                i,
                str(i),
                [ids[i + 1]],
                [{"quote": q, "topic": t, "intent": v} for q, t, v in ops],
                "公开测试",
            )
        release = semantics.publish(c, job)
    chat = Chat(engine)
    base = {
        "snapshot_id": sid,
        "mode": "pair",
        "versions": ["3.1", "3.2"],
        "start": "2026-11-02",
        "end": "2026-11-08",
    }
    chat.ask("新版本有哪些好评？", analysis=base)
    chat.blocked("五星里也有人投诉吗？")
    chat.blocked("帮我出报告")
    chat.ask("按当前发布继续", analysis={**base, "release": release, "view": "human"})
    r = chat.ask("他们在吐槽什么？")
    published = r["tool_results"]["context_details"]["published"]
    assert [published["summary"][k] for k in "HDC"] == [3, 3, 2]
    assert {k: len(v) for k, v in published["topics"].items()} == {"登录": 2, "下载": 1}
    assert published["ids"] == ids[1:3] and "课讲得好" not in r["answer"]
    assert published["counter"][0]["id"] == ids[3]
    r = chat.ask("只看四星占比")
    assert "1/4" in r["answer"] and not r["tool_plan"]["scope"]["release"]
    record("human", chat.log)


def test_selected_and_scenarios(engine):
    (sid, key, index), _ = extra_fixtures(engine)
    with engine.begin() as c:
        groups = load(c, key).body["groups"]
        only = next(iter(set(groups[1]["members"]) - set(groups[0]["members"])))
        decide(c, key, sid, 0, "a", [only], "排除", "人工列测试")
    s = {
        "snapshot_id": sid,
        "mode": "pair",
        "versions": ["3.1", "3.2"],
        "start": "2026-11-02",
        "end": "2026-11-08",
    }
    chat = Chat(engine)
    chat.ask("版本更新整体评价如何", analysis=s, quality_run=key)
    chat.ask("只看安卓呢")
    chat.blocked("剔除这些后呢")
    chat.blocked("出报告")
    r = chat.ask("确认", quality_groups=[index])
    results = r["tool_results"]
    columns = results["quality_compare"]["columns"]
    assert [columns[k]["removed"] for k in ("original", "scenario", "selected", "human")] == [
        0,
        6,
        5,
        1,
    ]
    assert columns["selected"]["groups"][1]["rated"] == 2
    assert results["context_details"]["scenarios"]["selected"]["same_direction"] is False
    assert all(
        set(x["member_ids"]).isdisjoint(groups[0]["members"])
        for b in results["retrieve_evidence"]
        for x in b["rows"]
    )
    with engine.begin() as c:
        decide(c, key, sid, 1, "b", [only], "撤销", "变更截止")
    chat.blocked("出报告")
    record("quality", chat.log)


class Pause(OfflinePlanner):
    def __init__(self):
        self.entered = Event()
        self.release = Event()

    def propose_tools(self, *args):
        self.entered.set()
        assert self.release.wait(15)
        return {"raw": '{"operations":["ratings"]}'}


@pytest.mark.parametrize("action", ["cancel", "reset", "supersede", "disconnect", "finish"])
def test_races(engine, pair, action):
    planner = Pause()
    chat = Chat(engine, planner)
    chat.ask("只看新版好评", analysis=pair)
    with ThreadPoolExecutor(max_workers=1) as pool:
        late = pool.submit(chat.ask, "版本更新整体评价如何")
        try:
            assert planner.entered.wait(8)
            snapshot = chat.state()
            assert snapshot["status"] == "running" and not snapshot["completed_id"]
            rid = snapshot["active_id"]
            chat.blocked("出报告")
            if action == "reset":
                chat.c.post(chat.url + "/reset")
            elif action == "supersede":
                new = chat.ask("只看新版好评", analysis={**pair, "platform": "Android"})
                assert "77/155" in new["answer"]
            elif action != "finish":
                assert chat.c.post(f"/runs/{rid}/{action}").json()["status"] == "cancelled"
        finally:
            planner.release.set()
        r = late.result()
    if action == "finish":
        assert chat.c.post(f"/runs/{rid}/cancel").json()["status"] == "completed"
        assert chat.ask("出报告")["source_run_id"] == rid
    else:
        assert r["status"] == "cancelled"
        if action == "supersede":
            assert chat.state()["completed_id"] == new["run_id"]
        else:
            chat.blocked("帮我出报告")
        assert (
            chat.c.post(
                chat.url + "/runs",
                json={
                    "contract": "a7.3",
                    "question": "查双版低分",
                    "generation": snapshot["generation"],
                },
            ).status_code
            == 409
        )
    record(action, chat.log)


def test_public_dialogues(engine, pair):
    from scripts.a73_dialogues import check, exercise

    with engine.begin() as c:
        job = semantics.start(c, pair["snapshot_id"], "rules")
    while semantics.step(engine):
        pass
    with engine.begin() as c:
        release = semantics.publish(c, job, include_candidates=True)
    records = exercise(engine, OfflinePlanner(), pair, release)
    record("public", records)
    check(records)


def test_unique_references_and_filter_edit(engine, pair):
    chat = Chat(engine)
    chat.ask("什么类型的差评最多了？", analysis=pair)
    evidence = chat.ask("给我原文")
    assert evidence["tool_results"]["statistics"]["count"] == 36
    chat.ask("新版均分，再给我五星占比")
    chat.blocked("有多少")
    chat.ask("重新查双版低分")
    chat.c.post(chat.url + "/edit").raise_for_status()
    chat.blocked("出报告")
    chat.blocked("旧版呢")
    assert "77/155" in chat.ask("新版好评", analysis={**pair, "platform": "Android"})["answer"]
    record("edit", chat.log)


@pytest.mark.parametrize("question", ["给我原文", "看看代表评论", "有多少", "条数"])
def test_repair_topic(engine, pair, question):
    chat = Chat(engine)
    first = chat.ask("新版登录差评有多少", analysis=pair)
    ids = first["tool_results"]["context_details"]["members"]["登录"]
    assert len(ids) == 8
    turn = chat.ask(question)
    report = chat.ask("帮我出报告")
    record("topic-" + question, chat.log)
    assert turn["tool_results"]["statistics"]["count"] == 8
    assert turn["tool_results"]["context_details"]["members"]["当前筛选"] == ids
    assert report["source_run_id"] == turn["run_id"]
    assert report["source"]["scope"]["main_issue"] == "登录"
    assert all(ref["id"] in ids for ref in report["source"]["references"])
    if "quotes" in turn["tool_plan"]["intent"]["operations"]:
        assert "未找到可确认的支持原文" in turn["answer"]
        assert turn["tool_results"]["retrieve_evidence"][0]["count"] == 8


@pytest.mark.parametrize("question", ["原文", "数量", "条数", "有多少", "请统计总数", "给我举例"])
def test_repair_ambiguous(engine, pair, question):
    chat = Chat(engine)
    chat.ask("新版均分，再给我五星占比", analysis=pair)
    assert chat.state()["completed_id"]
    turn = chat.ask(question)
    report = chat.ask("出报告")
    record("ambiguous-" + question, chat.log)
    assert turn["status"] == report["status"] == "needs_input"
    assert not turn["tools"] and not chat.state()["completed_id"]
    new = chat.ask("新版五星有多少")
    assert "85 条" in new["answer"]
    assert chat.ask("出报告")["source_run_id"] == new["run_id"]
    record("ambiguous-" + question, chat.log)


def member_pages(chat, run, key):
    result = []
    page = 1
    while True:
        response = chat.c.get(
            chat.url + "/runs/" + run["run_id"] + "/members",
            params={"scope_key": run["tool_plan"]["scope_key"], "key": key, "page": page},
        )
        response.raise_for_status()
        body = response.json()
        result.extend(body["rows"])
        if len(result) >= body["count"]:
            assert len({r["id"] for r in result}) == len(result) == body["count"]
            return result
        assert len(body["rows"]) == 20
        page += 1


@pytest.mark.parametrize("stars", [[2, 4, 5, "", ""], ["", ""], [2, 4, 5, ""] * 9])
def test_repair_denominator(engine, pair, stars):
    lines = ["app,channel,external_id,version,posted_at,platform,rating,language,text"]
    for v in ("3.1", "3.2"):
        for j, star in enumerate(stars):
            lines.append(f"cx,cy,{v}-{j},{v},2026-11-04,Android,{star},zh,记录{j}")
    sid = confirm(engine, "\n".join(lines).encode())
    chat = Chat(engine)
    r = chat.ask("均分，再给我五星占比", analysis={**pair, "snapshot_id": sid})
    rated = [x for x in stars if x]
    for v in pair["versions"]:
        rows = member_pages(chat, r, v + " mean")
        assert all(x["version"] == v for x in rows)
        assert sorted(x["rating"] or 0 for x in rows) == sorted(rated)
        assert len(member_pages(chat, r, v + " share")) == stars.count(5)
        assert len(member_pages(chat, r, v + " share_denominator")) == len(rated)
    missing = chat.ask("缺评占比")
    assert len(member_pages(chat, missing, "3.2 share")) == stars.count("")
    assert len(member_pages(chat, missing, "3.2 share_denominator")) == len(stars)
    high = chat.ask("好评平均分")
    assert sorted(x["rating"] for x in member_pages(chat, high, "3.1 mean")) == sorted(
        x for x in rated if x >= 4
    )
    record("denominator-" + str(len(stars)), chat.log)


def test_repair_transitions(engine, pair):
    chat = Chat(engine)
    chat.ask("新版登录差评有多少", analysis=pair)
    chat.ask("是新版才出现的吗")
    r = chat.ask("举例")
    assert [x["count"] for x in r["tool_results"]["retrieve_evidence"]] == [5, 8]
    assert r["tool_results"]["statistics"]["count"] == 13
    assert "8/54" in chat.ask("新版差评有多少")["answer"]
    broad = chat.ask("新版全部低分有多少")
    assert "54 条" in broad["answer"] and "main_issue" not in broad["tool_plan"]["scope"]
    chat.ask("新版均分，再给我五星占比")
    chat.blocked("总数")
    chat.blocked("给我原话")
    chat.blocked("出报告")
    chat.ask("重新查新版五星均分和占比")
    assert "85 条" in chat.ask("数量")["answer"]
    chat.ask("重新查新版均分，再给我五星占比")
    assert "1055/300" in chat.ask("新版均分")["answer"]
    record("transitions", chat.log)


@pytest.mark.parametrize(
    "question", ["新版数量", "旧版有多少", "新版的原文", "安卓例子", "只看安卓呢"]
)
def test_subject_gate_same_before_and_during_clarification(engine, pair, question):
    records = []
    for prompt in ([], ["条数"]):
        chat = Chat(engine)
        chat.ask("新版均分，再给我五星占比", analysis=pair)
        for step in prompt:
            chat.blocked(step)
        chat.ask(question)
        chat.ask("出报告")
        records.append(chat.log)
    record("subject-" + question, records)
    for log in records:
        turn, report = log[-2:]
        assert turn["run"]["status"] == report["run"]["status"] == "needs_input"
        assert not turn["run"]["tools"] and not turn["run"]["model_requests"]
        assert not report["run"].get("source")
        for t in (turn, report):
            state = t["state"]
            assert (
                not state["completed_id"] and not state["focus"] and not state.get("source_check")
            )
            assert state["pending"]["missing"] == "subject"


@pytest.mark.parametrize(
    "question,expected",
    [
        ("五星有多少", "85 条"),
        ("均分", "1055/300"),
        ("重新查新版全部评论数量", "300 条"),
    ],
)
def test_subject_resume(engine, pair, question, expected):
    chat = Chat(engine)
    old = chat.ask("新版均分，再给我五星占比", analysis=pair)
    for q in ["数量", "原话", "新版的例子", "新版呢", "条数"]:
        chat.blocked(q)
        state = chat.state()
        assert not state["completed_id"] and not state["focus"]
        chat.blocked("出报告")
    fresh = chat.ask(question)
    assert fresh["status"] == "completed" and expected in fresh["answer"]
    assert not chat.state()["pending"]
    assert chat.ask("帮我出报告")["source_run_id"] == fresh["run_id"] != old["run_id"]
    record("resume-" + question, chat.log)


def test_subject_modifiers(engine, pair):
    chat = Chat(engine)
    chat.ask("新版均分，再给我五星占比", analysis=pair)
    for q in ["旧版呢", "只看安卓呢", "给我原文", "总数"]:
        chat.blocked(q)
        chat.blocked("出报告")
    fresh = chat.ask("均分")
    scope = fresh["tool_plan"]["scope"]
    assert scope["versions"] == ["3.1"] and scope["platform"] == "Android"
    assert "401/103" in fresh["answer"]
    assert chat.ask("出报告")["source_run_id"] == fresh["run_id"]
    record("subject-modifiers", chat.log)


@pytest.mark.parametrize("edit", [True, False])
def test_subject_filter_confirmation(engine, pair, edit):
    chat = Chat(engine)
    chat.ask("新版均分，再给我五星占比", analysis=pair)
    if edit:
        chat.c.post(chat.url + "/edit").raise_for_status()
    single = {**pair, "mode": "single", "versions": ["3.1"], "platform": "Android"}
    chat.blocked("给我原文", analysis=single)
    pending = chat.state()["pending"]
    assert pending["metric_scopes"] == {"mean": [1, 2, 3, 4, 5], "share": [5]}
    assert not {"run_id", "result_key", "evidence_keys"}.intersection(pending)
    chat.blocked("出报告")
    assert "401/103" in chat.ask("均分")["answer"]
    record("subject-edit-" + str(edit), chat.log)


def test_subject_metric_projection(engine, pair):
    chat = Chat(engine)
    first = chat.ask("新版数量，再给我五星均分", analysis=pair)
    assert "425/85" in first["answer"]
    chat.blocked("新版评分分布")
    chat.blocked("原文")
    chat.blocked("出报告")
    fresh = chat.ask("平均分")
    assert "425/85" in fresh["answer"]
    assert chat.ask("出报告")["source_run_id"] == fresh["run_id"]
    record("subject-projection", chat.log)
