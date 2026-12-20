from datetime import UTC, datetime
from uuid import uuid4

from fastapi.encoders import jsonable_encoder
from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError

from .storage.schema import actions, artifacts, items


def now():
    return datetime.now(UTC).replace(tzinfo=None)


def store(c, snapshot, kind, data):
    key = uuid4().hex
    body = jsonable_encoder(data)
    c.execute(
        insert(artifacts).values(id=key, snapshot_id=snapshot, kind=kind, created=now(), body=body)
    )
    return key


def load(c, key, kind=None, snapshot=None):
    row = c.execute(select(artifacts).where(artifacts.c.id == key)).one_or_none()
    if (
        not row
        or (kind and row.kind != kind)
        or (snapshot is not None and (snapshot <= 0 or snapshot != row.snapshot_id))
    ):
        raise ValueError("分析类型或快照不匹配")
    return row


def history(c, key):
    return [
        dict(r)
        for r in c.execute(
            select(actions).where(actions.c.owner == key).order_by(actions.c.seq)
        ).mappings()
    ]


def decide(c, owner, snapshot, seq, key, ids, decision, reason, operator="本机"):
    record = load(c, owner, None, snapshot)
    if (
        record.kind not in ("semantic", "quality")
        or not key
        or len(key) > 80
        or not ids
        or not reason.strip()
    ):
        raise ValueError("需要审核对象、请求键和理由")
    valid = set(c.scalars(select(items.c.revision_id).where(items.c.snapshot_id == snapshot)))
    ids = sorted(set(ids))
    if record.kind == "quality":
        valid &= {i for g in record.body["groups"] for i in g["members"]}
        if decision not in ("保留", "排除", "暂缓", "撤销"):
            raise ValueError("无效决定")
    else:
        if len(ids) != 1:
            raise ValueError("语义逐条审核")
        if decision != "撤销":
            from .language import Opinion, annotate, flags
            from .storage.schema import reviews

            text = c.scalar(select(reviews.c.text).where(reviews.c.id == ids[0]))
            if not text or not isinstance(decision, list) or not decision:
                raise ValueError("请提供有效意见")
            ops = [Opinion.model_validate(o) for o in decision]
            for op in ops:
                first = text.find(op.quote)
                if first < 0 or first != text.rfind(op.quote):
                    raise ValueError("请引用能唯一定位的连续原文，重复短语请补充上下文。")
            decision = {
                "opinions": [annotate(text, o, text.index(o.quote)) for o in ops],
                "flags": flags(text),
            }
    if not set(ids) <= valid:
        raise ValueError("成员越界")
    body = {
        "ids": ids,
        "decision": decision,
        "reason": reason,
        "operator": operator,
        "expected": seq,
    }
    prev = history(c, owner)
    for r in prev:
        if r["key"] == key:
            if r["body"] != body:
                raise ValueError("同键不同参数")
            return r["seq"]
    if len(prev) != seq:
        raise ValueError("决定已更新，请刷新")
    if decision == "撤销" and any(choices(prev).get(str(i)) in (None, "撤销") for i in ids):
        raise ValueError("无决定可撤销")
    try:
        with c.begin_nested():
            c.execute(
                insert(actions).values(owner=owner, seq=seq + 1, key=key, body=body, created=now())
            )
    except IntegrityError:
        prior = next((r for r in history(c, owner) if r["key"] == key and r["body"] == body), None)
        if prior:
            return prior["seq"]
        raise ValueError("审核冲突") from None
    return seq + 1


def choices(log):
    return {str(i): entry["body"]["decision"] for entry in log for i in entry["body"]["ids"]}
