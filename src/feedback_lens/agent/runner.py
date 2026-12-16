"""一次请求内完成短查询。模型无数据库句柄，工具只调用已登记的查询。"""

from datetime import UTC, datetime
from time import perf_counter
from uuid import uuid4

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import ValidationError
from sqlalchemy import event, insert, select, text, update
from sqlalchemy.exc import SQLAlchemyError

from feedback_lens.analytics.compare import catalog, compare, evidence
from feedback_lens.ingest.parse import redact
from feedback_lens.storage.schema import runs, sessions, tool_calls

from .plan import Clarify, MissingScope, Proposal, QueryPlan, explicit_action, issue_in, resolve

BUDGET = 8


def describe(metrics):
    a, b = metrics["groups"]
    if metrics["delta"] is None:
        return "低分率差值不可计算。" + "。".join(metrics["warnings"])

    def group(g):
        return f"{g['version']} 版 {g['low']}/{g['rated']}（{g['rate']}%）"

    return f"低分率从 {group(a)} 到 {group(b)}，变化 {metrics['delta']:+g} 个百分点。"


def explain_delta(metrics):
    if not metrics["checked"] or not metrics["summary"]:
        return "当前没有可排序的主问题，请查看分组计数和样本量。"
    s = metrics["summary"]
    return f"{s['issue']}贡献 {s['change']:+g} 个百分点，其余合计 {s['rest']:+g} 个百分点。"


def cause_answer(conn, turn, previous, parent_id, proposal, result):
    if not previous:
        raise Clarify("请先确认版本和窗口，查询评论后再核验原因。")
    plan, _ = resolve(turn, previous, catalog(conn), proposal)
    if plan != previous:
        raise Clarify("对比范围有变化，请先按新范围查数，再核验原因。")
    parent = conn.scalar(select(runs.c.result).where(runs.c.id == parent_id)) or {}
    if parent.get("status") != "completed" or parent.get("plan") != plan.model_dump(mode="json"):
        raise Clarify("上一轮缺少可核对的结果，请先重新查询。")
    result.update(status="completed", plan=parent["plan"])
    answer = "评论仅能说明关联，无法确认播放器改版造成了变化。请核对播放失败日志、网络与设备分布。"
    quotes = parent.get("evidence")
    if quotes and quotes["rows"]:
        result["reference"] = {
            "run_id": parent_id,
            "evidence_filter_id": quotes["evidence_filter_id"],
            "revision_ids": [r["id"] for r in quotes["rows"][:3]],
        }
        answer = f"上一轮筛选命中 {quotes['total']} 条低分原文。" + answer
    result["answer"] = answer


def run_tools(conn, turn, previous, planner, result, trace, active, parent_id):
    def check_active():
        if not active():
            raise Clarify("该轮查询已取消。")

    def call(name, fn, summary):
        check_active()
        if len(trace) >= BUDGET:
            raise Clarify("工具预算用尽，请缩小问题范围。")
        started = perf_counter()
        step = {"name": name, "summary": {"status": "interrupted"}}
        trace.append(step)
        try:
            output = fn()
            step["summary"] = summary(output)
            return output
        finally:
            step["elapsed_ms"] = round((perf_counter() - started) * 1000)

    q = turn.question
    guard = explicit_action(q)
    started = perf_counter()
    try:
        result["model_requests"] = int(planner.name != "offline-rules")
        proposal = Proposal.model_validate(planner.propose(redact(q)))
    except (OSError, ValidationError, ValueError, RuntimeError):
        result.update(status="failed", answer="模型不可用或输出格式有误。请使用手动筛选与统计表。")
        return
    finally:
        result["model_ms"] = round((perf_counter() - started) * 1000)
    result["proposal"] = proposal.model_dump()
    check_active()
    action = proposal.action
    if guard == "compare" and action != "compare":
        # 显式查询低分率或确认筛选时，只允许基础查数，保留原提议供复核。
        result["correction"] = "按用户明确的查数或筛选要求使用版本对比"
        proposal = proposal.model_copy(update={"action": "compare"})
        action = "compare"
    result["action"] = action
    if guard in ("cause", "evidence", "explain") and action != guard:
        raise Clarify("操作与问题不一致，请明确要查看原文、主问题贡献还是核验原因。")
    if action == "clarify" or (not guard and planner.name == "offline-rules"):
        raise Clarify("请说明要比较低分率、拆解主问题，还是查看低分原文。")
    if action == "cause":
        cause_answer(conn, turn, previous, parent_id, proposal, result)
        return

    pending = None
    if parent_id and not previous and not turn.confirmed:
        parent = conn.scalar(select(runs.c.result).where(runs.c.id == parent_id)) or {}
        pending = parent.get("pending")
    choices = catalog(conn)
    result["choices"] = choices
    plan, version = call(
        "resolve_scope",
        lambda: resolve(turn, previous, choices, proposal, pending),
        lambda pair: pair[0].model_dump(mode="json"),
    )
    result.pop("choices")
    scope = plan.to_scope()
    issue = issue_in(q) if action == "evidence" else ""
    metrics = call(
        "query_metrics",
        lambda: compare(conn, scope),
        lambda m: {"query_id": m["query_id"], "groups": m["groups"], "delta": m["delta"]},
    )
    result.update(
        plan=plan.model_dump(mode="json"),
        scope=scope.model_dump(mode="json"),
        metrics=metrics,
        status="completed",
        answer=describe(metrics),
    )
    if metrics["delta"] is None:
        result["status"] = "insufficient_data"
        return
    if action == "explain":
        result["answer"] += call(
            "explain_delta", lambda: explain_delta(metrics), lambda answer: {"text": answer}
        )
    if action == "evidence":
        quotes = call(
            "find_evidence",
            lambda: evidence(conn, scope, version, issue),
            lambda data: {
                "total": data["total"],
                "filter": data["filter"],
                "evidence_filter_id": data["evidence_filter_id"],
                "revision_ids": [row["id"] for row in data["rows"]],
            },
        )
        result["evidence"] = quotes
        result["answer"] = (
            f"{scope.platform or '全部平台'} · {version or '两版'} · {issue or '全部主问题'}，共 {quotes['total']} 条低分原文。"
        )


def get_run(conn, rid):
    row = conn.execute(select(runs).where(runs.c.id == rid)).one_or_none()
    if row is None:
        raise HTTPException(404, "找不到运行记录")
    trace = conn.execute(
        select(tool_calls.c.name, tool_calls.c.elapsed_ms, tool_calls.c.summary)
        .where(tool_calls.c.run_id == rid)
        .order_by(tool_calls.c.step)
    )
    return {
        **(row.result or {}),
        "run_id": rid,
        "session_id": row.session_id,
        "parent_id": row.parent_id,
        "status": row.status,
        "question": row.question,
        "tools": [dict(t) for t in trace.mappings()],
    }


def execute(db, sid, turn, planner, rid=None):
    rid = rid or uuid4().hex
    with db.begin() as c:
        row = c.execute(select(sessions).where(sessions.c.id == sid)).one_or_none()
        if not row:
            raise HTTPException(404, "会话不存在，请新建对话")
        # 对比最后一轮 ID，阻止同时到达的请求互相覆盖。
        claimed = c.execute(
            update(sessions)
            .where(sessions.c.id == sid, sessions.c.last_run_id == row.last_run_id)
            .values(last_run_id=rid)
        )
        if not claimed.rowcount:
            raise HTTPException(409, "会话已更新，请重试")
        c.execute(
            insert(runs).values(
                id=rid,
                session_id=sid,
                parent_id=row.last_run_id,
                created_utc=datetime.now(UTC).replace(tzinfo=None),
                status="running",
                question=redact(turn.question),
            )
        )

    previous = QueryPlan.model_validate(row.plan) if row.plan else None
    result = {"model": planner.name, "model_requests": 0, "budget": BUDGET}
    trace = []
    templates = []

    def audit(conn, cursor, statement, parameters, context, many):
        if statement.lstrip().upper().startswith("SELECT") and "review_revisions" in statement:
            template = " ".join(statement.split())
            if template not in templates:
                templates.append(template)

    def active():
        with db.connect() as check:
            return check.scalar(select(runs.c.status).where(runs.c.id == rid)) == "running"

    try:
        with db.connect() as c:
            if c.dialect.name == "postgresql":
                c.execute(text("SET TRANSACTION READ ONLY"))
                c.execute(text("SET LOCAL statement_timeout = '5s'"))
            event.listen(c, "before_cursor_execute", audit)
            run_tools(c, turn, previous, planner, result, trace, active, row.last_run_id)
    except Clarify as exc:
        if isinstance(exc, MissingScope):
            result["pending"] = exc.pending
        result.update(status="needs_input", answer=str(exc))
        if trace:
            trace[-1]["summary"] = {"clarification": str(exc)}
    except (SQLAlchemyError, ValueError):
        result.update(status="failed", answer="查询或口径校验失败，请检查数据后重试。")
    result["sql_templates"] = templates
    if "scope" in result:
        result["sql_parameters"] = {
            **result["scope"],
            "end_exclusive": result["plan"]["end_exclusive"],
        }
        if "evidence" in result:
            result["sql_parameters"]["evidence"] = result["evidence"]["filter"]
    result = jsonable_encoder(result)
    with db.begin() as c:
        current = c.scalar(
            select(sessions.c.last_run_id).where(sessions.c.id == sid).with_for_update()
        )
        if current != rid:
            result = {"status": "cancelled", "answer": "新一轮已取代这次查询。"}
        saved = c.execute(
            update(runs)
            .where(runs.c.id == rid, runs.c.status == "running")
            .values(status=result["status"], result=result)
        )
        if saved.rowcount:
            if trace:
                c.execute(
                    insert(tool_calls),
                    [{"run_id": rid, "step": i, **step} for i, step in enumerate(trace, 1)],
                )
            if result["status"] in ("completed", "insufficient_data") and result.get("plan"):
                c.execute(update(sessions).where(sessions.c.id == sid).values(plan=result["plan"]))
        return get_run(c, rid)
