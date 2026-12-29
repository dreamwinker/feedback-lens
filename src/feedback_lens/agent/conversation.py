"""A7.3 session ownership. Only the active generation can publish a focus."""

import json
import re
from time import perf_counter
from uuid import uuid4

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from sqlalchemy import insert, select, text, update
from sqlalchemy.exc import SQLAlchemyError

from feedback_lens.ingest.parse import digest, redact
from feedback_lens.records import history, now
from feedback_lens.storage.schema import runs, sessions, tool_calls

from .dialogue import Dialogue
from .plan import Clarify
from .runner import get_run
from .scope_frame import bind, constraint_on_failure
from .structured import MAX_STEPS, run_structured


def empty(generation=0):
    return {
        "kind": "a7.3",
        "generation": generation,
        "base": None,
        "focus": None,
        "pending": None,
        "completed_id": None,
        "status": "empty",
        "active_id": None,
    }


def state(c, sid, *, lock=False):
    # Take the session lock before the run lock on both engines. A first
    # UPDATE also avoids deferred SQLite read -> write upgrades.
    if lock:
        c.execute(update(sessions).where(sessions.c.id == sid).values(plan=sessions.c.plan))
    row = c.execute(select(sessions).where(sessions.c.id == sid)).first()
    if not row:
        raise HTTPException(404, "会话不存在")
    if row.plan and row.plan.get("kind") != "a7.3" or not row.plan and row.last_run_id:
        raise HTTPException(409, "请为多轮分析新建会话")
    return row.plan or empty()


def save(c, sid, data):
    c.execute(
        update(sessions)
        .where(sessions.c.id == sid)
        .values(plan=jsonable_encoder(data), last_run_id=data["active_id"])
    )


def invalidate(c, sid, reason, rid=None, generation=None):
    old = state(c, sid, lock=True)
    if generation is not None and old["generation"] != generation:
        raise HTTPException(409, "会话已更新")
    active = old["active_id"]
    if rid and (active != rid or old["status"] != "running"):
        return get_run(c, rid)
    if active and old["status"] == "running":
        c.execute(
            update(runs)
            .where(runs.c.id == active, runs.c.status == "running")
            .values(
                status="cancelled",
                result={
                    "kind": "a7.3",
                    "reason": reason,
                    "generation": old["generation"],
                    "answer": {
                        "cancel": "已取消本轮。",
                        "disconnect": "连接已断开。",
                        "reset": "会话已重置。",
                        "superseded": "已由新轮取代。",
                    }[reason],
                },
            )
        )
    data = empty(old["generation"] + 1)
    if rid:
        data.update(active_id=rid, status="cancelled", base=old["base"], reason=reason)
        data["pending"] = old["pending"]
        if old.get("constraint"):
            data["constraint"] = old["constraint"]
    save(c, sid, data)
    return get_run(c, rid) if rid else data


def origin_key(sid, rid, parent, q, result):
    return digest(json.loads(json.dumps(jsonable_encoder([sid, rid, parent, q, result]))))


def result_key(result):
    return digest(jsonable_encoder([result["tool_plan"], result["tool_results"], result["answer"]]))


def verified_run(c, sid, old):
    rid = old["completed_id"]
    if rid and rid == old["active_id"] and old["status"] == "completed":
        run = get_run(c, rid)
        focus = old["focus"] or {}
        plan = run.get("tool_plan", {})
        quality = focus.get("preview")
        if run.get("resolution", {}).get("arm") == "N":
            # A preview in the mutable focus is only a reference to a verified result.
            from .dialogue_details import preview_matches

            if not preview_matches(c, focus, run):
                return None
        valid_cutoff = not (quality and focus.get("quality_run")) or quality["cutoff"] == len(
            history(c, focus["quality_run"])
        )
        if (
            valid_cutoff
            and focus.get("run_id") == rid
            and plan.get("scope_key") == focus.get("scope_key")
            and run["session_id"] == sid
            and run["status"] == "completed"
            and run.get("generation") == old["generation"]
            and run.get("tool_results", {}).get("verify_result", {}).get("verified")
            and result_key(run) == focus["result_key"]
        ):
            return run
    return None


def checked_state(c, sid, *, lock=False):
    old = state(c, sid, lock=lock)
    if old["completed_id"] and not verified_run(c, sid, old):
        old.update(completed_id=None, focus=None, status="invalid")
        old.pop("source_check", None)
        if lock:
            save(c, sid, old)
    return old


def report_source(c, sid, old, question):
    run = verified_run(c, sid, old)
    if run:
        rid = old["completed_id"]
        focus = old["focus"]
        plan = run["tool_plan"]
        cause = "cause" in plan["intent"]["operations"]
        limits = (
            "仅为版本关联，因果未证。需核对发布时间、错误日志和对照资料。"
            if cause
            else "仅描述当前已核验范围。"
        )
        bound = {
            "run_id": rid,
            "scope": plan["scope"],
            "scope_key": plan["scope_key"],
            "evidence_keys": focus["evidence_keys"],
            "metrics": focus["metric_keys"],
            "limitations": limits,
            "result_key": focus["result_key"],
            "member_key": focus["member_key"],
            "references": [
                {"role": role, "id": ref["id"], "scope_key": b["scope_key"]}
                for b in run["tool_results"].get("retrieve_evidence", [])
                for role, refs in {
                    **b.get("evidence", {}),
                    b["role"]: b.get("rows", []),
                }.items()
                for ref in refs
            ],
        }
        old["source_check"] = bound
        save(c, sid, old)
        return {
            "source": bound,
            "action": "check_report_source",
            "question": question,
            "session_id": sid,
            "kind": "a7.3",
            "status": "source_ready",
            "source_run_id": rid,
            "generation": old["generation"],
            "answer": "已核验当前报告来源轮 " + rid + "，尚未生成正式报告。" + limits,
            "tools": [],
        }
    return {
        "question": question,
        "action": "check_report_source",
        "session_id": sid,
        "kind": "a7.3",
        "status": "needs_input",
        "generation": old["generation"],
        "answer": "没有当前可用的完成轮，请先补齐条件并重新查询。",
        "tools": [],
    }


def execute_dialogue(db, sid, turn, planner):
    entry_time = perf_counter()
    rid = uuid4().hex
    q = redact(turn.question).strip()
    enhanced = turn.contract == "a7.4" and hasattr(planner, "arm")
    if enhanced:
        from .transitions import dispatch

        response = dispatch(db, sid, turn, q)
        if response is not None:
            return response
    elif turn.contract == "a7.4" and re.fullmatch(
        r"(?:请|帮我|再|给我|请帮我)*(?:出|生成|导出)(?:一份|个)?(?:分析)?报告[。！!？?]*", q
    ):
        from feedback_lens.reports.requests import from_chat

        return from_chat(db, sid, turn)
    with db.begin() as c:
        old = checked_state(c, sid, lock=True)
        if turn.generation is not None and turn.generation != old["generation"]:
            raise HTTPException(409, "会话已更新，请恢复最新状态")
        if not enhanced and re.fullmatch(
            r"(?:请|帮我|再|给我|请帮我)*(?:出|生成|导出)(?:一份|个)?(?:分析)?报告[。！!？?]*", q
        ):
            if turn.analysis or turn.confirmed or turn.quality_run or turn.quality_groups:
                raise HTTPException(409, "报告请求不能修改范围，请先重新查询")
            return report_source(c, sid, old, q)
        if old["status"] == "editing" and not (turn.confirmed or turn.analysis):
            return {
                "status": "needs_input",
                "generation": old["generation"],
                "kind": "a7.3",
                "tools": [],
                "answer": "筛选已修改，请确认范围再查。",
            }
        if old["status"] == "running":
            invalidate(c, sid, "superseded")
        current = empty(old["generation"] + 1)
        ctx = Dialogue(old, turn, q)
        if enhanced and ctx.previous and ctx.previous.get("preview"):
            ctx.risk_source = verified_run(c, sid, old)
        current.update(active_id=rid, base=ctx.valid_base, status="running")
        if enhanced:
            current["pending"] = ctx.waiting or ctx.subject
        if old.get("constraint"):
            current["constraint"] = old["constraint"]
        save(c, sid, current)
        c.execute(
            insert(runs).values(
                id=rid,
                session_id=sid,
                parent_id=ctx.parent,
                status="running",
                question=q,
                created_utc=now(),
            )
        )

    def active():
        with db.connect() as check:
            return check.scalar(select(runs.c.status).where(runs.c.id == rid)) == "running"

    result = {
        "model": planner.name,
        "model_requests": 0,
        "budget": MAX_STEPS,
        "generation": current["generation"],
    }
    trace = []
    started = perf_counter()
    try:
        with db.connect() as c:
            if c.dialect.name == "postgresql":
                c.execute(text("SET TRANSACTION READ ONLY"))
                c.execute(text("SET LOCAL statement_timeout = '5s'"))
            if old.get("constraint") and turn.contract != "a7.4":
                raise Clarify(old["constraint"]["message"])

            def attempt(engine, context, output):
                if turn.contract == "a7.4":
                    context.version = "same"
                    if enhanced:
                        from .semantic import prepare

                        context.began = entry_time
                        if hasattr(engine, "prepare_turn"):
                            context.q = engine.prepare_turn(c, context, q, output)
                        else:
                            context.q = prepare(c, context, q, engine, output)
                    else:
                        context.q = bind(c, context, q)
                request = (
                    engine.compile_turn(c, context)
                    if enhanced and hasattr(engine, "compile_turn")
                    else context.resolve(c)
                )
                run_structured(c, request, engine, output, trace, active, dialogue=context)

            hybrid = enhanced and hasattr(planner, "fallback")
            if hybrid:
                from .pilot import policy

                ctx.resolution["frame"] = {"text": q, "spans": []}
                policy(ctx, q)
            try:
                attempt(planner, ctx, result)
            except Clarify as reason:
                if (
                    not hybrid
                    or trace
                    or result["model_requests"]
                    or ctx.resolution.get("outcome") in {"denied", "unsupported"}
                    or ctx.resolution.get("conflicts")
                    or not active()
                ):
                    raise
                alternate = Dialogue(old, turn, q)
                if hasattr(ctx, "risk_source"):
                    alternate.risk_source = ctx.risk_source
                proposed = {
                    k: result[k] for k in ("model", "model_requests", "budget", "generation")
                }
                proposed["initial_clarification"] = str(reason)
                try:
                    attempt(planner.fallback, alternate, proposed)
                except Clarify:
                    # Preserve a precise missing-scope question and its partial binding.
                    if (
                        ctx.missing == "scope"
                        and alternate.missing != "scope"
                        or not alternate.resolution.get("arm")
                    ) and not trace:
                        result["fallback_trace"] = proposed.get("model_trace")
                        result["model_requests"] = proposed["model_requests"]
                        result["model_ms"] = proposed.get("model_ms")
                        raise reason from None
                    ctx, result = alternate, proposed
                    raise
                except (ValueError, RuntimeError, OSError, SQLAlchemyError):
                    ctx, result = alternate, proposed
                    raise
                ctx, result = alternate, proposed
            result["archive_context"] = {
                "mode": ctx.mode,
                "base": ctx.base,
                "run": ctx.run,
                "selection": ctx.selection,
                "preview": ctx.preview,
                "previous": {k: ctx.previous.get(k) for k in ("member_key", "preview")}
                if ctx.previous
                else None,
                "all_groups": getattr(ctx, "all_groups", False),
            }
            if ctx.mode == "exclude" and ctx.resolution.get("arm") == "N":
                # bind_exclusion has verified the parent. None identifies immediate detection.
                result["archive_context"]["previous"]["quality_run"] = ctx.risk_source[
                    "archive_context"
                ]["run"]
            current.update(focus=ctx.focus(result, rid), completed_id=rid, base=ctx.base)
            current["pending"] = None
            current.pop("constraint", None)
            current["focus"]["result_key"] = result_key(result)
    except Clarify as exc:
        result.update(status="needs_input", answer=str(exc))
        if turn.contract == "a7.4" and trace:
            result.update(status="failed", answer="工具执行中断，请重试。")
        elif (
            enhanced
            and ctx.missing == "scope"
            and ctx.resolution["frame"].get("stop") == "missing"
            and not ctx.unbound
            and (not current.get("constraint") or ctx.resolution["transition"]["kind"] == "restart")
        ):
            from .transitions import pending_scope

            # Only the range collector can publish a new partial goal. The
            # previous constraint stays in force until this generation wins.
            current.pop("constraint", None)
            current.update(pending=pending_scope(ctx, str(exc)), base=ctx.valid_base)
        elif turn.contract == "a7.4" and (constraint := constraint_on_failure(ctx, str(exc))):
            current.update(constraint=constraint, base=ctx.valid_base, pending=None)
        elif ctx.resolution.get("outcome") not in {"unsupported", "denied"}:
            current.update(pending=ctx.pending(str(exc)), base=ctx.valid_base)
    except (SQLAlchemyError, ValueError, RuntimeError, OSError):
        result.update(status="failed", answer="本轮数据或核验失败，请确认范围后重新查询。")
        current.update(base=ctx.valid_base)
    if turn.contract == "a7.4":
        if "arm" in ctx.resolution:
            res = ctx.resolution
            res["planner"] = "pilot.N" if res["arm"] == "N" else "rc2.p2.3"
            frame = res["frame"]
            if result["status"] == "failed":
                res["reason_code"] = res["stage"]
                if ctx.unbound:
                    current["constraint"] = {"kind": "unbound", "message": ctx.unbound["message"]}
            elif result["status"] == "completed":
                res["stage"] = "verified"
            elif res.get("outcome") == "unsupported":
                res.setdefault("unsupported_fields", [frame.get("stop")])
            elif not res.get("policy_code") and not res.get("conflicts"):
                res["missing"] = [result["answer"]]
            result["model_trace"].setdefault(
                "skipped" if not result["model_requests"] else "decision", res["stage"]
            )
        ctx.resolution.setdefault(
            "outcome",
            {"completed": "executed", "needs_input": "clarify", "failed": "failed"}[
                result["status"]
            ],
        )
    result.update(
        kind="a7.3", elapsed_ms=round((perf_counter() - started) * 1000), resolution=ctx.resolution
    )
    if result["status"] == "completed":
        result["origin_key"] = origin_key(sid, rid, ctx.parent, q, result)
        current["focus"]["origin_key"] = result["origin_key"]
    current["status"] = result["status"]
    if current["status"] != "completed":
        result.pop("tool_results", None)
    with db.begin() as c:
        latest = state(c, sid, lock=True)
        if latest["generation"] != current["generation"] or latest["active_id"] != rid:
            return get_run(c, rid)
        changed = c.execute(
            update(runs)
            .where(runs.c.id == rid, runs.c.status == "running")
            .values(status=result["status"], result=jsonable_encoder(result))
        )
        if changed.rowcount:
            save(c, sid, current)
            if trace:
                c.execute(
                    insert(tool_calls),
                    jsonable_encoder(
                        [{"run_id": rid, "step": i, **t} for i, t in enumerate(trace, 1)]
                    ),
                )
        return get_run(c, rid)
