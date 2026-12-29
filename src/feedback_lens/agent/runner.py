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

from .plan import (
    Clarify,
    MissingScope,
    Proposal,
    QueryPlan,
    check_platform_exclusion,
    evidence_filters,
    explicit_action,
    parse_request,
    resolve,
)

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


def quote_summary(data):
    return {
        "total": data["total"],
        "filter": data["filter"],
        "evidence_filter_id": data["evidence_filter_id"],
        "revision_ids": [row["id"] for row in data["rows"]],
    }


def cause_answer(conn, call, plan, parent_id, parent, version, issue, result):
    quotes = parent.get("evidence")
    if (
        parent.get("status") != "completed"
        or parent.get("plan") != plan.model_dump(mode="json")
        or not quotes
        or not quotes.get("rows")
        or quotes.get("filter", {}).get("version") != version
        or quotes["filter"].get("issue") != issue
    ):
        raise Clarify("范围、版本或主题与上轮原文不一致，请先按所需条件查询原文。")

    # 在当前只读连接中重查同一页，核对标签版本、筛选编号和每条修订。
    scope = plan.to_scope()

    def verify():
        current = evidence(conn, scope, version, issue)
        if jsonable_encoder(current) != quotes:
            raise Clarify("原文或标签已变化，请重新查询后再核验原因。")
        return current

    verified = call("verify_evidence", verify, quote_summary)
    reference = {
        "run_id": parent_id,
        "evidence_filter_id": verified["evidence_filter_id"],
        "revision_ids": [r["id"] for r in verified["rows"][:3]],
    }
    logs = "播放失败日志" if issue == "播放卡顿" else "相关操作日志"
    result.update(
        status="completed",
        plan=parent["plan"],
        scope=scope.model_dump(mode="json"),
        reference=reference,
        answer=(
            f"上一轮「{issue or '全部主问题'}」命中 {verified['total']} 条低分原文。"
            f"评论仅能说明关联，无法确认因果。请核对{logs}、版本变更和设备分布。"
        ),
    )


def run_tools(conn, turn, session, planner, result, trace, active):
    if turn.contract == "a7.2":
        from .structured import run_structured

        return run_structured(conn, turn, planner, result, trace, active)
    # 只在会话里保存已确认的子筛选。公开的 QueryPlan 仍描述两版统计分母。
    state = dict(session.plan or {})
    saved = state.pop("evidence_filter", None)
    pending = state.pop("pending", None)
    from .ratings import AnalysisScope, answer, from_pair

    choices = catalog(conn)
    intent = parse_request(turn.question, (item["channel"] for item in choices))
    analysis = None
    if state.get("kind") == "ratings.v1":
        analysis = AnalysisScope.model_validate(state["scope"])
        state = {}
        if (
            analysis.mode == "pair"
            and analysis.start
            and analysis.end
            and not analysis.label_version
            and not analysis.release
        ):
            from feedback_lens.analytics.compare import Scope

            previous_scope = Scope(
                snapshot_id=analysis.snapshot_id,
                base=analysis.versions[0],
                target=analysis.versions[1],
                start=analysis.start,
                end=analysis.end,
                platform=analysis.platform,
            )
            if not turn.confirmed and not turn.analysis and intent.route == "low":
                turn = turn.model_copy(update={"confirmed": previous_scope})
    previous = QueryPlan.model_validate(state) if state else None
    parent_id = session.last_run_id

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
    if turn.analysis and intent.route not in ("low", "ratings"):
        raise Clarify("请在分析页明确星级、评分分布或已发布的意见条件。")
    if turn.analysis or intent.route == "ratings":
        scope = turn.analysis or (
            from_pair(turn.confirmed)
            if turn.confirmed
            else (
                analysis.model_copy(update={"stars": [], "intent": "", "topic": "", "flag": ""})
                if analysis
                else (from_pair(previous.to_scope()) if previous else None)
            )
        )
        return answer(conn, q, scope, call, result, intent)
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
    if guard == "compare" and intent.low_action == "compare" and action != "compare":
        # 显式查询低分率或确认筛选时，只允许基础查数，保留原提议供复核。
        result["correction"] = "按用户明确的查数或筛选要求使用版本对比"
        proposal = proposal.model_copy(update={"action": "compare"})
        action = "compare"
    result["action"] = action
    if guard in ("cause", "evidence", "explain") and action != guard:
        raise Clarify("操作与问题不一致，请明确要查看原文、主问题贡献还是核验原因。")
    if guard == "clarify" and action != "clarify":
        result.update(action="clarify", correction="未指定操作，请确认查询意图")
    if guard == "clarify" or action == "clarify" or (not guard and planner.name == "offline-rules"):
        raise Clarify("请说明要比较低分率、拆解主问题，还是查看低分原文。")
    if not intent.low_action or action != intent.low_action:
        raise Clarify("请明确查询低分合计、原文或范围。语义与质量条件请在评论分析页选择。")
    if intent.route == "scope" and analysis:
        raise Clarify("请确认切换后要查询低分率还是指定星级。")
    if parent_id and intent.route in ("scope", "cause") and previous:
        check_lineage(conn, parent_id, session.id)
    parent = {}
    if parent_id and (action == "cause" or not previous or not saved):
        parent = conn.scalar(select(runs.c.result).where(runs.c.id == parent_id)) or {}
    if action == "cause" and not previous:
        raise Clarify("请先确认版本和窗口，查询评论后再核验原因。")
    # 兼容返修前已保存的、上一轮恰为原文查询的对话。
    if previous and not saved and parent.get("plan") == previous.model_dump(mode="json"):
        saved = parent.get("evidence", {}).get("filter")
    if not previous and not pending:
        pending = parent.get("pending")
    result["choices"] = choices
    plan, version = call(
        "resolve_scope",
        lambda: resolve(turn, previous, choices, proposal, pending),
        lambda pair: pair[0].model_dump(mode="json"),
    )
    result.pop("choices")
    if proposal.platform == "all" and plan.filters.platform:
        result["platform_correction"] = "按用户问句和已确认筛选限定单一平台"
    scope = plan.to_scope()
    if action in ("evidence", "cause"):
        label = next(s["label"] for s in choices if s["id"] == plan.snapshot_id)
        version, issue = evidence_filters(q, plan, version, saved, label, action)
        if action == "cause":
            if plan != previous:
                raise Clarify("比较范围已变化，请先在新范围内查询原文。")
            cause_answer(conn, call, plan, parent_id, parent, version, issue, result)
            return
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
    if "类别" in q or "分类" in q:
        result["answer"] += "低分主问题：" + "、".join(
            f"{x['issue']} {sum(x['counts'])} 条" for x in metrics["issues"]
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
            quote_summary,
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


def check_lineage(conn, parent_id, session_id):
    """沿依赖链找到可独立解释的低分查询，不把旧错轮作为范围或引用来源。"""
    visited = set()
    while parent_id:
        if parent_id in visited:
            raise Clarify("无效的会话引用。")
        visited.add(parent_id)
        row = conn.execute(select(runs).where(runs.c.id == parent_id)).one_or_none()
        if not row or row.session_id != session_id:
            raise Clarify("找不到有效的来源轮。")
        parent_id = row.parent_id
        if row.status not in ("completed", "insufficient_data"):
            continue
        body = row.result or {}
        channel = (body.get("plan") or {}).get("filters", {}).get("channel", "")
        check_platform_exclusion(row.question)
        prior = parse_request(row.question, [channel])
        if (
            not prior.low_action
            or prior.low_action != body.get("action")
            or (body.get("plan") or {}).get("metric") != "low_rating_rate"
        ):
            raise Clarify("原查询无法确认低分口径，请重新明确查询低分或原文。")
        if prior.route not in ("scope", "cause"):
            return


def execute(db, sid, turn, planner, rid=None):
    if turn.contract != "a7.4" and hasattr(planner, "arm"):
        # Legacy contracts use the original, deterministic single-action interface.
        from .plan import OfflinePlanner

        planner = OfflinePlanner()
    if turn.contract in {"a7.3", "a7.4"}:
        from .conversation import execute_dialogue

        return execute_dialogue(db, sid, turn, planner)
    rid = rid or uuid4().hex
    with db.begin() as c:
        row = c.execute(select(sessions).where(sessions.c.id == sid)).one_or_none()
        if not row:
            raise HTTPException(404, "会话不存在，请新建对话")
        if (row.plan or {}).get("kind") == "a7.3":
            raise HTTPException(409, "请使用多轮入口或新建会话")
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
            run_tools(c, turn, row, planner, result, trace, active)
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
        if "reference" in result:
            result["sql_parameters"]["evidence"] = trace[-1]["summary"]["filter"]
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
            # 中间一次无效提问不能覆盖待确认条件。完整计划写入后 pending 自动清除。
            prior = row.plan or {}
            if result.get("pending") and not prior.get("snapshot_id"):
                c.execute(
                    update(sessions)
                    .where(sessions.c.id == sid)
                    .values(plan={"pending": result["pending"]})
                )
            elif result["status"] in ("completed", "insufficient_data") and result.get("plan"):
                saved_filter = prior.get("evidence_filter")
                state = dict(result["plan"])
                if "evidence" in result:
                    state["evidence_filter"] = result["evidence"]["filter"]
                elif saved_filter and saved_filter["snapshot_id"] == state.get("snapshot_id"):
                    state["evidence_filter"] = saved_filter
                c.execute(update(sessions).where(sessions.c.id == sid).values(plan=state))
        return get_run(c, rid)
