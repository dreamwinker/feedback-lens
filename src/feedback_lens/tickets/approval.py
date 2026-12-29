"""一次明确决定与本地回执在同一个事务提交。"""

from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import Field, PositiveInt, StrictBool, model_validator
from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError

from feedback_lens.ingest.parse import digest
from feedback_lens.reports.service import read, verify
from feedback_lens.storage.schema import decisions, drafts, ticket_targets, tickets

from .service import (
    Input,
    conflict,
    content_key,
    existing_target,
    load,
    now,
    pending,
    topic,
    validate,
)


class Decision(Input):
    version: PositiveInt
    content_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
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
    payload = body.model_dump(exclude={"operation_key"})
    if body.content_digest is None:
        payload.pop("content_digest")
    summary = digest([did, payload])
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
            report = read(conn, row.report_id)
            modern = "input_digest" in report
            if modern and body.content_digest != content_key(row):
                raise HTTPException(409, "草稿内容或引用已改变，请重新核对")
            if body.decision != "rejected":
                verify(conn, row.report_id)
                validate(report, row.issue, row.content)
                app = report["app"]
                existing = existing_target(conn, report, row.issue) if modern else None
                if existing and existing != target:
                    raise HTTPException(
                        409, "同报告同主题已有工单 " + existing + "，需人工确认关联"
                    )
                if target:
                    if conn.scalar(select(tickets.c.app).where(tickets.c.id == target)) != app:
                        raise ValueError("只能关联同一应用的已有工单")
                else:
                    target = uuid4().hex
                    conn.execute(
                        insert(tickets).values(id=target, draft_id=did, app=app, created_utc=now())
                    )
                if modern and not existing:
                    conn.execute(
                        insert(ticket_targets).values(
                            report_id=row.report_id,
                            topic_id=topic(report, row.issue)["topic_id"],
                            ticket_id=target,
                        )
                    )
            receipt = {
                "operation_key": key,
                "draft_id": did,
                "version": row.version,
                "decision": body.decision,
                "ticket_id": target,
                "decided_utc": now().isoformat() + "Z",
            }
            if modern:
                receipt["content_digest"] = body.content_digest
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
            loser = load(conn, did)
            report = read(conn, loser.report_id)
            if "input_digest" in report:
                winner = existing_target(conn, report, loser.issue)
                if winner:
                    raise HTTPException(
                        409, "同报告同主题已有工单 " + winner + "，本草稿仍待确认"
                    ) from None
        raise
