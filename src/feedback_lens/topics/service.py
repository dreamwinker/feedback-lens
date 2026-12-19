"""只有显式审核能创建新标签。结果永久绑定一次快照和一次来源版本。"""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import insert, select, update

from feedback_lens.analytics.compare import Scope, compare, label_for, selected
from feedback_lens.ingest.parse import digest, require_no_contact
from feedback_lens.storage.schema import analyses, assignments, items

from .discovery import discover
from .lexical import UNKNOWN
from .search import rank


def records(conn, scope, *, version="", issue="", revision=None):
    if version and version not in scope.versions:
        raise ValueError("版本超出对比范围")
    s = selected(conn, scope).c
    stmt = select(
        s.id, s.external_id, s.version, s.platform, s.posted_at, s.text, s.main_issue
    ).where(s.version.in_(scope.versions), s.rating.in_([1, 2]))
    if version:
        stmt = stmt.where(s.version == version)
    if issue:
        stmt = stmt.where(s.main_issue == issue)
    if revision is not None:
        stmt = stmt.where(s.id == revision)
    return [dict(row) for row in conn.execute(stmt.order_by(s.id)).mappings()]


def search(conn, scope, query, mode, version="", issue=""):
    require_no_contact(issue)
    rows = records(conn, scope, version=version, issue=issue)
    label = label_for(conn, scope)
    ranked = rank(query, [r["text"] for r in rows], mode)
    return {
        "label_version": label,
        "eligible": len(rows),
        "evidence_filter_id": digest([scope.model_dump(), label, version, issue, query, mode])[:20],
        "rows": [dict(rows[i], score=score) for i, score in ranked],
    }


def propose(conn, scope, method):
    rows = records(conn, scope, issue=UNKNOWN)
    if not rows:
        raise ValueError("当前范围没有未分类低分原文。")
    result = discover([r["text"] for r in rows], method)
    ids = [r["id"] for r in rows]
    pool = [ids[i] for i in result.pop("pool")]
    clusters = result["clusters"]
    for group in clusters["groups"]:
        group["members"] = [pool[i] for i in group["members"]]
        group["representative"] = pool[group["representative"]]
        if group["nearest_other"] is not None:
            group["nearest_other"] = pool[group["nearest_other"]]
    clusters["noise"] = [pool[i] for i in clusters["noise"]]
    result["ids"] = ids
    run_id = "a3-" + uuid4().hex
    conn.execute(
        insert(analyses).values(
            id=run_id,
            snapshot_id=scope.snapshot_id,
            source_label=label_for(conn, scope),
            scope=scope.model_dump(mode="json"),
            method=method,
            proposal=result,
            status="pending",
            created_utc=datetime.now(UTC).replace(tzinfo=None),
        )
    )
    return analysis(conn, run_id)


def analysis(conn, run_id):
    record = conn.execute(select(analyses).where(analyses.c.id == run_id)).mappings().one_or_none()
    if not record:
        raise ValueError("找不到审核记录")
    scope = Scope.model_validate(record["scope"])
    if label_for(conn, scope) != record["source_label"]:
        raise ValueError("来源标签不一致")
    rows = records(conn, scope, issue=UNKNOWN)
    if [r["id"] for r in rows] != record["proposal"]["ids"]:
        raise ValueError("原文范围已变化，请重新分析")
    return {**record, "rows": rows}


def decide(conn, run_id, decision, edits):
    """先原子领取审核权，再在同一事务内复制标签、替换、回算；异常即回滚。"""
    record = analysis(conn, run_id)
    if record["status"] != "pending":
        raise ValueError("本次分析已经审核")
    if decision not in ("published", "rejected") or bool(edits) != (decision == "published"):
        raise ValueError("发布需选择原文；拒绝不能携带修改")
    for edit in edits:
        require_no_contact(edit.issue)
    changes = {edit.revision: edit.issue for edit in edits}
    if len(changes) != len(edits) or not changes.keys() <= set(record["proposal"]["ids"]):
        raise ValueError("修订重复或超出候选范围")
    if UNKNOWN in changes.values():
        raise ValueError("未选择的记录将继续保留未分类")
    now = datetime.now(UTC).isoformat()
    claimed = conn.execute(
        update(analyses)
        .where(analyses.c.id == run_id, analyses.c.status == "pending")
        .values(
            status=decision,
            decision={"utc": now, "changes": {str(k): v for k, v in changes.items()}},
        )
    )
    if not claimed.rowcount:
        raise ValueError("本次分析已经审核")
    if decision == "rejected":
        return {"status": decision}
    scope = Scope.model_validate(record["scope"])
    old = compare(conn, scope)
    # 完整复制快照（包括此次平台、日期以外的低分），仅替换批准的主问题。
    a = assignments.c
    source = conn.execute(
        select(a.revision_id, a.main_issue, a.tags)
        .join(items, items.c.revision_id == a.revision_id)
        .where(items.c.snapshot_id == scope.snapshot_id, a.label_version == record["source_label"])
    )
    labels = [
        {
            "revision_id": row.revision_id,
            "label_version": run_id,
            "main_issue": changes.get(row.revision_id, row.main_issue),
            "tags": row.tags,
        }
        for row in source
    ]
    conn.execute(insert(assignments), labels)
    target = scope.model_copy(update={"label_version": run_id})
    new = compare(conn, target)
    if new["groups"] != old["groups"] or new["delta"] != old["delta"]:
        raise ValueError("发布前后分母或低分变化，已中止")
    return {"status": decision, "label_version": run_id, "before": old, "after": new}
