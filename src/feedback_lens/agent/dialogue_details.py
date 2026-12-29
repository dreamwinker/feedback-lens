"""Rebuild drill-down members from the current snapshot before publishing a focus."""

from collections import Counter, defaultdict

from feedback_lens import quality, semantics
from feedback_lens.analytics.ratings import AnalysisScope, base
from feedback_lens.ingest.parse import digest
from feedback_lens.language import decision
from feedback_lens.records import choices, history, load
from feedback_lens.storage.schema import reviews

from .plan import Clarify
from .structured_answer import change, rate, requirements
from .structured_plan import ISSUES


def query(c, s):
    q = base(c, s)[0]
    if s.versions:
        q = q.where(reviews.c.version.in_(s.versions))
    return q


def group_signature(snapshot, run, eligible):
    return digest([snapshot, run, [(i, g["members"]) for i, g in eligible.items()]])


def preview_matches(c, focus, run):
    """Validate both the published identity and the current persistent batch."""
    details = run.get("tool_results", {}).get("context_details", {})
    expected = details.get("preview")
    if expected != focus.get("preview"):
        return False
    if not expected:
        return True
    archive = run.get("archive_context", {})
    saved = (archive.get("preview") or {}).get("selection") or {}
    if not all("run" in item for item in (archive, saved)) or "quality_run" not in focus:
        return False
    batch = archive["run"]
    if not (focus["quality_run"] == saved["run"] == batch and saved.get("cutoff") == expected.get("cutoff")):
        return False
    if batch is None:
        return True  # Immediate groups are recomputed on the next exclusion.
    snapshot = run["tool_plan"]["scope"]["snapshot_id"]
    try:
        groups = load(c, batch, "quality", snapshot).body["groups"]
        eligible = {i: g for i, g in enumerate(groups, 1) if g["suspect"]}
        return group_signature(snapshot, batch, eligible) == expected["signature"]
    except (ValueError, KeyError, TypeError):
        return False


def quality_context(c, ctx, s, plan, *, cutoff=None):
    if ctx.run:
        groups = load(c, ctx.run, "quality", s.snapshot_id).body["groups"]
        log = history(c, ctx.run)[:cutoff]
    else:
        groups = quality.detect(
            c.execute(query(c, AnalysisScope(snapshot_id=s.snapshot_id))).mappings().all()
        )
        log = []
    eligible = {i: g for i, g in enumerate(groups, 1) if g["suspect"]}
    if any(i not in eligible for i in ctx.selection):
        raise Clarify("所选组并非该检测运行中的合格疑似组。")
    if ctx.mode == "exclude" and ctx.all_groups:
        ctx.selection = list(eligible)

    def union(indices):
        return sorted({rid for i in indices for rid in eligible[i]["members"]})

    sets = {
        "original": [],
        "scenario": union(eligible),
        "selected": union(ctx.selection),
        "human": sorted(int(i) for i, v in choices(log).items() if v == "排除"),
    }
    signature = group_signature(s.snapshot_id, ctx.run, eligible)
    if ctx.mode == "exclude" and ctx.resolution.get("arm") == "N":
        expected = ctx.previous["preview"]
        if expected["cutoff"] != len(log) or ctx.previous["quality_run"] != ctx.run:
            raise Clarify("检测批次或审核记录变化，请重新查看。")
    if ctx.mode == "exclude" and ctx.previous["preview"]["signature"] != signature:
        raise Clarify("检测组已变化，请重新查看再选择。")
    return {
        "groups": groups,
        "eligible": list(eligible),
        "signature": signature,
        "selection": {
            "run": ctx.run,
            "cutoff": len(log),
            "groups": sorted(set(ctx.selection)),
            "sets": sets,
        },
    }


def semantic_members(c, s, rows, details, parts, ctx, plan):
    selected = [r for r in rows if not s.stars or (r.rating or 0) in s.stars]
    q = query(c, s).where(reviews.c.id.in_([r.id for r in selected]))
    sem, docs, ids = semantics.project(c, s, q)
    groups = defaultdict(dict)
    counters = []
    for r in selected:
        doc = docs[r.id]["doc"]
        for op in (doc or {}).get("opinions", []):
            if r.text[op["start"] : op["end"]] != op["quote"]:
                raise ValueError("发布引用越界")
            ref = {
                "id": r.id,
                "topic": op["topic"],
                "quote": op["quote"],
                "source": docs[r.id]["source"],
            }
            if r.id in ids and decision({"opinions": [op]}, s.topic, s.intent):
                groups[op["topic"]][r.id] = ref
            elif s.intent == "投诉" and decision({"opinions": [op]}, s.topic, "表扬"):
                counters.append(ref)
    if set(ids) != {rid for group in groups.values() for rid in group} or sem["H"] != len(selected):
        raise ValueError("发布意见与成员不一致")
    key = digest([s.model_dump(mode="json"), sorted(ids)])
    if ctx.mode == "members" and key != ctx.previous["member_key"]:
        raise Clarify("当前发布的命中集合已变化，请先重查。")
    details["published"] = {
        "scope": s.model_dump(mode="json"),
        "summary": sem,
        "ids": sorted(ids),
        "topics": {k: list(v.values()) for k, v in groups.items()},
        "counter": [r for r in counters if r["topic"] in groups],
    }
    if plan.opinion:
        details["member_key"] = key
    else:
        parts.append(f"发布正文{s.intent} {sem['C']} 条，可判 {sem['D']}/{sem['H']}")
    if ctx.mode == "members":
        parts.append(f"按 {len(ids)} 条命中修订归纳，同一条可有多个主题，不代表独立用户数")
        parts.extend(
            f"{topic} {len(v)} 条，例如「{next(iter(v.values()))['quote']}」"
            for topic, v in groups.items()
        )
        if not ids:
            parts.append("没有可归纳的命中评论")
    if sem["D"] < sem["H"]:
        parts.append("覆盖不足，未判断的评论仍未知")
    elif not ids and sem["H"]:
        parts.append(f"当前发布口径未发现{s.intent}")


def quality_details(ctx, details, parts, outputs, rows, target):
    preview = ctx.preview
    visible = set(target) if ctx.mode == "risk" else {r.id for r in rows}
    groups = []
    for i, g in enumerate(preview["groups"], 1):
        hits = sorted(visible.intersection(g["members"]))
        if hits or i in ctx.selection:
            groups.append({**g, "number": i, "matching": hits, "size": len(g["members"])})
    details["groups"] = groups
    details["preview"] = {k: preview[k] for k in ["eligible", "signature"]}
    details["preview"]["cutoff"] = preview["selection"]["cutoff"]
    if (
        ctx.previous
        and ctx.previous["preview"]
        and ctx.previous["preview"]["cutoff"] != details["preview"]["cutoff"]
    ):
        parts.append("人工审核记录已更新，已重算")
    parts.append(
        f"当前范围涉及 {sum(bool(g['matching']) and g['suspect'] for g in groups)} 个合格疑似组，完整检测共 {len(preview['eligible'])} 组"
    )
    if ctx.mode == "risk":
        hits = {i for g in groups for i in g["matching"]}
        parts.append(
            f"同文或相似组与 {len(target)} 条主问题相交 {len(hits)} 条。时间覆盖不足时仅作同文提示。真实故障或合成模板也会重复，缺乏校准依据，不能估算水军概率或认定身份"
        )
    if "quality_compare" not in outputs:
        return
    compare = outputs["quality_compare"]
    ranks = outputs["rank_topics"]["columns"]
    baseline = compare["columns"]["original"]["delta"]
    details["scenarios"] = {}
    for name, col in compare["columns"].items():
        removed = set(compare["sets"][name])
        comparisons = []
        for g in col["groups"]:
            data = [r for r in rows if r.version == g["version"]]
            excluded = [r.id for r in data if r.id in removed]
            remaining = [r.id for r in data if r.id not in removed]
            if len(remaining) != g["total"]:
                raise ValueError("暂排数与结果不一致")
            comparisons.append(
                {
                    "version": g["version"],
                    "removed": excluded,
                    "remaining": remaining,
                    "rated_removed": sum(r.id in removed and bool(r.rating) for r in data),
                    "low_removed": sum(r.id in removed and r.rating in (1, 2) for r in data),
                }
            )
        delta = col["delta"]
        diff = round(delta - baseline, 2) if baseline is not None and delta is not None else None
        same = (
            None if diff is None else (delta > 0) - (delta < 0) == (baseline > 0) - (baseline < 0)
        )
        leaders = ranks[name]["leaders"]
        unchanged = bool(leaders) and leaders == ranks["original"]["leaders"]
        details["scenarios"][name] = {
            "versions": comparisons,
            "change_pp": diff,
            "same_direction": same,
            "same_leader": unchanged,
        }
        parts.append(
            {"selected": "仅排所选", "original": "原始", "human": "人工", "scenario": "全部疑似"}[
                name
            ]
            + " "
            + " → ".join(
                f"{g['version']} 扣 {len(v['removed'])}，低分 {rate(g['low'], g['rated'])}"
                for g, v in zip(col["groups"], comparisons, strict=True)
            )
            + "，相对原差 "
            + change(diff)
            + (
                "，不可比"
                if same is None
                else ("，方向保留" if same else "，方向改变")
                + ("，首位保留" if unchanged else "，首位变化或为空")
            )
        )
    if not compare["sets"]["selected"]:
        parts.append("所选与当前范围交集为空，结果未改变")


def rating_members(details, scope, plan, version, rows, group):
    """Use the same metric and star bindings as the answer, checking against SQL."""
    req = requirements(scope, plan)
    if req["target"] != "ratings":
        return
    members = details["members"]
    for metric in req["metrics"]:
        if metric == "overview":
            continue
        stars = plan.metric_stars.get(metric, scope.stars)
        eligible = set(stars or range(6))
        if metric == "mean" or (metric == "share" and not stars):
            eligible.discard(0)
        selected = [r for r in rows if (r.rating or 0) in eligible]
        expected = group.get("by_metric", {}).get(metric, group["selected"])
        key = f"{version} {metric}"
        if metric == "mean":
            if (
                len(selected) != expected["rated"]
                or sum(r.rating for r in selected) != expected["score"]
            ):
                raise ValueError("均分明细与计分人数或总分不符")
        else:
            count = expected["rated"] if metric == "share" and not stars else expected["count"]
            if len(selected) != count:
                raise ValueError("指标明细与分子不符")
        if metric == "share":
            denominator = [r.id for r in rows if 0 in stars or r.rating]
            if len(denominator) != expected["share_denominator"]:
                raise ValueError("占比明细与分母不符")
            members[key + "_denominator"] = denominator
        details.setdefault("metric_scopes", {})[metric] = sorted(eligible)
        members[key] = [r.id for r in selected]


def describe(c, ctx, s, plan, outputs):
    rows = c.execute(query(c, s).order_by(reviews.c.posted_at.desc(), reviews.c.id)).all()
    stats = outputs.get("statistics")
    by_id = {r.id: r for r in rows}
    rank = outputs.get("rank_topics", {})
    if rank.get("active_column"):
        rank = rank["columns"][rank["active_column"]]
    leaders = rank.get("leaders", [])
    issue = ISSUES.get(plan.topic) if not plan.opinion else None
    if len(leaders) == 1:
        issue = leaders[0]
    topic = next((k for k, v in ISSUES.items() if v == issue), None)
    excluded = set(outputs.get("quality_compare", {}).get("sets", {}).get("selected", []))
    active = [r for r in rows if r.id not in excluded]
    low = [r.id for r in active if r.rating in (1, 2)]
    target = [i for i in low if (by_id[i].main_issue or "未分类") == issue]
    selected = [r.id for r in active if not s.stars or (r.rating or 0) in s.stars]
    details = {
        "topic": topic,
        "members": {"低分": low, "当前筛选": selected},
        "conclusion": {"leaders": leaders},
    }
    parts = []
    if stats:
        counts = Counter(r.version for r in rows)
        for g in stats["groups"]:
            if g["total"] != (counts[g["version"]] if s.versions else len(rows)):
                raise ValueError("基础成员不一致")
        details["conclusion"]["delta"] = stats["delta"]
    for index, v in enumerate(s.versions or [None]):
        subset = [r for r in active if not v or r.version == v]
        for label, ratings in [
            ("有效评分", [1, 2, 3, 4, 5]),
            ("低分", [1, 2]),
            ("高星", [4, 5]),
            ("缺评", [0]),
        ]:
            details["members"][f"{v or '全部'} {label}"] = [
                r.id for r in subset if (r.rating or 0) in ratings
            ]
        members = details["members"]
        members[f"{v or '全部'} 原始全部"] = [r.id for r in rows if not v or r.version == v]
        if stats and "quality_compare" not in outputs:
            rating_members(details, s, plan, v or "全部", subset, stats["groups"][index])
    if issue:
        details["members"][issue] = target
        if plan.topic and not plan.opinion:
            details["members"]["当前筛选"] = target
            if stats["count"] != len(target):
                raise ValueError("主问题范围与统计不一致")
            for bucket in outputs.get("retrieve_evidence", []):
                if bucket["role"] == "all_stars_counter":
                    continue
                if bucket["scope"].get("main_issue") != issue or any(
                    not set(ref["member_ids"]).issubset(target)
                    for refs in bucket["evidence"].values()
                    for ref in refs
                ):
                    raise ValueError("主问题证据成员越界")
        source = (
            outputs["quality_compare"]["columns"]["selected"]
            if "quality_compare" in outputs
            else stats
        )
        nums = source["issues"].get(issue, [0] * len(source["groups"]))
        if sum(nums) != len(target):
            raise ValueError("主问题明细与统计不符")
        details["conclusion"]["counts"] = nums
        parts.append(
            issue
            + " "
            + "、".join(
                f"{g['version']} {n} 条" for n, g in zip(nums, source["groups"], strict=True)
            )
        )
        if len(nums) == 2 and ctx.mode in {"existence", "cause", "risk"}:
            from .structured import rank_issues

            metric = next(
                (x for x in rank_issues(stats, "count")["items"] if x["issue"] == issue), None
            )
            parts.append(
                "旧版已有记录，并非新版才出现"
                if nums[0]
                else "本窗旧版未观察到，无法判断首次出现时间"
            )
            parts.append(
                " → ".join(rate(n, g["rated"]) for n, g in zip(nums, stats["groups"], strict=True))
                + f"，增量 {nums[1] - nums[0]:+d} 条，贡献 "
                + change(metric["contribution_pp"] if metric else None)
            )
        if ctx.mode == "cause":
            details["platforms"] = {
                p: [
                    {
                        "version": v,
                        "rated": sum(
                            r.platform == p and r.version == v and bool(r.rating) for r in rows
                        ),
                        "issue": sum(
                            by_id[i].platform == p and by_id[i].version == v for i in target
                        ),
                    }
                    for v in s.versions
                ]
                for p in sorted({r.platform for r in rows if r.platform})
            }
            parts.append("样本构成、设备网络与平台差异仍需对照核实")
    if plan.opinion:
        semantic_members(c, s, rows, details, parts, ctx, plan)
        if details["published"]["summary"] != stats["semantic"]:
            raise ValueError("语义分母不一致")
        details["members"]["正文命中"] = [
            r.id for r in rows if r.id in set(details["published"]["ids"])
        ]
    elif s.stars == [4, 5] or "compare" in plan.operations:
        if ctx.base["release"] and "quality" not in plan.operations:
            annotated = s.model_copy(
                update={
                    "release": ctx.base["release"],
                    "view": ctx.base["view"],
                    "intent": "表扬" if s.stars == [4, 5] else "投诉",
                }
            )
            semantic_members(c, annotated, rows, details, parts, ctx, plan)
        elif s.stars == [4, 5]:
            parts.append("高星按评分统计，不能等同正文表扬")
    if s.stars == [4, 5]:
        counts = Counter(by_id[i].text for i in selected)
        details["repetitions"] = [{"text": t, "count": n} for t, n in counts.most_common(5)]
        parts.extend(f"「{t}」同文 {n} 条" for t, n in counts.most_common(3))
    if "compare" in plan.operations and "rank" in plan.operations:
        parts.append("样本量与平台构成会影响比较，不能推断更新因果")
    if ctx.preview:
        quality_details(ctx, details, parts, outputs, rows, target)
    if ctx.resolution.get("changed"):
        parts.append("已重新核算变更条件 " + "、".join(ctx.resolution["changed"]))
    details["summary"] = "。".join(parts) or "已核对本轮范围与明细"
    return details
