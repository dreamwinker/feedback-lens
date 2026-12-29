"""Versioned A7 report material. Replay aggregates from the original revisions without search."""

import json
from types import SimpleNamespace

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select

from feedback_lens.agent.conversation import origin_key
from feedback_lens.agent.dialogue_details import describe, quality_context, query
from feedback_lens.agent.structured import (
    TOPICS,
    make_steps,
    plain,
    quote_bundle,
    rank_for_plan,
    statistics_for,
    verify_buckets,
    verify_output,
)
from feedback_lens.agent.structured_answer import (
    check_answer,
    facts,
    opinion_quotes,
    requirements,
    summarize,
)
from feedback_lens.agent.structured_plan import BoundPlan
from feedback_lens.analytics.ratings import AnalysisScope
from feedback_lens.ingest.parse import digest
from feedback_lens.quality import calculate, project_result
from feedback_lens.records import history, load
from feedback_lens.storage.schema import reviews, runs

FORMAT = "a7.4.md.v1"
RULES = {
    "statistics": "ratings.v1",
    "plan": "a7.2.v2",
    "context": "a7.3",
    "evidence": "roles.v1",
    "renderer": FORMAT,
}


def encoded(value):
    return json.loads(json.dumps(jsonable_encoder(value)))


def require(condition, reason):
    if not condition:
        raise ValueError("报告核验失败，" + reason)


def lineage(c, sid, rid):
    seen = set()
    path = []
    while rid:
        require(rid not in seen, "父链循环")
        seen.add(rid)
        row = c.execute(select(runs).where(runs.c.id == rid)).first()
        require(
            row and row.session_id == sid and row.result and row.result.get("kind") == "a7.3",
            "父链跨会话或版本未知，请重查",
        )
        body = row.result.copy()
        key = body.pop("origin_key", None)
        if row.status == "completed":
            require(
                key == origin_key(sid, rid, row.parent_id, row.question, body)
                and body["status"] == row.status,
                "完成轮原文、父链或结果已变，请重查",
            )
        else:
            require(
                row.status in {"needs_input", "failed", "cancelled"} and bool(path), "来源轮未完成"
            )
        path.append([rid, row.parent_id, row.status, digest([row.question, row.result])])
        rid = row.parent_id
    return path


def dependencies(c, scope, ctx):
    rows = c.execute(query(c, scope).order_by(reviews.c.id)).mappings()
    result = {"revisions": [[r["id"], digest(jsonable_encoder(dict(r)))] for r in rows]}
    for kind, key in (("release", ctx.base.get("release")), ("quality", ctx.run)):
        if key:
            result[kind] = [key, digest(load(c, key, kind, scope.snapshot_id).body)]
    if ctx.run and ctx.preview:
        cutoff = ctx.preview["selection"]["cutoff"]
        log = history(c, ctx.run)[:cutoff]
        require(len(log) == cutoff, "审核记录缺失")
        result["audit"] = [cutoff, digest(jsonable_encoder(log))]
    return result


def citations(buckets, scope, tid):
    result = []
    for i, b in enumerate(buckets):
        for role, rows in {**b.get("evidence", {}), b["role"]: b.get("rows", [])}.items():
            for row in rows:
                spans = (
                    opinion_quotes(row, scope) if role == "published_match" else [row.get("span")]
                )
                for span in spans:
                    text = row["text"]
                    span = span or {"start": 0, "end": len(text), "quote": text}
                    start, end = span["start"], span["end"]
                    require(
                        0 <= start < end <= len(text) and text[start:end] == span["quote"],
                        "证据片段与脱敏原文不符",
                    )
                    issue = b["scope"].get("main_issue")
                    result.append(
                        {
                            "search_id": digest([tid, i, len(result)])[:32],
                            "bucket": i,
                            "scope_key": b["scope_key"],
                            "snapshot_id": scope.snapshot_id,
                            "id": row["id"],
                            "main_issue": issue,
                            "topic": b.get("topic") or span.get("topic"),
                            "role": role,
                            "version": row["version"],
                            "platform": row["platform"],
                            "rating": row["rating"],
                            "source": row.get("retrieval")
                            or (row.get("analysis") or {}).get("source")
                            or b["role"],
                            "text_digest": digest(text),
                            "text": span["quote"],
                            "start": start,
                            "end": end,
                            "opinion": span,
                            "member_ids": row.get("member_ids", [row["id"]]),
                        }
                    )
    return result


def check_exclusion_source(c, data, ctx, accepting):
    """After lineage verification, bind the frozen preview to its direct risk parent."""
    chain = data["chain"]
    require(len(chain) >= 2 and chain[1][2] == "completed", "暂排缺少已完成的风险来源")
    child_id, parent_id = chain[0][:2]
    rows = dict(c.execute(
        select(runs.c.id, runs.c.result).where(
            runs.c.id.in_([child_id, parent_id]), runs.c.session_id == data["session_id"]
        )
    ).all())
    try:
        child, parent = rows[child_id], rows[parent_id]
        previous = ctx.previous
        saved = child["archive_context"]["previous"]
        source = ctx.resolution["quality_source"]
        risk = parent["archive_context"]
        batch = risk["run"]
        preview = parent["tool_results"]["context_details"]["preview"]
        require(
            parent_id == chain[1][0] == source["run_id"]
            and parent["generation"] == source["generation"] == child["generation"] - 1
            and parent["model_trace"]["verified"]
            and parent["tool_results"]["verify_result"]["verified"]
            and parent["tool_plan"]["scope_key"] == source["scope_key"] == data["plan"]["scope_key"]
            and source == child["resolution"]["quality_source"],
            "暂排来源或范围不一致",
        )
        require(
            (batch is None or isinstance(batch, str) and bool(batch))
            and batch == risk["preview"]["selection"]["run"] == source["batch"] == ctx.run
            and preview == previous["preview"] == saved["preview"] == source["preview"]
            and preview["signature"] == risk["preview"]["signature"]
            and preview["cutoff"] == risk["preview"]["selection"]["cutoff"],
            "原风险批次或预览不一致",
        )
        if "quality_run" not in previous:
            # Upgrade only a proven legacy source, once, in the new task copy.
            require(accepting and "quality_run" not in saved, "暂排归档缺少批次字段")
            previous["quality_run"] = batch
        require(previous["quality_run"] == batch, "暂排批次与历史来源不一致")
        if "quality_run" in saved:
            require(saved["quality_run"] == batch, "原归档批次不一致")
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("报告核验失败，暂排历史来源不完整，请重查") from exc


def rebuild(c, tid, data, *, accepting=False):
    require(data["rules"] == RULES, "规则或渲染版本不可用")
    require(lineage(c, data["session_id"], data["run_id"]) == data["chain"], "历史来源已变化")
    tool = data["plan"]
    raw = data["scope"]
    scope = AnalysisScope.model_validate(
        {k: raw[k] for k in AnalysisScope.model_fields if k in raw}
    )
    plan = BoundPlan.model_validate(tool["intent"])
    ctx = SimpleNamespace(**data["context"], resolution=data["resolution"])
    require(
        tool["version"] == RULES["plan"]
        and raw == tool["scope"]
        and digest(raw) == tool["scope_key"]
        and requirements(scope, plan) == tool["required"],
        "计划或范围摘要不一致",
    )
    if "quality" in plan.operations and ctx.resolution.get("arm") == "N":
        require(ctx.mode == "exclude" and ctx.preview, "暂排模式或预览缺失")
        check_exclusion_source(c, data, ctx, accepting)
    deps = dependencies(c, scope, ctx)
    if accepting:
        data["dependencies"] = deps
    require(deps == data["dependencies"], "原始成员、标签、发布或审核截止不一致")
    if ctx.preview:
        preview = quality_context(c, ctx, scope, plan, cutoff=ctx.preview["selection"]["cutoff"])
        require(encoded(preview) == ctx.preview, "质量分组或排除集合变化")
    steps = make_steps(plan)
    steps.insert(-1, {"name": "context_details", "depends_on": [x["name"] for x in steps[:-1]]})
    steps[-1]["depends_on"].append("context_details")
    require(steps == tool["steps"], "工具能力不匹配")
    outputs = {}
    expected = data["results"]
    if "statistics" in {s["name"] for s in steps}:
        outputs["statistics"] = statistics_for(c, scope, plan, raw)
    else:
        # Even a quotes-only turn needs a reproducible population.
        from feedback_lens.analytics.ratings import read

        overview = plain(read(c, scope))
        if accepting:
            data["overview"] = encoded(overview)
        require(encoded(overview) == data["overview"], "原文范围已变化")
    if "quality" in plan.operations:
        q = tool["quality"]
        require(q == ctx.preview["selection"], "排除集合不一致")
        outputs["quality_compare"] = project_result(
            c, scope, calculate(c, scope, q["run"], 1, q["cutoff"], q["sets"])
        )
    if "rank" in plan.operations:
        outputs["rank_topics"] = rank_for_plan(outputs, plan.order)
    if "quotes" in plan.operations:
        outputs["retrieve_evidence"] = expected["retrieve_evidence"]
    outputs["context_details"] = describe(c, ctx, scope, plan, outputs)
    checks = verify_output(c, outputs, scope, plan, archived=not accepting)
    parts = facts(scope, plan, outputs)
    parts["context"] = outputs["context_details"]["summary"]
    answer = summarize(parts.copy())
    check_answer(parts, answer, scope, plan, outputs)
    require(answer == data["answer"], "回答与事实不一致")
    outputs["verify_result"] = {**checks, "fields": list(parts)}
    if "statistics" in outputs:
        outputs["statistics"] = plain(outputs["statistics"])
    if "quality_compare" in outputs:
        columns = outputs["quality_compare"]["columns"]
        outputs["quality_compare"]["columns"] = {k: plain(v) for k, v in columns.items()}
    require(encoded(outputs) == expected, "指标、明细或原文核对失败")
    stats = outputs.get("statistics") or data["overview"]
    buckets = list(outputs.get("retrieve_evidence", []))
    # For a ranking, collect evidence for other named ranked issues at acceptance only.
    if "rank" in plan.operations and "quality" not in plan.operations:
        primary = {b.get("topic") for b in buckets}
        topics = [
            TOPICS[x["issue"]]
            for x in outputs["rank_topics"]["items"]
            if x["issue"] in TOPICS and TOPICS[x["issue"]] not in primary
        ]
        for topic in topics:
            targeted = plan.model_copy(update={"topic": topic})
            if accepting:
                data["additional"][topic] = encoded(quote_bundle(c, scope, targeted, outputs))
            extra = data["additional"][topic]
            verify_buckets(
                c, {**outputs, "retrieve_evidence": extra}, scope, targeted, archived=not accepting
            )
            buckets.extend(extra)
    refs = citations(buckets, scope, tid)
    if accepting:
        data["citations"] = refs
        data["claims"] = parts
    require(data["citations"] == refs and data["claims"] == parts, "引用或命题变化")
    hypothetical = "quality" in plan.operations
    rated = [g["rated"] for g in stats["groups"]]

    def contribution(counts):
        if len(rated) != 2 or not all(rated):
            return None
        return 100 * (counts[1] * rated[0] - counts[0] * rated[1]) / (rated[0] * rated[1])

    # SQL GROUP BY has no implicit ordering. Freeze a reproducible list across connections.
    issues = [
        {
            "issue": issue,
            "counts": counts,
            "delta": contribution(counts),
            "topic_id": digest([scope.label_version, TOPICS[issue]]),
        }
        for issue, counts in sorted(stats["issues"].items())
        if issue in TOPICS
    ]
    warnings = ["仅表明版本关联，因果未证。需核对发布时间、错误日志及设备网络对照。"]
    if hypothetical:
        warnings.insert(0, "暂排假设预览，不可用于成单。")
    return encoded(
        {
            "task_id": tid,
            "run_id": data["run_id"],
            "scope": raw,
            "app": raw["app"],
            "channel": raw["channel"],
            "claims": parts,
            "question": data["question"],
            "citations": refs,
            "hypothetical": hypothetical,
            "metrics": {"groups": stats["groups"], "issues": issues, "warnings": warnings},
            "basis": data["dependencies"].get("audit"),
            "release": ctx.base.get("release"),
            "input_digest": digest(data),
            "rules": RULES,
        }
    )


def capture(c, tid, run):
    data = encoded(
        {
            "format": FORMAT,
            "rules": RULES,
            "scope": run["tool_plan"]["scope"],
            "plan": run["tool_plan"],
            "run_id": run["run_id"],
            "session_id": run["session_id"],
            "question": run["question"],
            "chain": lineage(c, run["session_id"], run["run_id"]),
            "context": run["archive_context"],
            "results": run["tool_results"],
            "resolution": run["resolution"],
            "answer": run["answer"],
            "additional": {},
        }
    )
    rebuild(c, tid, data, accepting=True)
    return data
