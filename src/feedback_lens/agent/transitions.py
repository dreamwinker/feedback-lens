"""P2.3. Resolve narrow edits before binding. Never infer authority from model output."""

import re

from fastapi import HTTPException

from .dialogue import REFERENCES
from .plan import Clarify
from .scope_frame import PLATFORM, RESTART, extract
from .structured_plan import interpret


def dispatch(db, sid, turn, q):
    from feedback_lens.reports.requests import describe, from_chat, lookup

    from .conversation import checked_state, report_source

    if not re.search("报告|回执", q):
        return None
    edit = turn.analysis or turn.confirmed or turn.quality_run or turn.quality_groups
    if edit:
        return None
    if re.fullmatch(
        r"(?:请|帮我|再|给我|请帮我)*(?:出|生成|导出)(?:一份|个)?(?:分析)?报告[。！!]*", q
    ):
        return from_chat(db, sid, turn)
    receipt = re.fullmatch(
        r"(?:请|帮我)*(?:查看|查找|查询|查|找回)?(?:原|上次的?)?(?:报告)?回执[。？！?!]*", q
    )
    check = re.fullmatch(
        r"(?:请|帮我)*(?:(?:核验|查看|检查|确认)?报告来源|(?:可以|能否|能)(?:出|生成)报告吗?|(?:出|生成)报告[？?])[。？！?!]*",
        q,
    )
    if not receipt and not check:
        return None
    with db.begin() as c:
        state = checked_state(c, sid, lock=bool(check))
        if turn.generation is not None and turn.generation != state["generation"]:
            raise HTTPException(409, "会话已更新")
        if check:
            return report_source(c, sid, state, q)
        result = {
            "kind": "a7.4",
            "question": q,
            "action": "lookup_receipt",
            "tools": [],
            "generation": state["generation"],
            "session_id": sid,
        }
        row = lookup(c, turn.operation_key, sid) if turn.operation_key else None
        if not row:
            return dict(result, status="needs_input", answer="未找到回执，请提供本会话原操作键。")
        result.update(describe(c, row))
        return dict(
            result,
            operation_key=turn.operation_key,
            answer="已找回原任务回执，状态为" + result["status"] + "。",
        )


def dialogue_control(q, old, atoms):
    compact = re.sub(r"\s+", "", q).rstrip("。！？!?")
    if any(p.fullmatch(compact) for p in REFERENCES.values()):
        return True
    # Reuse only self-contained non-metric dialogue constructions certified by
    # the original grammar. Never bypass local filter attribution on metrics.
    normalized = compact.replace("版本更新整体", "两版整体")
    normalized = re.sub(r"(?<=里)也?有人(?=投诉)", "", normalized)
    normalized = re.sub(r"投诉吗$", "投诉举例", normalized)
    plan = interpret(normalized)[0] if normalized != compact else old
    return bool(
        plan
        and not plan.metrics
        and (plan.opinion or "rank" in plan.operations or "compare" in plan.operations)
        and not any("metric" in a["fields"] for a in atoms)
        and (normalized != compact or not any(a["candidate"] for a in atoms))
        and len([a for a in atoms if "stars" in a["fields"]]) <= 1
    )


# A patch must consume the whole turn. A valid entity surrounded by an
# unrecognized qualifier is never sufficient.
EDIT = re.compile(
    rf"(?:刚才|之前|上次)?(?:的)?(?:平台)?(?:说反了?|说错了?|选错了?)?[，,]?"
    rf"(?:这一项|这项|这次)?(?:平台)?(?:请)?(?:更正为?|改成|改为|换成|按|用|切到|只看)?"
    rf"({PLATFORM.pattern})(?:端)?(?:重算|重新计算|再算|呢)?[。？！?!]*",
    re.IGNORECASE,
)
SIDE = re.compile(
    r"(?:版本)?(?:更正为|换成|改为|改成|改看|只看|用)?"
    r"(新版|旧版|两版|[vV]?\d+(?:\.\d+)+(?:版本?)?)(?:重算|重新计算|呢)?[。？！?!]*"
)
SINGLE = re.compile(r"(?:单|只)(?:看|查)(?:一|1)个版本的?")
UNDECIDED = re.compile(r"(?:按)?(?:哪段时间|时间窗口?|日期)(?:我)?(?:还)?(?:没定|未定|待定)")
SLOTS = {"version", "all_versions", "source", "snapshot_id", "window", "platform"}


def pending_scope(ctx, message):
    frame = ctx.resolution["frame"]
    text = frame["text"]
    action = RESTART.match(text)
    pending = {
        "missing": "scope",
        "message": message,
        "question": frame["text"],
        "version": "same",
        "required": frame["missing"],
        "resolved": frame.get("resolved", {}),
        "slots": frame["spans"],
        "single": bool(SINGLE.search(frame["text"])),
    }
    if action:
        # Keep the anchor separate from the editable body. The original run
        # remains the provenance even after several patches and a refresh.
        prior = (ctx.waiting or {}).get("restart")
        if ctx.resolution["transition"]["kind"] == "restart" or not prior:
            prior = {"action": action[0], "original": text}
        pending["restart"] = prior
        pending["body"] = text[action.end() :]
    return pending


def supplement(ctx, q, waiting):
    def unresolved():
        ctx.unbound["message"] = "补充条件未完整核验，请带齐全部条件明确重新查询。"
        raise Clarify(ctx.unbound["message"])

    spans = extract(q)
    if "restart" in waiting:
        prefix = waiting["restart"]["action"]
        raw = waiting["body"]
    else:
        # Older pending records only stored the complete text.
        raw = waiting["question"]
        action = RESTART.match(raw)
        prefix = action[0] if action else ""
        raw = raw[len(prefix) :]
    if not spans or any(s["field"] not in SLOTS for s in spans):
        unresolved()
    cursor = 0
    for s in spans:
        if not re.fullmatch(
            r"[\s，,、]*(?:(?:就|只)?(?:用|看|选|按|取)|版本(?:是|为)?|平台(?:是|为)?)?\s*",
            q[cursor : s["start"]],
        ):
            unresolved()
        cursor = s["end"]
    if not re.fullmatch(r"[\s。？！?!]*", q[cursor:]):
        unresolved()
    combined = waiting["slots"] + spans
    if waiting["single"] and (
        sum(s["field"] == "version" for s in combined) > 1
        or any(s["field"] == "all_versions" for s in combined)
    ):
        return None
    if any(s["field"] == "version" for s in combined):
        raw = SINGLE.sub("", raw)
    if any(s["field"] == "window" for s in combined):
        raw = UNDECIDED.sub("", raw)
    merged = prefix + "，".join([*(s["text"] for s in spans), raw])
    if len(merged) > 500:
        unresolved()
    ctx.resolution["transition"].update(kind="supplement", patch=spans, prior=waiting["question"])
    return merged


def contextualize(ctx, q):
    event = {
        "kind": "analysis",
        "input": q,
        "parent": ctx.parent,
        "generation": ctx.old["generation"],
        "candidate": ctx.old["completed_id"],
    }
    ctx.resolution["transition"] = event
    if re.search("报告|回执", q):
        event["kind"] = "mixed_action"
        ctx.unbound["message"] = "请先明确重新查询范围，完成后单独申请报告或按原键查询回执。"
        raise Clarify(ctx.unbound["message"])
    if RESTART.match(q):
        event["kind"] = "restart"
        return q
    waiting = ctx.waiting or {}
    if waiting.get("missing") == "scope" and waiting.get("question"):
        if ctx.base:
            # Form confirmation cannot silently discard an earlier natural-language filter.
            if q.strip(" 。！!") in {"继续", "确认", "按当前筛选", "按当前筛选查询", "确认范围"}:
                raw = waiting["question"]
                if SINGLE.search(raw) and ctx.base.get("mode") != "single":
                    ctx.mode = "blocked"
                    raise Clarify("请确认单个版本。")
                event.update(kind="confirm", prior=raw)
                ctx.waiting = None
                return UNDECIDED.sub("", SINGLE.sub("", raw))
            # A confirmed form may repeat the pending goal with a version role.
            prior = interpret(waiting["question"])[0]
            proposed = interpret(q)[0]
            if (
                prior
                and proposed
                and prior.version == "same"
                and proposed.model_copy(update={"version": "same"}) == prior
            ):
                event["kind"] = "confirmed_goal"
                ctx.waiting = None
                return q
            ctx.unbound["message"] = "请确认补充筛选，或明确重新查询。"
            raise Clarify(ctx.unbound["message"])
        # P2.1 prefixes have no slot list. Derive it solely from the recorded turn.
        if "slots" not in waiting:
            raw = waiting["question"]
            waiting = dict(waiting, slots=extract(raw), single=bool(SINGLE.search(raw)))
        merged = supplement(ctx, q, waiting)
        if merged:
            return merged
        ctx.mode = "blocked"
        raise Clarify(waiting["message"] + "请单独补充，或明确重新查询。")
    if (ctx.previous or ctx.subject) and ctx.base.get("mode") == "pair" and not ctx.changed:
        side = SIDE.fullmatch(re.sub(r"\s+", "", q))
        if side:
            role = side[1]
            if role not in ("新版", "旧版", "两版"):
                version = extract(role)[0]["value"]["id"]
                if version not in ctx.base["versions"]:
                    ctx.unbound["message"] = "版本不在已确认的比较对内，请重新查询。"
                    raise Clarify(ctx.unbound["message"])
                role = ("旧版", "新版")[ctx.base["versions"].index(version)]
            event.update(kind="replace_version", patch=extract(q), role=role)
            return role
    match = EDIT.fullmatch(re.sub(r"\s+", "", q))
    if match and (ctx.previous or ctx.subject):
        event.update(kind="replace_platform", patch=extract(q))
        return match[1]
    return q
