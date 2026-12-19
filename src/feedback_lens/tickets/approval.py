"""一次明确决定与本地回执在同一个事务提交。"""

from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import Field, PositiveInt, StrictBool, model_validator
from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError

from feedback_lens.ingest.parse import digest
from feedback_lens.reports.service import read, verify
from feedback_lens.storage.schema import decisions, drafts, tickets

from .service import Input, conflict, load, now, pending, validate


class Decision(Input):
    version: PositiveInt
    operation_key: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    decision: Literal["approved", "rejected", "linked"]
    ticket_id: str | None = Field(default=None, pattern="^[a-f0-9]{32}$")
    confirmed: StrictBool

    @model_validator(mode="after")
    def check_target(self):
        if not self.confirmed or (self.decision == "linked") != (self.ticket_id is not None):
            raise ValueError("请确认决定并检查关联目标")
        return self


def replay(conn, key, summary):
    previous = conn.execute(select(decisions).where(decisions.c.operation_key == key)).one_or_none()
    if not previous:
        return None
    if previous.summary != summary:
        raise HTTPException(409, "该操作键已用于不同请求")
    return previous.receipt


def decide(db, did, body):
    key = body.operation_key
    summary = digest([did, body.model_dump(exclude={"operation_key"})])
    with db.connect() as conn:
        receipt = replay(conn, key, summary)
        if receipt:
            return receipt

    try:
        with db.begin() as conn:
            changed = conn.execute(
                update(drafts)
                .where(pending(did, body.version))
                .values(status=body.decision, updated_utc=now())
            )
            if not changed.rowcount:
                # 在等待另一事务提交期间，同键请求可能已成功。
                receipt = replay(conn, key, summary)
                if receipt:
                    return receipt
                conflict(conn, did)
            row = load(conn, did)
            target = body.ticket_id
            if body.decision != "rejected":
                report = read(conn, row.report_id)
                verify(conn, row.report_id)
                validate(report, row.issue, row.content)
                app = report["app"]
                if target:
                    if conn.scalar(select(tickets.c.app).where(tickets.c.id == target)) != app:
                        raise ValueError("只能关联同一应用的已有工单")
                else:
                    target = uuid4().hex
                    conn.execute(
                        insert(tickets).values(id=target, draft_id=did, app=app, created_utc=now())
                    )
            receipt = {
                "operation_key": key,
                "draft_id": did,
                "version": row.version,
                "decision": body.decision,
                "ticket_id": target,
                "decided_utc": now().isoformat() + "Z",
            }
            conn.execute(
                insert(decisions).values(
                    operation_key=key,
                    draft_id=did,
                    summary=summary,
                    decision=body.decision,
                    ticket_id=target,
                    receipt=receipt,
                )
            )
            return receipt
    except IntegrityError:
        # 不同草稿竞争全局操作键时，先回滚本次写入，再用新事务读胜者。
        with db.connect() as conn:
            receipt = replay(conn, key, summary)
            if receipt:
                return receipt
        raise
