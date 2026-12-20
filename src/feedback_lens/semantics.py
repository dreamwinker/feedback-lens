"""单条租约。写入成功才算完成，历史发布从不回查当前预测。"""

from datetime import timedelta
from uuid import uuid4

from sqlalchemy import func, insert, or_, select, update

from .agent.model import LocalPlanner
from .ingest.parse import digest
from .language import PROMPT, decision, local, rules
from .records import choices, history, load, now, store
from .storage.schema import items, reviews, tasks


def start(c, snapshot, model):
    if model not in ["rules", "qwen"]:
        raise ValueError("未知方法")
    ids = list(c.scalars(select(items.c.revision_id).where(items.c.snapshot_id == snapshot)))
    if not ids:
        raise ValueError("无修订")
    import hashlib
    from pathlib import Path

    from . import language

    key = store(
        c,
        snapshot,
        "semantic",
        {
            "model": model,
            "prompt": digest(PROMPT),
            "algorithm": hashlib.sha256(Path(language.__file__).read_bytes()).hexdigest(),
            "provider": LocalPlanner.name if model == "qwen" else "rules",
            "total": len(ids),
        },
    )
    c.execute(
        insert(tasks),
        [
            {"run_id": key, "revision_id": i, "state": "waiting", "attempt": 0, "errors": []}
            for i in ids
        ],
    )
    return key


def claim(db):
    a = tasks.c
    with db.begin() as c:
        time = now()
        expired = (a.state == "running") & (a.until <= time)
        c.execute(update(tasks).where(expired, a.attempt >= 3).values(state="failed", token=None))
        where = or_(a.state == "waiting", expired) & (a.attempt < 3)
        r = c.execute(
            select(tasks).where(where).order_by(a.attempt, a.run_id, a.revision_id).limit(1)
        ).first()
        if not r:
            return
        token = uuid4().hex
        errors = r.errors + (["租约到期"] if r.state == "running" else [])
        changed = c.execute(
            update(tasks)
            .where(
                a.run_id == r.run_id, a.revision_id == r.revision_id, where, a.attempt == r.attempt
            )
            .values(
                state="running",
                token=token,
                until=time + timedelta(seconds=120),
                attempt=r.attempt + 1,
                errors=errors,
            )
        )
        if not changed.rowcount:
            return
        text = c.scalar(select(reviews.c.text).where(reviews.c.id == r.revision_id))
        return token, text, load(c, r.run_id).body["model"]


def finish(db, token, result=None, error=None):
    with db.begin() as c:
        a = tasks.c
        row = c.execute(select(tasks).where(a.token == token, a.state == "running")).first()
        if not row:
            return False
        return bool(
            c.execute(
                update(tasks)
                .where(a.token == token, a.state == "running", a.until > now())
                .values(
                    result=result,
                    state="failed" if error else "done",
                    errors=row.errors + ([error] if error else []),
                    token=None,
                    until=None,
                )
            ).rowcount
        )


def step(db):
    job = claim(db)
    if not job:
        return False
    token, text, model = job
    try:
        doc = (rules if model == "rules" else local)(text)
    except (ValueError, OSError, KeyError, IndexError, RuntimeError) as e:
        finish(db, token, error=type(e).__name__)
    else:
        finish(db, token, doc)
    return True


def control(c, key, action):
    a = tasks.c
    load(c, key, "semantic")
    q = update(tasks).where(a.run_id == key)
    if action == "cancel":
        q = q.where(a.state.in_(["waiting", "running"])).values(
            state="cancelled", token=None, until=None
        )
    elif action == "retry":
        q = q.where(a.state.in_(["cancelled", "failed"]), a.attempt < 3).values(state="waiting")
    else:
        raise ValueError("未知操作")
    return c.execute(q).rowcount


def progress(c, key):
    load(c, key, "semantic")
    a = tasks.c
    return dict(
        c.execute(select(a.state, func.count()).where(a.run_id == key).group_by(a.state)).all()
    )


def publish(c, key, partial=False, include_candidates=False):
    run = load(c, key, "semantic")
    log = history(c, key)
    human = choices(log)
    data = {}
    for r in c.execute(select(tasks).where(tasks.c.run_id == key)):
        if r.state != "done" and not partial:
            raise ValueError("尚未全部成功，请明确确认部分发布")
        rid = str(r.revision_id)
        h = human.get(rid)
        data[rid] = {
            "state": r.state,
            "errors": r.errors,
            "prediction": r.result,
            "human": h if isinstance(h, dict) else None,
        }
    # 候选可单查，未批准自动发布时不用模型补齐人工视图。
    return store(
        c,
        run.snapshot_id,
        "release",
        {
            "run": key,
            "cutoff": len(log),
            "policy": "allow" if include_candidates else "human",
            "data": data,
        },
    )


def project(c, s, qry, *, legacy=False):
    data = load(c, s.release, "release", s.snapshot_id).body
    details = {}
    ids = []
    count = {
        "H": 0,
        "D": 0,
        "C": 0,
        "done": 0,
        "failed": 0,
        "reviewed": 0,
        "uncertain": 0,
        "pending": 0,
    }
    for row in c.execute(qry):
        d = data["data"][str(row.id)]
        pred, h = d["prediction"], d["human"]
        doc = pred if s.view == "prediction" else h
        if s.view == "merged" and not h and data["policy"] == "allow":
            doc = pred
        count["H"] += 1
        count["done"] += int(d["state"] == "done")
        count["failed"] += int(d["state"] == "failed")
        count["reviewed"] += int(bool(h))
        count["pending"] += int(d["state"] not in ["done", "failed"])
        implied = {
            "高星投诉": ("投诉", {4, 5}),
            "低星表扬": ("表扬", {1, 2}),
            "无星投诉": ("投诉", {None}),
        }
        intent, allowed = implied.get(s.flag, (s.intent or ("" if s.topic else "投诉"), None))
        hit = decision(doc, s.topic, intent)
        flags = list(doc["flags"]) if doc else []
        if doc:
            for flag, (target, stars) in implied.items():
                if row.rating in stars and decision(doc, intent=target):
                    flags.append(flag)
            if decision(doc) and decision(doc, intent="表扬"):
                flags.append("混合")
            # 无法归类的意见不能用另一个主题的结论补齐。
            if s.topic and not any(o["topic"] == s.topic for o in doc["opinions"]):
                hit = None
            if allowed is not None:
                if row.rating not in allowed:
                    hit = False
            elif s.flag:
                if s.flag not in flags:
                    hit = False
                elif not (s.topic or s.intent):
                    hit = True
        # 仅供旧冻结记录按发布时的口径校验，不能从公开筛选传入。
        if legacy:
            hit = decision(doc, s.topic, s.intent or ("" if s.topic else "投诉"))
            if doc and s.flag:
                if not (s.topic or s.intent):
                    hit = s.flag in flags
                elif s.flag not in flags:
                    hit = False
                if allowed is not None and decision(doc, intent=intent) is None:
                    hit = None
        count["D"] += int(hit is not None)
        count["uncertain"] += int(hit is None and bool(doc))
        count["C"] += int(bool(hit))
        details[row.id] = {
            "state": d["state"],
            "doc": doc,
            "flags": flags,
            "source": ("人工" if h and s.view != "prediction" else "候选" if doc else "未审"),
            "errors": d["errors"],
        }
        if hit or not (s.intent or s.flag or s.topic):
            ids.append(row.id)
    count["unknown"] = count["H"] - count["D"]
    count["rate"] = round(100 * count["C"] / count["D"], 2) if count["D"] else None
    return count, details, ids
