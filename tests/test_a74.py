"""A7.4 public acceptance. Each matrix cell uses a fresh SQLite file or PostgreSQL schema."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from feedback_lens import semantics
from feedback_lens.agent.model import LocalPlanner
from feedback_lens.agent.plan import OfflinePlanner
from feedback_lens.api import create_app
from feedback_lens.records import decide, load, now
from feedback_lens.reports import jobs, service
from feedback_lens.storage import schema as s
from scripts.a7_plan_eval import extra_fixtures
from scripts.a73_dialogues import GROUPS

CONFIRM = {"X-Lens-Confirm": "1"}
ZERO = [0] * 6
TABLES = [s.report_tasks, s.jobs, s.reports, s.report_evidence, s.drafts, s.tickets]


class Trial:
    def __init__(self, engine, snapshot, planner, out):
        self.db = engine
        self.out = out
        if out:
            out.mkdir(parents=True, exist_ok=True)
        self.planner = planner
        self.client = TestClient(create_app(engine, planner), headers=CONFIRM)
        self.scope = {
            "snapshot_id": snapshot,
            "versions": ["3.1", "3.2"],
            "mode": "pair",
            "start": "2026-11-02",
            "end": "2026-11-08",
        }
        self.log = []
        self.new()

    def new(self):
        self.sid = self.client.post("/sessions").json()["session_id"]
        self.url = "/sessions/" + self.sid

    def save(self, name, data):
        if self.out:
            self.out.mkdir(parents=True, exist_ok=True)
            (self.out / name).write_text(
                json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf8"
            )

    def snapshot(self):
        with self.db.connect() as c:

            def rows(table):
                return [dict(r) for r in c.execute(select(table)).mappings()]

            return {
                "counts": [c.scalar(select(func.count()).select_from(t)) for t in TABLES],
                "decisions": rows(s.decisions),
                "targets": rows(s.ticket_targets),
                "drafts": rows(s.drafts),
                "requests": rows(s.report_requests),
                "jobs": rows(s.jobs),
            }

    def action(self, name, fn, expected=ZERO, decisions=0, targets=0):
        before = self.snapshot()
        response = fn()
        after = self.snapshot()
        delta = [b - a for a, b in zip(before["counts"], after["counts"], strict=True)]
        self.log.append(
            {"action": name, "before": before, "after": after, "delta": delta, "result": response}
        )
        if expected is not None:
            assert delta == expected, (name, response, delta)
        assert len(after["decisions"]) - len(before["decisions"]) == decisions
        assert len(after["targets"]) - len(before["targets"]) == targets
        assert all(
            r["receipt"]["decision"] == r["decision"]
            and r["receipt"]["ticket_id"] == r["ticket_id"]
            for r in after["decisions"]
        )
        return response

    def ask(self, q, scope=None, **extra):
        req = dict(question=q, contract="a7.4", analysis=scope, **extra)
        r = self.client.post(self.url + "/runs", json=req)
        assert r.status_code == 200, r.text
        run = r.json()
        state = self.client.get(self.url + "/context").json()
        self.log.append({"request": req, "run": run, "state": state})
        return run

    def request(self, run, key):
        return {
            "contract": "a7.4",
            "session_id": self.sid,
            "run_id": run["run_id"],
            "operation_key": key,
        }

    def report(self, run, key):
        req = self.request(run, key)
        result = self.action(key, lambda: self.client.post("/reports", json=req).json(), None)
        assert result.get("status") == "completed", result
        saved = self.check(result["report_id"])
        assert self.log[-1]["delta"] == [1, 0, 1, len(saved["citations"]), 0, 0]
        return saved

    def check(self, rid):
        path = f"/reports/{rid}"
        saved = self.client.get(path).json()
        check = self.client.get(path + "/verify")
        assert check.status_code == 200, check.text
        body = self.client.get(path + "/markdown").content
        assert (
            body.decode() == saved["markdown"]
            and sha256(body).hexdigest() == check.json()["sha256"] == saved["sha256"]
        )
        assert check.json()["citations"] == saved["citations"]
        assert self.client.get(path + "/view").status_code == 200
        return saved


@pytest.fixture(
    params=["rules", "hybrid"]
    + (["qwen"] if os.getenv("A74_LOCAL") else [])
    + (["qwen4b"] if os.getenv("A74_4B") else [])
)
def trial(engine, demo, request):
    from feedback_lens.agent.hybrid import Hybrid, Qwen

    out = Path(os.environ["A74_OUT"]) / request.param if os.getenv("A74_OUT") else None
    planner = {
        "rules": OfflinePlanner,
        "qwen": LocalPlanner,
        "hybrid": Hybrid,
        "qwen4b": lambda: Hybrid(Qwen()),
    }[request.param]()
    t = Trial(engine, demo, planner, out)
    yield t
    t.save(request.node.originalname + ".json", t.log)


def test_public(trial):
    t = trial
    with t.db.begin() as c:
        job = semantics.start(c, t.scope["snapshot_id"], "rules")
    while semantics.step(t.db):
        pass
    with t.db.begin() as c:
        release = semantics.publish(c, job, include_candidates=True)
    for i, group in enumerate(GROUPS):
        t.new()
        previous = first = None
        for j, q in enumerate(group):
            scope = ({**t.scope, "release": release} if i == 1 else t.scope) if not j else None
            result = t.action(q, lambda q=q, scope=scope: t.ask(q, scope), None)
            diff = t.log[-1]["delta"]
            if "报告" in q:
                if previous.get("status") != "completed":
                    assert result["status"] == "needs_input" and diff == ZERO
                    continue
                assert result["source_run_id"] == previous["run_id"]
                saved = t.check(result["report_id"])
                assert diff == [1, 0, 1, len(saved["citations"]), 0, 0]
                assert saved["run_id"] == previous["run_id"]
                if i == 3:
                    assert all(
                        x in saved["markdown"]
                        for x in [
                            "6/200",
                            "30/300",
                            "旧版已有",
                            "因果未证",
                            "发布时间",
                            "日志",
                            "对照",
                            "反例",
                            "支持",
                        ]
                    )
                    assert {(x["version"], x["role"]) for x in saved["citations"]} >= {
                        (v, k) for v in ("3.1", "3.2") for k in ("support", "counter")
                    }
                    if t.out:
                        (t.out / "review.md").write_bytes(saved["markdown"].encode())
                        t.save("report.json", saved)
                else:
                    assert previous["run_id"] != first["run_id"]
            else:
                assert diff == ZERO
                assert result["status"] == (
                    "needs_input" if i == 4 or (i == 5 and j == 1) else "completed"
                )
                if j == 0:
                    first = result
                previous = result
        if i < 3:
            saved = t.report(previous, "extra" + str(i))
            if i == 2:
                assert saved["hypothetical"]
                assert (
                    t.action(
                        "假设拒绝",
                        lambda saved=saved: (
                            t.client.post(
                                "/reports/" + saved["id"] + "/drafts", json={"issue": "播放卡顿"}
                            ).status_code
                        ),
                    )
                    == 400
                )


def race(first, second):
    gate = Barrier(2)

    def call(fn):
        gate.wait(timeout=10)
        res = fn()
        return res.status_code, res.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(call, [first, second]))


def test_requests(trial):
    t = trial
    r = t.ask("查双版低分", t.scope)
    req = t.request(r, "one")
    other = {**req, "operation_key": "other"}

    def call(path, body):
        return TestClient(t.client.app).post(path, json=body)

    responses = t.action(
        "不同键同步和异步",
        lambda: race(lambda: call("/reports", req), lambda: call("/reports/tasks", other)),
        None,
    )
    assert sorted(x[0] for x in responses) in ([200, 409], [202, 409])
    code, _ = next(x for x in responses if x[0] != 409)
    assert t.log[-1]["delta"] == ([1, 0, 1, 0, 0, 0] if code == 200 else [1, 1, 0, 0, 0, 0])
    winner = req if code == 200 else other
    if code == 202:
        t.action("后台提交", lambda: jobs.execute(t.db, *jobs.claim(t.db)), [0, 0, 1, 0, 0, 0])
    replay = t.action(
        "失联回查",
        lambda: t.client.get(
            "/reports/requests/" + winner["operation_key"], params={"session_id": t.sid}
        ).json(),
    )
    assert replay["report_id"]
    assert t.action("重放", lambda: call("/reports", winner).json()) == replay
    assert (
        t.action("跨会话", lambda: call("/reports", {**winner, "session_id": "a" * 32}).status_code)
        == 409
    )
    t.ask("按点赞数排")
    for path in ("/reports", "/reports/tasks"):
        assert (
            t.action(
                "拒绝旧成功轮",
                lambda path=path: call(path, {**req, "operation_key": "blocked"}).status_code,
            )
            == 409
        )
    fresh = t.ask("重新查双版低分")
    assert (
        t.action(
            "同键异参",
            lambda: call("/reports", t.request(fresh, winner["operation_key"])).status_code,
        )
        == 409
    )
    assert t.report(fresh, "new")["id"] != replay["report_id"]


def test_jobs(trial, monkeypatch):
    t = trial

    def enqueue(key):
        t.new()
        run = t.ask("播放卡顿是不是更新导致的", t.scope)
        req = t.request(run, key)

        def send():
            response = t.client.post("/reports/tasks", json=req)
            assert response.status_code == 202, response.text
            return response.json()

        row = t.action("受理" + key, send, [1, 1, 0, 0, 0, 0])
        assert row == t.action("入队回放", send)
        return req, "/reports/tasks/" + row["task_id"]

    req, url = enqueue("cancel")
    old = jobs.claim(t.db)
    assert (
        t.action("取消先提交", lambda: t.client.post(url + "/cancel").json())["status"]
        == "cancelled"
    )
    assert not t.action("迟到提交", lambda: jobs.execute(t.db, *old))
    assert (
        t.action("取消不可重试", lambda: t.client.post(url + "/retry", json=req).status_code) == 409
    )
    req, url = enqueue("retry")
    old = jobs.claim(t.db)
    with t.db.begin() as c:
        c.execute(
            update(s.jobs)
            .where(s.jobs.c.task_id == old[0])
            .values(lease_until=now() - timedelta(seconds=1))
        )
    new = jobs.claim(t.db)
    assert new[0] == old[0] and new[1] != old[1]
    assert not t.action("过期令牌", lambda: jobs.execute(t.db, *old))
    original = jobs.persist

    def broken(*args):
        original(*args)
        raise RuntimeError("injected failure after write")

    with monkeypatch.context() as m:
        m.setattr(jobs, "persist", broken)

        def fail():
            with pytest.raises(RuntimeError):
                jobs.execute(t.db, *new)
            return t.client.get(url).json()

        assert t.action("提交中断整笔回滚", fail)["status"] == "failed"
    assert (
        t.action("显式重试", lambda: t.client.post(url + "/retry", json=req).json())["status"]
        == "queued"
    )
    final = jobs.claim(t.db)
    assert final[0] == old[0]
    assert t.action("新令牌提交", lambda: jobs.execute(t.db, *final), None)
    saved = t.check(t.client.get(url).json()["report_id"])
    assert t.log[-1]["delta"] == [0, 0, 1, len(saved["citations"]), 0, 0]
    assert (
        t.action("完成先提交", lambda: t.client.post(url + "/cancel").json())["report_id"]
        == saved["id"]
    )
    assert not t.action("重复提交", lambda: jobs.execute(t.db, *final))
    assert jobs.claim(t.db) is None
    run = t.ask("重新查双版低分")
    req = t.request(run, "sync")
    with monkeypatch.context() as m:
        m.setattr(service, "persist", broken)
        failed = t.action(
            "同步失败", lambda: t.client.post("/reports", json=req).json(), [1, 0, 0, 0, 0, 0]
        )
        assert failed["status"] == "failed"
    assert t.action("同步失败回放", lambda: t.client.post("/reports", json=req).json()) == failed
    done = t.action(
        "同步恢复",
        lambda: t.client.post("/reports/tasks/" + failed["task_id"] + "/retry", json=req).json(),
        [0, 0, 1, 0, 0, 0],
    )
    assert done["status"] == "completed" and done["input_digest"] == failed["input_digest"]


def decision(row, key, kind="approved", target=None):
    return {
        "version": row["version"],
        "content_digest": row["content_digest"],
        "operation_key": key,
        "decision": kind,
        "ticket_id": target,
        "confirmed": True,
    }


def test_approval(trial):
    t = trial
    saved = t.report(t.ask("什么类型的差评最多了？", t.scope), "rank")
    path = "/reports/" + saved["id"] + "/drafts"

    issues = saved["metrics"]["issues"]
    assert [i["issue"] for i in issues] == sorted(i["issue"] for i in issues)
    assert next(i["delta"] for i in issues if i["issue"] == "播放卡顿") == 7

    def draft(issue="播放卡顿"):
        r = t.client.post(path, json={"issue": issue})
        assert r.status_code == 200, r.text
        return r.json()

    a, b = t.action("同主题两草稿", lambda: [draft(), draft()], [0, 0, 0, 0, 2, 0])

    def submit(row, body):
        return TestClient(t.client.app, headers=CONFIRM).post(
            "/drafts/" + row["id"] + "/decision", json=body
        )

    old = a
    a = t.action(
        "编辑查重",
        lambda: t.client.patch(
            "/drafts/" + a["id"], json={**a["content"], "version": 1, "title": "复核卡顿"}
        ).json(),
    )
    assert a["version"] == 2 and a["content_digest"] != old["content_digest"]
    assert t.action("过期版本", lambda: submit(old, decision(old, "stale")).status_code) == 409
    assert (
        t.action(
            "摘要不符",
            lambda: (
                submit(
                    a, {**decision(a, "wrong"), "content_digest": old["content_digest"]}
                ).status_code
            ),
        )
        == 409
    )
    result = t.action(
        "双连接同时批准",
        lambda: race(lambda: submit(a, decision(a, "a")), lambda: submit(b, decision(b, "b"))),
        [0, 0, 0, 0, 0, 1],
        1,
        1,
    )
    assert sorted(x[0] for x in result) == [200, 409]
    chosen = next(x[1] for x in result if x[0] == 200)
    winner, loser = (a, b) if chosen["draft_id"] == a["id"] else (b, a)
    target = chosen["ticket_id"]
    refreshed = t.client.get("/drafts/" + loser["id"]).json()
    assert (
        refreshed["status"] == "pending"
        and refreshed["existing_target"] == target
        and not refreshed["receipt"]
    )
    assert target in next(x[1]["detail"] for x in result if x[0] == 409)
    key = chosen["operation_key"]
    assert (
        t.action(
            "失联先查回执",
            lambda: t.client.get("/drafts/" + winner["id"] + "/decisions/" + key).json(),
        )
        == chosen
    )
    assert t.action("同键同参", lambda: submit(winner, decision(winner, key)).json()) == chosen
    assert (
        t.action("同键异参", lambda: submit(winner, decision(winner, key, "rejected")).status_code)
        == 409
    )
    assert (
        t.action(
            "不可换目标",
            lambda: submit(loser, decision(loser, "bad", "linked", "f" * 32)).status_code,
        )
        == 409
    )
    linked = t.action(
        "明确关联",
        lambda: submit(loser, decision(loser, "link", "linked", target)).json(),
        decisions=1,
    )
    assert linked["ticket_id"] == target and linked["decision"] == "linked"
    reject = draft()
    refused = decision(reject, "no", "rejected")
    receipt = t.action("拒绝", lambda: submit(reject, refused).json(), decisions=1)
    assert receipt["ticket_id"] is None
    assert t.action("重放拒绝", lambda: submit(reject, refused).json()) == receipt
    assert (
        t.action("拒绝后新建", lambda: submit(reject, decision(reject, "later")).status_code) == 409
    )
    saved = t.report(t.ask("重新查什么类型的差评最多了？"), "next")
    path = "/reports/" + saved["id"] + "/drafts"
    a, b = draft(), draft("离线下载")
    results = t.action(
        "同报告两主题分别批准",
        lambda: race(lambda: submit(a, decision(a, "c")), lambda: submit(b, decision(b, "d"))),
        [0, 0, 0, 0, 0, 2],
        2,
        2,
    )
    assert len({r["ticket_id"] for code, r in results if code == 200}) == 2


def test_evidence(trial):
    t = trial
    t.ask("新版登录差评有多少", t.scope)
    saved = t.report(t.ask("给我原文"), "related")
    assert 281 in {x["id"] for x in saved["citations"]}
    assert all(x["role"] == "related" for x in saved["citations"]) and "8/54" in saved["markdown"]
    assert (
        t.action(
            "仅相关",
            lambda: (
                t.client.post(
                    "/reports/" + saved["id"] + "/drafts", json={"issue": "登录"}
                ).status_code
            ),
        )
        == 400
    )
    t.new()
    saved = t.report(t.ask("版本更新整体评价如何", t.scope), "proof")
    excluded = next(
        r["id"]
        for r in saved["citations"]
        if r["role"] == "support" and r["main_issue"] == "播放卡顿" and r["platform"] == "iOS"
    )
    t.new()
    saved = t.report(t.ask("版本更新整体评价如何", {**t.scope, "platform": "Android"}), "filtered")
    refs = saved["citations"]
    assert all(r["platform"] == "Android" for r in refs)
    path = "/reports/" + saved["id"] + "/drafts"
    valid = t.client.post(path, json={"issue": "播放卡顿"}).json()
    did = valid["id"]
    cases = {
        "无引用": [],
        "反例": [next(r["id"] for r in refs if r["role"] == "counter")],
        "异主题": [
            next(r["id"] for r in refs if r["role"] == "support" and r["main_issue"] == "离线下载")
        ],
        "越界": [999999],
        "已排除平台的同主题支持原文": [excluded],
    }
    for label, ids in cases.items():
        body = {**valid["content"], "revisions": ids}
        assert (
            t.action(
                label + "创建",
                lambda ids=ids: (
                    t.client.post(path, json={"issue": "播放卡顿", "revisions": ids}).status_code
                ),
            )
            == 400
        )
        assert (
            t.action(
                label + "编辑",
                lambda body=body: (
                    t.client.patch("/drafts/" + did, json={**body, "version": 1}).status_code
                ),
            )
            == 400
        )
        assert t.client.get("/drafts/" + did).json()["content"] == valid["content"]
        with t.db.begin() as c:
            c.execute(update(s.drafts).where(s.drafts.c.id == did).values(content=body))
        malformed = t.client.get("/drafts/" + did).json()
        for kind in ("approved", "linked"):
            args = decision(malformed, "invalid", kind, "a" * 32 if kind == "linked" else None)
            assert (
                t.action(
                    label + kind,
                    lambda args=args: (
                        t.client.post("/drafts/" + did + "/decision", json=args).status_code
                    ),
                )
                == 400
            )
            assert t.client.get("/drafts/" + did).json()["status"] == "pending"
        with t.db.begin() as c:
            c.execute(update(s.drafts).where(s.drafts.c.id == did).values(content=valid["content"]))
    with t.db.begin() as c:
        c.execute(
            update(s.report_evidence)
            .where(s.report_evidence.c.report_id == saved["id"])
            .values(detail={})
        )
    assert t.client.get("/reports/" + saved["id"] + "/verify").status_code == 400


def test_history(trial, monkeypatch):
    t = trial
    (snap, key, index), other = extra_fixtures(t.db)
    with t.db.begin() as c:
        group = load(c, key).body["groups"][index - 1]["members"]
        decide(c, key, snap, 0, "first", group[:1], "排除", "冻结前")
    t.ask("版本更新整体评价如何", {**t.scope, "snapshot_id": snap}, quality_run=key)
    q = t.ask("暂排这些疑似评论后还成立吗", quality_groups=[index])
    req = t.request(q, "history")
    enqueued = t.action(
        "冻结后再更改条件",
        lambda: t.client.post("/reports/tasks", json=req).json(),
        [1, 1, 0, 0, 0, 0],
    )
    with t.db.begin() as c:
        decide(c, key, snap, 1, "later", group[:1], "撤销", "冻结后")
    t.client.post(t.url + "/reset")
    run = t.ask("五星投诉举例", other)
    assert run["status"] == "completed", run["answer"]
    saved = t.report(run, "published")
    with t.db.begin() as c:
        release = load(c, other["release"])
        new = semantics.publish(c, release.body["run"])
    t.ask("五星投诉举例", {**other, "release": new})
    t.ask("新版低分", {**t.scope, "platform": "Android"})

    def forbidden(*args, **kwargs):
        pytest.fail("历史重算不得重新搜索或调用模型")

    monkeypatch.setattr("feedback_lens.agent.structured.search_rank", forbidden)
    monkeypatch.setattr("feedback_lens.agent.structured.retrieve", forbidden)
    monkeypatch.setattr(LocalPlanner, "propose_tools", forbidden)
    assert t.action("旧队列发布", lambda: jobs.execute(t.db, *jobs.claim(t.db)), None)
    rid = t.client.get("/reports/tasks/" + enqueued["task_id"]).json()["report_id"]
    archived = t.check(rid)
    assert t.log[-1]["delta"] == [0, 0, 1, len(archived["citations"]), 0, 0]
    assert archived["basis"][0] == 1 and archived["hypothetical"]
    assert saved == t.check(saved["id"])
    t.log.append(
        {"new_release": new, "old_release": other["release"], "verified": [saved, archived]}
    )
    with t.db.begin() as c:
        c.execute(
            update(s.artifacts).where(s.artifacts.c.id == other["release"]).values(kind="missing")
        )
    assert t.client.get("/reports/" + saved["id"] + "/verify").status_code == 400


def test_rejection(trial):
    t = trial
    old = t.client.post(
        t.url + "/runs",
        json={
            "question": "低分率",
            "confirmed": {
                "snapshot_id": t.scope["snapshot_id"],
                "base": "3.1",
                "target": "3.2",
                "platform": "",
                "start": t.scope["start"],
                "end": t.scope["end"],
            },
        },
    ).json()
    legacy = t.client.post("/reports", json={"run_id": old["run_id"]}).json()
    with t.db.begin() as c:
        c.execute(update(s.runs).where(s.runs.c.id == old["run_id"]).values(question="只看两星"))
    assert t.client.get("/reports/" + legacy["id"] + "/verify").json()["verified"]
    for url in ["/reports", "/reports/tasks"]:
        assert (
            t.action(
                "旧错轮",
                lambda url=url: t.client.post(url, json={"run_id": old["run_id"]}).status_code,
            )
            == 400
        )
    t.new()
    parent = t.ask("新版登录差评有多少", t.scope)
    run = t.ask("给我原文")
    with t.db.begin() as c:
        c.execute(
            update(s.runs)
            .where(s.runs.c.id == parent["run_id"])
            .values(question="新版播放卡顿差评")
        )
    for url in ["/reports", "/reports/tasks"]:
        assert (
            t.action(
                "父链变更",
                lambda url=url: t.client.post(url, json=t.request(run, "stale")).status_code,
            )
            == 400
        )


def test_damaged_queue(trial):
    t = trial
    req = t.request(t.ask("双版低分", t.scope), "damaged")
    row = t.action(
        "受理", lambda: t.client.post("/reports/tasks", json=req).json(), [1, 1, 0, 0, 0, 0]
    )
    tid = row["task_id"]
    with t.db.begin() as c:
        task = s.report_tasks
        inputs = c.scalar(select(task.c.inputs).where(task.c.id == tid))
        inputs["scope"]["platform"] = "invalid"
        c.execute(update(task).where(task.c.id == tid).values(inputs=inputs))

    def damaged():
        with pytest.raises(ValueError, match="领取"):
            jobs.claim(t.db)
        return t.client.get("/reports/tasks/" + tid).json()

    assert t.action("损坏输入领取", damaged)["status"] == "failed"
    assert (
        t.action(
            "损坏输入重试",
            lambda: t.client.post("/reports/tasks/" + tid + "/retry", json=req).status_code,
        )
        == 400
    )


def test_excluded_group(trial, monkeypatch):
    """A real selected group with the same topic and rating as a valid citation."""
    from feedback_lens import quality
    from feedback_lens.ingest import service as ingest

    t = trial
    lines = [
        "app,channel,external_id,version,posted_at,platform,rating,language,text",
        "public,groups,base,3.1,2026-11-06T09:00:00,Android,2,zh,播放两分钟就卡住",
        "public,groups,kept,3.2,2026-11-06T10:00:00,Android,2,zh,视频播放卡住了",
    ]
    for i in range(5):
        lines.append(
            f"public,groups,g{i},3.2,2026-11-06T15:{i}0:00,Android,1,zh,讲得挺好，可是播放两分钟就卡住。"
        )
    csv = "\n".join(lines).encode()
    labels = {rev["fingerprint"]: ("播放卡顿", "") for _, rev in ingest.parse(csv).rows.values()}
    with monkeypatch.context() as m:
        m.setattr(ingest, "fixed_labels", lambda: labels)
        snap = ingest.confirm(
            t.db,
            csv,
            source={
                "name": "public-synthetic",
                "complete": True,
                "precision": "minute",
                "zone": "Asia/Shanghai",
                "start": "2026-11-02T00:00:00",
                "end": "2026-11-09T00:00:00",
            },
        )
    with t.db.begin() as c:
        key = quality.run(c, snap)
        index, group = next(
            (i, g) for i, g in enumerate(load(c, key).body["groups"], 1) if g["suspect"]
        )
    raw = t.ask("版本更新整体评价如何", {**t.scope, "snapshot_id": snap}, quality_run=key)
    original = t.report(raw, "base")
    removed = next(
        r["id"]
        for r in original["citations"]
        if r["role"] == "support" and r["id"] in group["members"]
    )
    draft = t.action(
        "原始口径合格",
        lambda: t.client.post(
            "/reports/" + original["id"] + "/drafts",
            json={"issue": "播放卡顿", "revisions": [removed]},
        ).json(),
        [0, 0, 0, 0, 1, 0],
    )
    plan = t.ask("暂排这些疑似评论后还成立吗", quality_groups=[index])
    excluded = plan["tool_results"]["quality_compare"]["sets"]["selected"]
    assert excluded == sorted(group["members"]) and removed in excluded
    preview = t.report(plan, "preview")
    assert preview["hypothetical"] and not any(
        set(r["member_ids"]) & set(excluded) for r in preview["citations"]
    )
    path = "/reports/" + preview["id"] + "/drafts"
    assert (
        t.action(
            "已排除组创建",
            lambda: (
                t.client.post(path, json={"issue": "播放卡顿", "revisions": [removed]}).status_code
            ),
        )
        == 400
    )
    # Simulate a corrupt or pre-existing draft bypassing the creation endpoint.
    with t.db.begin() as c:
        c.execute(
            update(s.drafts).where(s.drafts.c.id == draft["id"]).values(report_id=preview["id"])
        )
    url = "/drafts/" + draft["id"]
    invalid = t.client.get(url).json()
    assert (
        t.action(
            "已排除组保存",
            lambda: t.client.patch(url, json={**invalid["content"], "version": 1}).status_code,
        )
        == 400
    )
    assert (
        t.action(
            "已排除组批准",
            lambda: (
                t.client.post(url + "/decision", json=decision(invalid, "excluded")).status_code
            ),
        )
        == 400
    )
    assert invalid == t.client.get(url).json()
