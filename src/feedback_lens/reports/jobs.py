"""按领取标识隔离迟到的执行者。所有时间为同一台机器上的 UTC。"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import and_, insert, or_, select, update

from feedback_lens.storage.schema import jobs, report_requests, report_tasks, reports

from .service import facts, freeze, persist


def now():
    return datetime.now(UTC).replace(tzinfo=None)


def enqueue(conn, request):
    tid = freeze(conn, request)
    conn.execute(insert(jobs).values(task_id=tid, status="queued", attempts=0, updated_utc=now()))
    return {"task_id": tid, "status": "queued"}


def listing():
    return (
        select(
            jobs.c.task_id,
            jobs.c.status,
            jobs.c.attempts,
            jobs.c.updated_utc,
            jobs.c.error,
            reports.c.id.label("report_id"),
            report_tasks.c.created_utc,
            report_tasks.c.inputs["scope"].label("scope"),
        )
        .select_from(
            jobs.join(report_tasks).outerjoin(reports, reports.c.task_id == jobs.c.task_id)
        )
        .order_by(report_tasks.c.created_utc.desc())
    )


def status(conn, tid):
    row = conn.execute(listing().where(jobs.c.task_id == tid)).mappings().one_or_none()
    if not row:
        raise HTTPException(404, "找不到后台任务")
    return dict(row)


def claim(db):
    stamp = now()
    available = or_(
        jobs.c.status == "queued", and_(jobs.c.status == "running", jobs.c.lease_until <= stamp)
    )
    with db.begin() as conn:
        tid = conn.scalar(
            select(jobs.c.task_id).where(available).order_by(jobs.c.updated_utc).limit(1)
        )
        if not tid:
            return None
        token = uuid4().hex
        result = conn.execute(
            update(jobs)
            .where(jobs.c.task_id == tid, available)
            .values(
                status="running",
                token=token,
                lease_until=stamp + timedelta(seconds=60),
                updated_utc=stamp,
                attempts=jobs.c.attempts + 1,
            )
        )
        if not result.rowcount:
            return None
    # Validate after releasing the writer lock. A concurrent cancellation still wins.
    try:
        with db.connect() as conn:
            if conn.scalar(
                select(report_requests.c.task_id).where(report_requests.c.task_id == tid)
            ):
                task = conn.execute(select(report_tasks).where(report_tasks.c.id == tid)).one()
                facts(conn, task)
    except (KeyError, TypeError, ValueError) as exc:
        with db.begin() as conn:
            terminal(conn, tid, owned(token), "failed", "领取失败，请核对冻结输入和依赖。")
        raise ValueError("领取时冻结输入核验失败") from exc
    return tid, token


def terminal(conn, tid, condition, state, error=None):
    result = conn.execute(
        update(jobs)
        .where(jobs.c.task_id == tid, condition)
        .values(status=state, token=None, lease_until=None, error=error, updated_utc=now())
    )
    if result.rowcount:
        conn.execute(
            update(report_requests)
            .where(report_requests.c.task_id == tid)
            .values(state=state, error=error)
        )
    return result.rowcount == 1


def cancel(conn, tid):
    if not terminal(conn, tid, jobs.c.status.in_(["queued", "running"]), "cancelled"):
        if conn.scalar(select(report_requests.c.task_id).where(report_requests.c.task_id == tid)):
            return status(conn, tid)
        raise HTTPException(409, "任务已结束或不存在")
    return status(conn, tid)


def owned(token):
    return (jobs.c.status == "running") & (jobs.c.token == token) & (jobs.c.lease_until > now())


def execute(db, tid, token):
    try:
        # 计算阶段不持有写锁，允许取消或超时后接管。
        with db.connect() as conn:
            task = conn.execute(select(report_tasks).where(report_tasks.c.id == tid)).one()
            data = facts(conn, task)
        with db.begin() as conn:
            if not terminal(conn, tid, owned(token), "completed"):
                return False
            if "input_digest" in data:
                current = conn.execute(
                    select(report_tasks).where(report_tasks.c.id == tid).with_for_update()
                ).one()
                if (
                    current.inputs != task.inputs
                    or current.run_id != task.run_id
                    or current.snapshot_id != task.snapshot_id
                ):
                    raise ValueError("受理输入已变化")
            persist(conn, data)
            return True
    except Exception:
        with db.begin() as conn:
            if not terminal(conn, tid, owned(token), "failed", "生成失败，请检查数据和引用。"):
                return False
        raise
