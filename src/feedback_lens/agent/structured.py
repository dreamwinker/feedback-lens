"""Bind and execute the read-only A7.2 contract."""

import re
from fractions import Fraction
from time import perf_counter

from fastapi.encoders import jsonable_encoder

from feedback_lens.analytics.ratings import base, read
from feedback_lens.ingest.parse import digest, redact
from feedback_lens.quality import calculate, project_result
from feedback_lens.records import choices, history, load
from feedback_lens.topics.evidence import DISPLAY, EvidenceQuery, expression_key, members, retrieve
from feedback_lens.topics.evidence_roles import classify, facets
from feedback_lens.topics.search import rank as search_rank

from .plan import Clarify, parse_request
from .ratings import from_pair
from .scope_frame import guard
from .structured_answer import (
    check_answer,
    facts,
    opinion_quotes,
    requirements,
    selected_rating,
    summarize,
)
from .structured_plan import ISSUES, OutputChoice, ToolProposal, bind_scope, interpret

TOTAL_SECONDS = 90
STEP_SECONDS = 10
MODEL_SECONDS = 30
MAX_STEPS = 8
TOPICS = {issue: topic for topic, issue in ISSUES.items()}


def rank_issues(data, order):
    rows = []
    for issue, nums in data["issues"].items():
        delta = nums[1] - nums[0] if len(nums) == 2 else None
        rates = [
            Fraction(100 * n, g["rated"]) if g["rated"] else None
            for n, g in zip(nums, data["groups"], strict=True)
        ]
        contribution = rates[1] - rates[0] if len(rates) == 2 and None not in rates else None
        score = {
            "count": sum(nums),
            "increase": delta if delta is not None and delta > 0 else None,
            "rise": contribution if contribution is not None and contribution > 0 else None,
            "fall": -contribution if contribution is not None and contribution < 0 else None,
            "impact": abs(contribution) if contribution is not None else None,
        }[order]
        if score is not None:
            rows.append(
                (
                    score,
                    {
                        "issue": issue,
                        "counts": nums,
                        "count": sum(nums),
                        "increase": delta,
                        "contribution_pp": round(float(contribution), 2)
                        if contribution is not None
                        else None,
                        "contribution_exact": str(contribution)
                        if contribution is not None
                        else None,
                    },
                )
            )
    rows.sort(key=lambda item: (-item[0], item[1]["issue"]))
    return {
        "order": order,
        "items": [row for _, row in rows],
        "leaders": [row["issue"] for score, row in rows if score == rows[0][0]],
        "rated": [g["rated"] for g in data["groups"]],
        "comparison_defined": len(data["groups"]) == 2 and all(g["rated"] for g in data["groups"]),
    }


def make_steps(proposal):
    ops = set(proposal.operations)
    steps = []

    def add(name, *after):
        steps.append({"name": name, "depends_on": list(after)})

    if ops.intersection({"ratings", "compare", "rank", "opinions", "quality", "cause"}):
        add("statistics")
    if "quality" in ops:
        add("quality_compare", "statistics")
    if "rank" in ops:
        add("rank_topics", "statistics", *("quality_compare",) if "quality" in ops else ())
    if "quotes" in ops:
        add("retrieve_evidence", *(step["name"] for step in steps))
    add("verify_result", *(step["name"] for step in steps))
    return steps


def quality_selection(conn, turn, scope, proposal):
    if "quality" not in proposal.operations:
        if turn.quality_run or turn.quality_groups:
            raise Clarify("请明确要求复核疑似评论影响。")
        return None
    if not turn.quality_run:
        raise Clarify("请在当前快照先选择质量检测运行。")
    selected = bool(re.search("这些|所选", turn.question))
    if selected != bool(turn.quality_groups):
        raise Clarify("请明确暂排全部疑似或选定的疑似集合。")
    record = load(conn, turn.quality_run, "quality", scope.snapshot_id)
    groups = record.body["groups"]
    indexes = sorted(set(turn.quality_groups))
    if any(not 1 <= index <= len(groups) or not groups[index - 1]["suspect"] for index in indexes):
        raise Clarify("所选编号不存在或不属于合格疑似组。")
    log = history(conn, turn.quality_run)
    sets = {
        "original": [],
        "scenario": sorted({i for g in groups if g["suspect"] for i in g["members"]}),
        "human": sorted(int(k) for k, v in choices(log).items() if v == "排除"),
    }
    if selected:
        sets["selected"] = sorted({i for index in indexes for i in groups[index - 1]["members"]})
    return {"run": turn.quality_run, "cutoff": len(log), "groups": indexes, "sets": sets}


def rank_for_plan(outputs, order):
    result = rank_issues(outputs["statistics"], order)
    if quality := outputs.get("quality_compare"):
        col = "selected" if "selected" in quality["columns"] else "scenario"
        result["active_column"] = col
        result["columns"] = {
            name: rank_issues(data, order) for name, data in quality["columns"].items()
        }
    return result


def plain(data):
    return {k: v for k, v in data.items() if k not in ("rows", "page")}


def quote_bundle(conn, scope, proposal, outputs):
    if proposal.opinion:
        # A6 projects over the entire released scope before paging. These rows
        # belong to the matched set, with source and opinion provenance.
        data = outputs["statistics"]
        return [
            {
                "role": "published_match",
                "count": data["count"],
                "scope_key": data["hash"],
                "scope": data["scope"],
                "rows": data["rows"][:5],
            }
        ]
    excluded = ()
    if quality := outputs.get("quality_compare"):
        col = "selected" if "selected" in quality["sets"] else "scenario"
        excluded = quality["sets"][col]
    topic = proposal.topic
    if not topic and outputs.get("rank_topics"):
        rank = outputs["rank_topics"]
        active_column = rank.get("active_column")
        leaders = rank["columns"][active_column]["leaders"] if active_column else rank["leaders"]
        if len(leaders) == 1:
            topic = TOPICS.get(leaders[0])
    main_issue = ISSUES.get(topic)
    data = []
    for version in scope.versions or [None]:
        scoped = (
            scope.model_copy(update={"mode": "single", "versions": [version]}) if version else scope
        )
        if topic:
            complaint_scope = scoped.model_copy(update={"stars": [1, 2]})
            lookup = retrieve(
                conn,
                EvidenceQuery(
                    scope=complaint_scope,
                    query=main_issue,
                    topic=topic,
                    intent="投诉",
                    mode="keyword",
                ),
                excluded=excluded,
                main_issue=main_issue,
            )
            data.append(
                {
                    "role": "checked_opinions",
                    "support_groups": len(lookup["evidence"]["support"]),
                    **lookup,
                }
            )
            # A reverse experience need not be low-star or carry the low-score
            # main label. Its wider stars are explicit and the base scope is unchanged.
            if not scoped.stars:
                reverse = retrieve(
                    conn,
                    EvidenceQuery(
                        scope=scoped, query=main_issue or topic, topic=topic, intent="投诉"
                    ),
                    excluded=excluded,
                )
                data.append(
                    {
                        "role": "all_stars_counter",
                        "topic": topic,
                        "counter_scan": reverse["counter_scan"],
                        "counter_ids": reverse["counter_ids"],
                        "ranked_ids": reverse["ranked_ids"],
                        "scope": reverse["scope"],
                        "scope_key": reverse["scope_key"],
                        "count": reverse["count"],
                        "evidence": {"counter": reverse["evidence"]["counter"]},
                    }
                )
        else:
            resolved, count, rows, groups = members(conn, scoped, excluded=excluded)
            by_id = {r["id"]: dict(r) for r in rows}
            examples = [
                {**by_id[ids[0]], "frequency": len(ids), "member_ids": ids}
                for ids in sorted(groups.values(), key=lambda ids: (-len(ids), ids[0]))[:5]
            ]
            data.append(
                {
                    "role": "examples",
                    "scope": resolved,
                    "scope_key": digest(resolved),
                    "count": count,
                    "rows": examples,
                }
            )
    return data


def verify_output(conn, outputs, scope, plan, *, archived=False):
    if "rank" in plan.operations and outputs.get("rank_topics") != rank_for_plan(
        outputs, plan.order
    ):
        raise ValueError("排序或方向不一致")
    if "quotes" in plan.operations:
        verify_buckets(conn, outputs, scope, plan, archived=archived)
    stats = outputs.get("statistics")
    if stats:
        if any(
            sum(g["bins"]) != g["total"] or sum(g["bins"][1:]) != g["rated"]
            for g in stats["groups"]
        ):
            raise ValueError("评分分母不一致")
        if "semantic" in stats and stats["semantic"]["C"] != stats["count"]:
            raise ValueError("发布交集与明细数量不一致")
        if len(stats["groups"]) != len(scope.versions or [None]):
            raise ValueError("缺少版本统计")
        for g in stats["groups"]:
            hit = sum(g["bins"][star] for star in (scope.stars or range(1, 6)))
            if g["hit"] != hit or g["low"] != sum(g["bins"][1:3]):
                raise ValueError("星级子集不一致")
        if "semantic" not in stats:
            field = "hit" if stats["scope"]["stars"] else "total"
            if "target" in stats:
                target = stats["target"]
                if (
                    sum(target["counts"]) != stats["count"]
                    or target["main_issue"] != ISSUES[plan.topic]
                ):
                    raise ValueError("主问题计数不一致")
            if sum(g[field] for g in stats["groups"]) != stats.get(
                "background_count", stats["count"]
            ):
                raise ValueError("完整成员与结果数量不一致")
    quotes = 0
    for bucket in outputs.get("retrieve_evidence", []):
        for name, rows in bucket.get("evidence", {}).items():
            for row in rows:
                span = row["span"]
                if (
                    row["role"] != name
                    or (name in ("counter", "support") and not span)
                    or row["scope_key"] != bucket["scope_key"]
                    or row["id"] not in row["member_ids"]
                    or (span and row["text"][span["start"] : span["end"]] != span["quote"])
                ):
                    raise ValueError("证据口径或引用片段不一致")
                quotes += 1
        for row in bucket.get("rows", []):
            if (
                bucket["scope"]["versions"]
                and row["version"] not in bucket["scope"]["versions"]
                or bucket["scope"]["platform"]
                and row["platform"] != bucket["scope"]["platform"]
                or bucket["scope"]["stars"]
                and (row["rating"] or 0) not in bucket["scope"]["stars"]
            ):
                raise ValueError("代表原文越界")
            quotes += 1
    return {"verified": True, "review_references": quotes}


def verify_buckets(conn, outputs, scope, plan, *, archived=False):
    bundles = outputs.get("retrieve_evidence", [])
    stats = outputs.get("statistics")
    if plan.opinion:
        if len(bundles) != 1 or bundles[0]["role"] != "published_match":
            raise ValueError("缺少发布意见")
        b = bundles[0]
        if (
            b["scope_key"] != stats["hash"]
            or b["count"] != stats["semantic"]["C"]
            or len(b["rows"]) != min(5, b["count"])
            or jsonable_encoder(b["rows"]) != jsonable_encoder(stats["rows"][:5])
            or any(not opinion_quotes(r, scope) for r in b["rows"])
        ):
            raise ValueError("发布意见与引用不一致")
        return
    if quality := outputs.get("quality_compare"):
        col = "selected" if "selected" in quality["columns"] else "scenario"
        stats = quality["columns"][col]
    excluded = quality["sets"][col] if quality else ()
    for bucket in bundles:
        verify_members(conn, scope, bucket, excluded, archived=archived)
    primary = [b for b in bundles if b["role"] != "all_stars_counter"]
    if len(primary) != len(scope.versions or [None]):
        raise ValueError("缺少版本证据")
    for i, b in enumerate(primary):
        resolved = b["scope"]
        if (
            resolved["versions"] != scope.versions[i : i + 1]
            or resolved["platform"] != scope.platform
            or resolved["snapshot_id"] != scope.snapshot_id
            or b["scope_key"] != digest(resolved)
        ):
            raise ValueError("证据范围不一致")
        if b["role"] == "examples":
            if (b["count"] and not b["rows"]) or plan.topic:
                raise ValueError("代表原文缺失或主题丢失")
            continue
        issue = resolved.get("main_issue")
        if (
            not issue
            or ISSUES[b["topic"]] != issue
            or (plan.topic and ISSUES[plan.topic] != issue)
            or b["count"] != stats["issues"].get(issue, [0] * len(primary))[i]
            or not 0 <= b["qualified"] <= b["count"]
            or sum(len(b["evidence"][k]) for k in ("support", "related", "uncertain"))
            > b["qualified"]
            or len(b["evidence"]["support"]) != b["support_groups"]
        ):
            raise ValueError("主题候选、召回与支持证据不一致")


def verify_members(conn, scope, bucket, excluded, *, archived=False):
    """Check against database members, independently of the displayed top-k."""
    actual = bucket["scope"]
    versions = actual["versions"]
    scoped = scope
    if scope.versions:
        if len(versions) != 1 or versions[0] not in scope.versions:
            raise ValueError("证据版本越界")
        scoped = scope.model_copy(update={"mode": "single", "versions": versions})
    issue = actual.get("main_issue")
    if issue:
        scoped = scoped.model_copy(update={"stars": [1, 2]})
    resolved, count, rows, groups = members(conn, scoped, excluded=excluded, main_issue=issue)
    if resolved != actual or count != bucket["count"] or digest(resolved) != bucket["scope_key"]:
        raise ValueError("证据成员范围不符")
    originals = {r["id"]: r for r in rows}
    if issue:
        topic = bucket["topic"]
        axes = facets(issue, topic)
        if archived:
            ranked = bucket["ranked_ids"]
        else:
            matches = search_rank(issue, [r["text"] for r in rows], "keyword", count)
            ranked = [rows[i]["id"] for i, _ in matches]
            if bucket.get("ranked_ids", ranked) != ranked:
                raise ValueError("候选顺序不一致")
        qualified = set(ranked)
        if len(qualified) != len(ranked) or not qualified <= originals.keys():
            raise ValueError("冻结候选越界")
        supports = {
            expression_key(originals[i]["text"])
            for i in ranked
            if classify(originals[i]["text"], topic, "投诉", axes)[0] == "support"
        }
        if (
            len(ranked) != bucket["qualified"]
            or min(DISPLAY, len(supports)) != bucket["support_groups"]
        ):
            raise ValueError("召回或支持组数不符")
    for role, refs in {**bucket.get("evidence", {}), "examples": bucket.get("rows", [])}.items():
        for row in refs:
            if (
                row["id"] not in originals
                or any(
                    jsonable_encoder(row[k]) != jsonable_encoder(v)
                    for k, v in originals[row["id"]].items()
                )
                or row["member_ids"] != groups[expression_key(row["text"])]
            ):
                raise ValueError("引用不属于当前集合")
            if role == "examples":
                continue
            if role != "counter" and (not issue or row["id"] not in qualified):
                raise ValueError("未召回的证据")
            selected_axes = set(bucket["counter_scan"]["axes"]) if role == "counter" else axes
            if classify(row["text"], bucket["topic"], "投诉", selected_axes) != (role, row["span"]):
                raise ValueError("证据语义方向不符")


def validate_candidate(question, proposed):
    checked, bindings, _ = interpret(question, [*proposed.operations, *proposed.metrics])
    if not checked:
        return None
    for field in ("operations", "metrics"):
        values = getattr(proposed, field)
        if sorted(values) != sorted(getattr(checked, field)):
            return None
    if proposed.model_dump(exclude={"operations", "metrics"}) != checked.model_dump(
        exclude={"operations", "metrics"}
    ):
        return None
    return bindings


def run_structured(conn, turn, planner, result, trace, active, *, dialogue=None):
    semantic = dialogue and "arm" in dialogue.resolution
    began = dialogue.began if semantic else perf_counter()
    result.update(kind="a7.2", reportable=False)
    result.setdefault("model_trace", {})
    scope = turn.analysis or (from_pair(turn.confirmed) if turn.confirmed else None)
    question = redact(turn.question)
    expected, bindings, clarification = interpret(question)
    replay = dialogue and dialogue.replay
    if replay:
        expected, bindings = dialogue.replay, []
    result["bindings"] = bindings
    model_trace = {} if semantic else result["model_trace"]
    proposed = None
    # The old parser can certify simple questions, avoiding a local model round trip.
    direct = False
    if expected and expected.operations == ["ratings"] and expected.stars != "same":
        try:
            legacy = parse_request(question)
            direct = legacy.route in ("ratings", "low")
        except Clarify:
            pass
    if not scope:
        model_trace["skipped"] = "missing_scope"
        raise Clarify("请先确认数据范围，再执行问题。")
    if replay:
        model_trace["skipped"] = "verified_focus"
    elif direct:
        model_trace["skipped"] = "deterministic_rating"
    elif not hasattr(planner, "propose_tools"):
        model_trace["skipped"] = "rules"
    else:
        started = perf_counter()
        result["model_requests"] = 1
        try:
            if not expected and hasattr(planner, "propose_output"):
                model_trace["task"] = "output"
                model_trace.update(planner.propose_output(question, MODEL_SECONDS))
                choice = OutputChoice.model_validate_json(model_trace["raw"])
                model_trace["choice"] = choice.output
                slots = choice.slots()
                checked, proof, _ = interpret(question, slots)
                if (
                    checked
                    and slots
                    and {b["value"] for b in proof if b["source"] == "candidate"} == set(slots)
                ):
                    proposed = checked
            else:
                model_trace["task"] = "plan"
                model_trace.update(
                    planner.propose_tools(
                        question,
                        {
                            "mode": scope.mode,
                            "versions": scope.versions,
                            "platform": scope.platform,
                            "stars": scope.stars,
                            "has_release": bool(scope.release),
                        },
                        MODEL_SECONDS,
                    )
                )
                proposed = ToolProposal.model_validate_json(model_trace["raw"])
                model_trace["proposal"] = proposed.model_dump()
        except (OSError, ValueError, TypeError, KeyError, IndexError, RuntimeError) as exc:
            model_trace["error"] = type(exc).__name__
        finally:
            result["model_ms"] = round(1000 * (perf_counter() - started))
    if expected is None and proposed and (proof := validate_candidate(question, proposed)):
        expected = proposed
        result["bindings"] = proof
        model_trace.update(decision="candidate_completed", rule_gap=clarification)
    elif expected is None:
        model_trace["decision"] = "blocked_unbound_conditions"
        raise Clarify(clarification)
    elif proposed:
        proposed_fields = proposed.model_dump()
        expected_fields = expected.model_dump()
        if len(proposed.operations) == len(set(proposed.operations)) and set(
            proposed.operations
        ) == set(expected.operations):
            proposed_fields["operations"] = expected.operations
        model_trace["corrections"] = {
            k: {"proposed": proposed_fields[k], "verified": value}
            for k, value in expected_fields.items()
            if value != proposed_fields[k]
        }
        model_trace["decision"] = "corrected" if model_trace["corrections"] else "accepted"
        expected = ToolProposal.model_validate(
            {**proposed_fields, **{k: v["verified"] for k, v in model_trace["corrections"].items()}}
        )
    else:
        model_trace["decision"] = "verified_rules"

    confirmed = scope
    scope, plan = bind_scope(question, confirmed, expected, result["bindings"])
    if semantic:
        from .semantic import bind_metrics

        scope, plan = bind_metrics(dialogue, confirmed, scope, plan)
    if "cause" in plan.operations and (not plan.topic or plan.opinion):
        raise Clarify("请明确需要验证关联的低分主问题。")
    if "rank" in plan.operations and plan.opinion:
        raise Clarify("正文意见与低分主问题排名请分开查询。")
    _, snap, label = base(conn, scope)
    scope = scope.model_copy(update={"label_version": label})
    if plan.opinion:
        load(conn, scope.release, "release", scope.snapshot_id)
    if dialogue:
        guard(dialogue, scope)
        quality = dialogue.prepare(conn, scope, plan)
        if semantic:
            from .semantic import check_compiled

            check_compiled(dialogue, plan, scope)
            if perf_counter() - began >= TOTAL_SECONDS:
                raise RuntimeError("Time budget exceeded")
    else:
        quality = quality_selection(conn, turn, scope, plan)
    steps = make_steps(plan)
    if dialogue:
        steps.insert(-1, {"name": "context_details", "depends_on": [x["name"] for x in steps[:-1]]})
        steps[-1]["depends_on"].append("context_details")
    resolved = {**scope.model_dump(mode="json"), "app": snap["app"], "channel": snap["channel"]}
    if plan.topic and not plan.opinion:
        resolved["main_issue"] = ISSUES[plan.topic]
    result["tool_plan"] = {
        "version": "a7.2.v2",
        "required": requirements(scope, plan),
        "intent": plan.model_dump(),
        "scope": resolved,
        "scope_key": digest(resolved),
        "quality": quality,
        "steps": steps,
        "budgets": {
            "steps": MAX_STEPS,
            "model_seconds": MODEL_SECONDS,
            "step_seconds": STEP_SECONDS,
            "total_seconds": TOTAL_SECONDS,
        },
    }
    outputs = {}

    def verify():
        checks = verify_output(conn, outputs, scope, plan)
        parts = facts(scope, plan, outputs)
        if dialogue:
            parts["context"] = outputs["context_details"]["summary"]
        answer = summarize(parts.copy())
        check_answer(parts, answer, scope, plan, outputs)
        return {**checks, "fields": list(parts), "answer": answer}

    tools = {
        "statistics": lambda: statistics_for(conn, scope, plan, resolved),
        "rank_topics": lambda: rank_for_plan(outputs, plan.order),
        "quality_compare": lambda: project_result(
            conn,
            scope,
            calculate(conn, scope, quality["run"], 1, quality["cutoff"], quality["sets"]),
        ),
        "retrieve_evidence": lambda: quote_bundle(conn, scope, plan, outputs),
        "context_details": lambda: dialogue.details(conn, scope, plan, outputs),
        "verify_result": verify,
    }
    for step in steps:
        if not active():
            raise Clarify("该轮查询已取消。")
        if len(trace) >= MAX_STEPS or perf_counter() - began >= TOTAL_SECONDS:
            raise Clarify("本轮工具预算已用尽。")
        name = step["name"]
        started = perf_counter()
        deadline = min(began + TOTAL_SECONDS, started + STEP_SECONDS)
        logged = {
            "name": name,
            "summary": {"status": "interrupted", "depends_on": step["depends_on"]},
        }
        trace.append(logged)
        sql_driver = conn.connection.driver_connection if conn.dialect.name == "sqlite" else None
        if sql_driver is not None:
            sql_driver.set_progress_handler(
                lambda deadline=deadline: int(perf_counter() >= deadline), 1000
            )
        try:
            output = tools[name]()
            if not active() or perf_counter() >= deadline:
                raise Clarify("工具已取消或超时，无法确认本轮结果。")
            outputs[name] = output
            logged["summary"].update(status="completed", scope_key=result["tool_plan"]["scope_key"])
            if name == "verify_result":
                logged["summary"].update({k: v for k, v in output.items() if k != "answer"})
        finally:
            if sql_driver is not None:
                sql_driver.set_progress_handler(None, 0)
            logged["elapsed_ms"] = round(1000 * (perf_counter() - started))
    answer = outputs["verify_result"].pop("answer")
    if "statistics" in outputs:
        outputs["statistics"] = plain(outputs["statistics"])
    if "quality_compare" in outputs:
        outputs["quality_compare"]["columns"] = {
            name: plain(data) for name, data in outputs["quality_compare"]["columns"].items()
        }
    result.update(status="completed", action="structured", tool_results=outputs, answer=answer)


def statistics_for(conn, scope, plan, resolved):
    stats = read(conn, scope)
    if plan.topic and not plan.opinion:
        issue = ISSUES[plan.topic]
        counts = stats["issues"].get(issue, [0] * len(stats["groups"]))
        stats["background_count"] = stats["count"]
        stats["count"] = sum(counts)
        stats["target"] = {"main_issue": issue, "counts": counts, "scope_key": digest(resolved)}
        stats["background_scope"] = stats["scope"]
        stats["background_hash"] = stats["hash"]
        stats["scope"] = resolved
        stats["hash"] = digest(resolved)
        stats.pop("rows")
    elif not plan.opinion:
        for g in stats["groups"]:
            g["selected"] = selected_rating(g, scope.stars)
            if plan.metric_stars:
                g["by_metric"] = {
                    key: selected_rating(g, stars) for key, stars in plan.metric_stars.items()
                }
    return stats
