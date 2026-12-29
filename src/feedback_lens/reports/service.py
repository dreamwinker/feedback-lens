from datetime import UTC, datetime
from hashlib import sha256
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import insert, select, update

from feedback_lens.analytics.compare import Scope, compare
from feedback_lens.ingest.parse import SHANGHAI, digest, require_no_contact
from feedback_lens.storage.schema import (
    batches,
    report_evidence,
    report_requests,
    report_tasks,
    reports,
    search_results,
    snapshots,
)

from .archive import FORMAT, rebuild, require
from .markdown import render
from .review_markdown import render_review
from .sources import RunInput, canonical, freeze_sources, from_run, resolve_sources


def freeze(conn, request):
    rid = None
    if isinstance(request, RunInput):
        rid = request.run_id
        scope, selections, metrics = from_run(conn, rid)
    else:
        scope = request.scope
        if not scope.label_version:
            raise ValueError("发现页必须明确指定标签版本")
        selections = request.sources
        metrics = compare(conn, scope)
    for item in metrics["issues"]:
        require_no_contact(item["issue"])
    normalized = canonical(conn, scope)
    inputs = {
        "scope": normalized,
        "original": scope.model_dump(mode="json"),
        "metrics": metrics,
        "sources": freeze_sources(conn, normalized, selections),
    }
    tid = uuid4().hex
    conn.execute(
        insert(report_tasks).values(
            id=tid,
            run_id=rid,
            snapshot_id=scope.snapshot_id,
            status="queued",
            inputs=inputs,
            created_utc=datetime.now(UTC).replace(tzinfo=None),
        )
    )
    return tid


def facts(conn, task):
    inputs = task.inputs
    if inputs.get("format") == FORMAT:
        registration = conn.execute(
            select(report_requests).where(report_requests.c.task_id == task.id)
        ).first()
        require(
            registration
            and registration.summary == digest(inputs)
            and task.run_id == registration.run_id == inputs["run_id"]
            and task.snapshot_id == inputs["scope"]["snapshot_id"]
            and registration.session_id == inputs["session_id"],
            "受理记录或输入摘要不一致",
        )
        return rebuild(conn, task.id, inputs)
    if "format" in inputs:
        raise ValueError("冻结格式未知")
    original = Scope.model_validate(inputs["original"])
    if task.snapshot_id != original.snapshot_id or canonical(conn, original) != inputs["scope"]:
        raise ValueError("标签或范围不一致")
    # compare 从底层计数重算，内部用 Fraction 闭合，不相加页面舍入值。
    metrics = compare(conn, original)

    def stable(m):
        return dict(m, platforms=sorted(m["platforms"], key=lambda row: row["platform"]))

    if stable(metrics) != stable(inputs["metrics"]):
        raise ValueError("查询、分母或主问题贡献与原结果不一致")
    metrics = inputs["metrics"]
    batch = conn.execute(
        select(batches).join(snapshots).where(snapshots.c.id == task.snapshot_id)
    ).one()
    cutoff = batch.created_utc.replace(tzinfo=UTC).astimezone(SHANGHAI).isoformat()
    sources, citations = resolve_sources(conn, inputs)
    return {
        "task_id": task.id,
        "run_id": task.run_id,
        "scope": inputs["scope"],
        "app": batch.app,
        "channel": batch.channel,
        "cutoff": cutoff,
        "metrics": metrics,
        "sources": sources,
        "citations": citations,
    }


def generate(conn, tid):
    task = conn.execute(select(report_tasks).where(report_tasks.c.id == tid)).one()
    if task.status != "queued":
        raise ValueError("任务已完成")
    return persist(conn, facts(conn, task))


def persist(conn, data):
    tid = data["task_id"]
    rid = uuid4().hex
    modern = "input_digest" in data
    data.update(
        id=rid, template=FORMAT if modern else "v1", created_at=datetime.now(UTC).isoformat()
    )
    markdown = render_review(data) if modern else render(data)
    if modern:
        data["sha256"] = sha256(markdown.encode()).hexdigest()
        conn.execute(
            update(report_requests)
            .where(report_requests.c.task_id == tid)
            .values(state="completed", error=None)
        )
        for ref in data["citations"]:
            conn.execute(
                insert(search_results).values(
                    id=ref["search_id"],
                    snapshot_id=ref["snapshot_id"],
                    created_utc=datetime.now(UTC).replace(tzinfo=None),
                    payload={"format": FORMAT, "reference": ref},
                )
            )
    citations = data.pop("citations")
    data["checksum"] = digest([data, citations, markdown])
    conn.execute(insert(reports).values(id=rid, task_id=tid, data=data, markdown=markdown))
    if citations:
        conn.execute(
            insert(report_evidence),
            [
                {
                    "report_id": rid,
                    "position": i,
                    "search_id": q["search_id"],
                    "revision_id": q["id"],
                    "detail": q,
                }
                for i, q in enumerate(citations)
            ],
        )
    changed = conn.execute(
        update(report_tasks)
        .where(report_tasks.c.id == tid, report_tasks.c.status == "queued")
        .values(status="completed")
    )
    if changed.rowcount != 1:
        raise ValueError("任务状态已变化")
    return dict(data, markdown=markdown, citations=citations)


def read(conn, rid):
    row = conn.execute(select(reports).where(reports.c.id == rid)).one_or_none()
    if not row:
        raise HTTPException(404, "找不到报告")
    citations = []
    for item in conn.execute(
        select(report_evidence)
        .where(report_evidence.c.report_id == rid)
        .order_by(report_evidence.c.position)
    ):
        if (
            not isinstance(item.detail, dict)
            or item.search_id != item.detail.get("search_id")
            or item.revision_id != item.detail.get("id")
        ):
            raise ValueError("证据关联已变化")
        if row.data.get("template") == FORMAT:
            original = conn.execute(
                select(search_results).where(search_results.c.id == item.search_id)
            ).first()
            require(
                original
                and original.snapshot_id == item.detail["snapshot_id"]
                and original.payload == {"format": FORMAT, "reference": item.detail}
                and item.position == len(citations),
                "引用来源或顺序发生变化",
            )
        citations.append(item.detail)
    content = row.data.copy()
    checksum = content.pop("checksum")
    if (
        content["id"] != rid
        or row.task_id != content["task_id"]
        or digest([content, citations, row.markdown]) != checksum
    ):
        raise ValueError("保存的报告、证据或导出内容不一致")
    return dict(row.data, citations=citations, markdown=row.markdown)


def verify(conn, rid):
    saved = read(conn, rid)
    task = conn.execute(select(report_tasks).where(report_tasks.c.id == saved["task_id"])).one()
    expected = facts(conn, task)
    if saved["template"] == FORMAT:
        require(
            all(saved[k] == v for k, v in expected.items())
            and render_review(saved) == saved["markdown"]
            and sha256(saved["markdown"].encode()).hexdigest() == saved["sha256"],
            "复算与冻结报告不一致",
        )
        return {
            "verified": True,
            "report_id": rid,
            "sha256": saved["sha256"],
            "members": task.inputs["results"]["context_details"]["members"],
            "metrics": expected["metrics"],
            "citations": expected["citations"],
            "differences": [],
        }
    if any(saved[k] != v for k, v in expected.items()) or render(saved) != saved["markdown"]:
        raise ValueError("历史报告与复算不一致")
    return {"verified": True, "report_id": rid}
