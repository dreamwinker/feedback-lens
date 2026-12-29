"""One local workspace. The session owns a request, the completed run identifies the result."""

from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from feedback_lens.agent.conversation import checked_state, verified_run
from feedback_lens.ingest.parse import digest
from feedback_lens.records import now
from feedback_lens.storage.schema import jobs, report_tasks, reports
from feedback_lens.storage.schema import report_requests as registry

from .archive import FORMAT, capture, rebuild, require
from .service import generate


class RequestInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    contract: Literal["a7.4"]
    session_id: str = Field(pattern="^[a-f0-9]{32}$")
    run_id: str = Field(pattern="^[a-f0-9]{32}$")
    operation_key: str = Field(pattern="^[a-zA-Z0-9_-]{1,80}$")
    format: Literal["a7.4.md.v1"] = FORMAT


def describe(c, row):
    # One statement snapshot even if a worker commits during receipt recovery.
    current = c.execute(
        select(
            registry.c.state,
            registry.c.error,
            jobs.c.status,
            jobs.c.error.label("job_error"),
            reports.c.id.label("rid"),
        )
        .select_from(
            registry.outerjoin(jobs, jobs.c.task_id == registry.c.task_id).outerjoin(
                reports, reports.c.task_id == registry.c.task_id
            )
        )
        .where(registry.c.task_id == row.task_id)
    ).one()
    state, error, rid = current.state, current.error, current.rid
    if row.mode == "async":
        require(current.status is not None, "缺少队列记录")
        state, error = current.status, current.job_error
    require((state == "completed") == bool(rid), "报告与任务状态冲突")
    return {
        "status": state,
        "task_id": row.task_id,
        "source_run_id": row.run_id,
        "session_id": row.session_id,
        "report_id": rid,
        "input_digest": row.summary,
        "mode": row.mode,
        "error": error,
        "download": f"/reports/{rid}/markdown" if rid else None,
    }


def lookup(c, key, sid, run_id=None):
    row = c.execute(select(registry).where(registry.c.operation_key == key)).first()
    if row and (row.session_id != sid or (run_id and row.run_id != run_id)):
        raise HTTPException(409, "请求键已绑定其他会话或完成轮")
    return row


def register(c, req, mode):
    sid = req.session_id
    previous = lookup(c, req.operation_key, sid, req.run_id)
    if previous:
        return describe(c, previous)
    state = checked_state(c, sid, lock=True)
    previous = lookup(c, req.operation_key, sid, req.run_id)
    if previous:
        return describe(c, previous)
    run = verified_run(c, sid, state)
    if (
        not run
        or run["run_id"] != req.run_id
        or not run.get("origin_key")
        or run["origin_key"] != state["focus"].get("origin_key")
    ):
        raise HTTPException(409, "仅可使用本会话当前已核验的完成轮，请重新查询")
    existing = c.execute(select(registry).where(registry.c.run_id == req.run_id)).first()
    if existing:
        raise HTTPException(409, "同一完成轮已有任务 " + existing.task_id + "，请按原键查询")
    tid = uuid4().hex
    data = capture(c, tid, run)
    c.execute(
        insert(report_tasks).values(
            id=tid,
            run_id=req.run_id,
            inputs=data,
            snapshot_id=data["scope"]["snapshot_id"],
            status="queued",
            created_utc=now(),
        )
    )
    c.execute(
        insert(registry).values(
            operation_key=req.operation_key,
            task_id=tid,
            run_id=req.run_id,
            session_id=sid,
            summary=digest(data),
            mode=mode,
            state="queued",
        )
    )
    if mode == "async":
        c.execute(insert(jobs).values(task_id=tid, status="queued", attempts=0, updated_utc=now()))
    return None


def locked(c, req):
    c.execute(
        update(registry)
        .where(registry.c.operation_key == req.operation_key)
        .values(state=registry.c.state)
    )
    row = lookup(c, req.operation_key, req.session_id, req.run_id)
    if not row:
        raise HTTPException(404, "没有已受理的请求")
    return row


def finish_sync(db, req, *, retry=False):
    with db.begin() as c:
        row = locked(c, req)
        if row.mode != "sync" or row.state not in ({"queued", "failed"} if retry else {"queued"}):
            return describe(c, row)
        # A savepoint discards partially inserted body and references before failure is recorded.
        try:
            with c.begin_nested():
                generate(c, row.task_id)
        except (SQLAlchemyError, ValueError, OSError, RuntimeError):
            c.execute(
                update(registry)
                .where(registry.c.task_id == row.task_id)
                .values(state="failed", error="生成失败，请检查冻结依赖后按原请求重试")
            )
        return describe(c, lookup(c, req.operation_key, req.session_id))


def submit(db, req, mode):
    try:
        with db.begin() as c:
            replay = register(c, req, mode)
            if replay:
                return replay
            if mode == "async":
                return describe(c, lookup(c, req.operation_key, req.session_id))
    except IntegrityError:
        with db.connect() as c:
            row = lookup(c, req.operation_key, req.session_id, req.run_id)
            if row:
                return describe(c, row)
        raise HTTPException(409, "报告请求冲突，请查询原任务") from None
    return finish_sync(db, req)


def retry(db, tid, req):
    with db.begin() as c:
        row = locked(c, req)
        if tid != row.task_id:
            raise HTTPException(409, "重试任务与原键不符")
        if row.mode == "async":
            result = describe(c, row)
            if result["status"] != "failed":
                raise HTTPException(409, "仅允许重试已失败任务")
            task = c.execute(select(report_tasks).where(report_tasks.c.id == tid)).one()
            require(row.summary == digest(task.inputs), "冻结摘要不符")
            rebuild(c, tid, task.inputs)
            changed = c.execute(
                update(jobs)
                .where(jobs.c.task_id == tid, jobs.c.status == "failed")
                .values(status="queued", updated_utc=now(), error=None)
            )
            if not changed.rowcount:
                raise HTTPException(409, "任务状态已变化")
            c.execute(
                update(registry).where(registry.c.task_id == tid).values(state="queued", error=None)
            )
            return describe(c, row)
    return finish_sync(db, req, retry=True)


def from_chat(db, sid, turn):
    if turn.analysis or turn.confirmed or turn.quality_run or turn.quality_groups:
        raise HTTPException(409, "生成报告不能修改范围")
    with db.connect() as c:
        state = checked_state(c, sid)
    if turn.generation is not None and turn.generation != state["generation"]:
        raise HTTPException(409, "会话已更新")
    rid = state["completed_id"]
    result = {
        "kind": "a7.4",
        "generation": state["generation"],
        "session_id": sid,
        "question": turn.question,
        "tools": [],
        "action": "generate_report",
    }
    if not rid:
        return dict(
            result,
            status="needs_input",
            answer=(
                "没有当前可用的完成轮。" + state["constraint"]["message"]
                if state.get("constraint")
                else "没有当前可用的完成轮，请先补齐条件并重新查询。"
            ),
        )
    req = RequestInput(
        contract="a7.4",
        session_id=sid,
        run_id=rid,
        operation_key=turn.operation_key or digest([sid, rid, FORMAT]),
    )
    receipt = submit(db, req, "sync")
    return dict(
        result,
        **{k: v for k, v in receipt.items() if k != "session_id"},
        operation_key=req.operation_key,
        answer="报告已生成，冻结编号 " + receipt["report_id"]
        if receipt["report_id"]
        else "报告状态 " + receipt["status"],
    )
