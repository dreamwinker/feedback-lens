"""P2.1. Bind structural ranges before handing the residual to the A7.3 dialogue."""

import itertools
import re
from datetime import time, timedelta

from sqlalchemy import select

from feedback_lens.analytics.compare import catalog, label_for
from feedback_lens.analytics.ratings import AnalysisScope
from feedback_lens.analytics.ratings import base as validate_base
from feedback_lens.ingest.source import Source
from feedback_lens.storage.schema import artifacts, origins, releases, snapshots

from .plan import Clarify
from .structured_plan import REVISION_FILTER, TOKENS, interpret

WINDOW = re.compile(
    r"(?<!\d)(\d{4})[-年/](\d{1,2})[-月/](\d{1,2})日?\s*(?:至|到|~|～|—)\s*(?:(\d{4})[-年/])?(?:(\d{1,2})[-月/])?(\d{1,2})日?(?!\d)"
)
NAME = r"[A-Za-z][A-Za-z0-9_.-]*"
SOURCE = re.compile(rf"(?<![\w.-])({NAME})\s*(?:/|的)\s*({NAME})(?:\s*渠道)?", re.ASCII)
VERSION = re.compile(
    r"(?<![a-zA-Z0-9.])(?:(基准|目标)(?:版(?:本)?)?\s*)?[vV]?(\d+(?:\.\d+)+)(?![a-zA-Z0-9.])(?:\s*版(?:本)?)?"
)
# These operators qualify an entity. They cannot be passed to the legacy
# parser as free-standing filler after removing that entity.
VERSION_RELATION = re.compile(
    r"(?:(?:发布|上线|更新)\s*)?(?:[以之]\s*)?[前后]|以\s*[上下外]|及\s*以\s*[上下]|[<>≤≥]"
)
PLATFORM = re.compile(r"安卓|Android|苹果|iOS|全平台|全部平台", re.IGNORECASE)
ROLE = re.compile(r"新版本?|目标版|更新后|旧版本?|基准版|更新前|两版|双版")
ALL = {"platform": "", "stars": [], "versions": [], "mode": "all"}


def extract(q):
    spans = []

    def add(m, key, value, remove=True):
        spans.append(
            {
                "start": m.start(),
                "end": m.end(),
                "text": m[0],
                "field": key,
                "value": value,
                "source": "question",
                "target": "shared" if remove else "legacy",
                "transfer": remove,
            }
        )

    for m in SOURCE.finditer(q):
        add(m, "source", list(m.groups()))
    for m in re.finditer(r"快照\s*#?(\d+)(?![\d.])", q):
        add(m, "snapshot_id", int(m[1]))
    for m in WINDOW.finditer(q):
        y, mo, d, y2, mo2, d2 = m.groups()
        add(
            m,
            "window",
            [
                f"{int(y):04}-{int(mo):02}-{int(d):02}",
                f"{int(y2 or y):04}-{int(mo2 or mo):02}-{int(d2):02}",
            ],
        )
    for m in re.finditer(r"全期间?|全部时间", q):
        add(m, "window", [None, None])
    for m in VERSION.finditer(q):
        add(m, "version", {"role": m[1], "id": m[2]})
    for m in re.finditer(r"所有版本|全部版本", q):
        add(m, "all_versions", True)
    for m in re.finditer(r"清除平台(?:筛选|限制|条件)?", q):
        add(m, "clear_platform", "")
    for m in PLATFORM.finditer(q):
        add(
            m,
            "platform",
            {"安卓": "Android", "android": "Android", "苹果": "iOS", "ios": "iOS"}.get(
                m[0].lower(), ""
            ),
            False,
        )
    for m in ROLE.finditer(q):
        if not any(s["start"] <= m.start() < s["end"] for s in spans):
            add(m, "role", m[0], False)
    for entity in spans.copy():
        if entity["field"] not in {"version", "role", "all_versions"}:
            continue
        offset = entity["end"]
        while offset < len(q) and (q[offset].isspace() or q[offset] in "的，,、：:"):
            offset += 1
        relation = VERSION_RELATION.match(q, offset)
        if relation:
            add(
                relation,
                "version_relation",
                {"entity_start": entity["start"], "operator": re.sub(r"\s+", "", relation[0])},
                False,
            )
            spans[-1]["target"] = "unresolved"
    return sorted(spans, key=lambda s: s["start"])


def fields(ctx):
    obj = ctx.turn.analysis or ctx.turn.confirmed
    sent = set(obj.model_fields_set) if obj else set()
    if ctx.turn.confirmed:
        sent.update(["versions", "mode"])
    result = {}
    for k in AnalysisScope.model_fields:
        value = ctx.base.get(k)
        origin = (
            "request"
            if k in sent
            else "default"
            if obj
            else "context"
            if k in ctx.base
            else "missing"
        )
        state = "unset" if origin == "missing" else origin
        if k in sent:
            if (k in ALL and value == ALL[k]) or (k in ("start", "end") and value is None):
                state = "all"
            else:
                state = "explicit"
        result[k] = {"value": value, "source": origin, "state": state}
    return result


def coverage(c, sid):
    raw = c.scalar(
        select(origins.c.manifest)
        .join_from(origins, snapshots, origins.c.batch_id == snapshots.c.batch_id)
        .where(snapshots.c.id == sid)
    )
    return Source.model_validate(raw or {})


RESTART = re.compile(r"重新(?:查询|查|看|分析)")


def constraint_on_failure(ctx, message):
    """Keep only a reason and a safe hint. No question, plan or source to replay."""
    frame = ctx.resolution["frame"]
    stop = frame.get("stop")
    prior = ctx.old.get("constraint")
    if stop == "unresolved":
        return prior
    if stop and stop not in {"missing", "pending", "focus"}:
        return {"kind": stop, "message": message}
    if ctx.unbound:
        return {"kind": "unbound", "message": ctx.unbound["message"]}
    if stop == "focus":
        return {"kind": stop, "message": message}
    return prior


def bind(c, ctx, q):
    spans = extract(q)
    frame = {
        "text": q,
        "spans": spans,
        "fields": fields(ctx),
        "remaining": q,
        "indices": list(range(len(q))),
        "catalog_reads": [],
        "parent": ctx.parent,
    }
    ctx.resolution.update(planner="rc2.p2.1", frame=frame)

    # The semantic entry binds against the intact text. Only the leading
    # control span is excluded from the business projection (also on resume).
    transition = ctx.resolution.get("transition", {})
    action = (
        RESTART.match(q) if transition.get("kind") in {"restart", "supplement", "confirm"} else None
    )
    offset = action.end() if action else 0
    if action:
        frame["action"] = {
            "kind": "restart",
            "text": action[0],
            "start": 0,
            "end": offset,
            "source": "question" if transition["kind"] == "restart" else "pending",
        }
        ctx.previous = ctx.subject = None

    def stop(reason, message, unsupported=False):
        frame["stop"] = reason
        if unsupported:
            ctx.resolution["outcome"] = "unsupported"
        raise Clarify(message)

    def vals(k):
        return [s["value"] for s in spans if s["field"] == k]

    def one(k):
        values = vals(k)
        if len(values) > 1:
            stop(k, "请明确唯一的来源、时间或版本范围。")
        return values[0] if values else None

    def mark(k, v, origin="question", state="explicit"):
        frame.setdefault("resolved", {})[k] = {"value": v, "source": origin, "state": state}

    constraint = ctx.old.get("constraint")
    resolving = False
    if constraint:
        # A star, output type or platform cannot resolve a version relation.
        resolving = (
            constraint["kind"] == "version_relation"
            and not vals("version_relation")
            and (
                vals("version")
                or vals("role")
                or (
                    ctx.turn.analysis
                    and ctx.turn.analysis.mode == "single"
                    and ctx.turn.analysis.versions != (ctx.old.get("base") or {}).get("versions")
                )
            )
        )
        if RESTART.match(q):
            frame["recovery"] = "restart"
        elif resolving:
            frame["recovery"] = "explicit_version"
        elif constraint["kind"] == "source" and vals("snapshot_id"):
            frame["recovery"] = "explicit_snapshot"
        else:
            stop("unresolved", constraint["message"])
    if re.search(r"""["'“”‘’「」『』]""", q) and spans:
        stop("quoted", "请将引文与查询范围分开。")
    if vals("clear_platform"):
        # Even an early conflict must not make the next short turn fall back to base.
        ctx.missing = "subject"
    if vals("version_relation"):
        # Validate a submitted form in isolation. The rejected sentence contributes
        # no filters to the base, even on a session's first turn.
        if (
            (ctx.turn.analysis or ctx.turn.confirmed)
            and not ctx.run
            and not ctx.base.get("release")
        ):
            confirmed = AnalysisScope.model_validate(ctx.base)
            frame["catalog_reads"].append("confirmed_base")
            try:
                _, _, label = validate_base(c, confirmed)
            except ValueError:
                stop("source", "请核对确认筛选的来源、版本和平台。")
            ctx.valid_base = {**ctx.base, "label_version": label, "quality_run": None}
        # Inspect the remaining goal for independent restrictions. This projection
        # is diagnostic only. Never pass it to the executor.
        masked = list(q)
        for span in spans:
            if span["field"] in {"version_relation", "version", "window", "source", "snapshot_id"}:
                masked[span["start"] : span["end"]] = " " * (span["end"] - span["start"])
        interpret("".join(masked), unbound=ctx.unbound)
        if ctx.unbound:
            stop("compound", "版本关系尚未明确。" + ctx.unbound["message"])
        stop("version_relation", "请明确是按版本顺序还是按发布时间筛选，并指定版本或日期范围。")
    if any(a["end"] > b["start"] for a, b in itertools.pairwise(spans)):
        stop("overlap", "范围字段重叠，请分别标明。")
    if spans and re.search(r"排除|不要|不是|而非|不含|不看|非|除了|改为|更正|说反|取消", q):
        stop("operator", "请明确排除或修正后的条件，不能直接按包含条件执行。")
    if len(set(vals("platform"))) > 1:
        if re.search("分别|各自|分开", q):
            stop("parallel", "当前不能分列多个平台，请拆开查询。", True)
        stop("platform", "平台条件互斥，请明确选择一个平台或拆开查询。")
    transferred = [s for s in spans if s["transfer"]]
    # A version may be a decimal threshold. Do not strip its unit or comparator.
    if any(
        s["field"] == "version"
        and re.match(r"\s*(?:星|分|以上|以下|之前|之后|%|及以上|及以下)", q[s["end"] :])
        and not s["text"].endswith(("版", "版本"))
        for s in transferred
    ):
        stop("numeric", "请区分版本号、评分值和比较范围。")
    if any(
        s["field"] == "window"
        and re.match(r"\s*(?:之前|之后|以前|以后|前|后|以外|之外)", q[s["end"] :])
        for s in transferred
    ):
        stop("window_modifier", "请明确时间边界。")
    # Use only existing lexer categories. Distinct local filters cannot share one metric key.
    clauses = re.split(r"[，,；;]|以及|和|并且|再", q)
    seen = {}
    for clause in clauses:
        qualifiers = {
            str(d)
            for pat, d in TOKENS
            if d.keys() & {"stars", "platform", "version"} and pat.search(clause)
        }
        for pat, d in TOKENS:
            if "metric" in d and pat.search(clause):
                key = d["metric"]
                if key in seen and seen[key] != qualifiers:
                    stop("parallel", "同名指标的不同范围不能合并，请拆开查询。", True)
                seen[key] = qualifiers
    for s in transferred:
        # Removing a late filter could give an earlier goal a different scope.
        if any(
            p.search(q[: s["start"]])
            for p, payload in TOKENS
            if payload.keys() & {"op", "metric", "order", "opinion", "overview"}
        ):
            stop("late", "后置范围可能改变前一项，请将共同条件前置或拆开查询。")
    base = {k: v for k, v in ctx.base.items() if k != "quality_run"}
    given = ctx.turn.analysis or ctx.turn.confirmed
    if given:
        frame["explicit_fields"] = sorted(given.model_fields_set)
        frame["input_kind"] = "analysis" if ctx.turn.analysis else "confirmed"
    src = one("source")
    sid = one("snapshot_id")
    window = one("window")
    versions = vals("version")
    all_versions = one("all_versions")
    platforms = vals("platform")
    # Only a fully consumed supplement has been merged with the original
    # question. The older entry still receives a standalone fragment.
    if (
        ctx.waiting
        and not base
        and ctx.waiting.get("missing") == "scope"
        and not (src or sid)
        and transition.get("kind") not in {"supplement", "restart"}
    ):
        stop("pending", "请合并尚未完成的范围与原始问题后重查。")
    if not base and not (src or sid is not None):
        # No directory yet. Cache lexical evidence only, never a confirmed base.
        if transition:
            for span in spans:
                span["validation"] = "awaiting_source"
        missing = ["来源快照"]
        if not window:
            missing.append("时间窗口")
        if not (versions or all_versions):
            missing.append("版本范围")
        frame["missing"] = missing
        ctx.missing = "scope"
        stop("missing", "请补充" + "、".join(missing) + "。")
    frame["catalog_reads"].append("snapshot_dimensions")
    matches = [
        x
        for x in catalog(c)
        if (not src or [x["app"], x["channel"]] == src)
        and (sid is None or x["id"] == sid)
        and (not base or x["id"] == base["snapshot_id"])
    ]
    frame["candidates"] = [x["id"] for x in matches]
    if len(matches) != 1:
        stop(
            "source",
            "来源或快照不匹配，请核对。" if not matches else "同名来源有多个快照，请指定快照编号。",
        )
    snap = matches[0]
    sid = snap["id"]
    base["snapshot_id"] = sid
    mark(
        "snapshot_id",
        sid,
        "question"
        if vals("snapshot_id")
        else "catalog"
        if not ctx.base
        else frame["fields"]["snapshot_id"]["source"],
    )
    frame["catalog_reads"] += ["coverage", "release_order", "artifacts"]
    manifest = coverage(c, sid)
    order = c.execute(
        select(releases.c.version, releases.c.position, releases.c.published_at)
        .where(releases.c.app == snap["app"])
        .order_by(releases.c.position)
    ).all()
    visible = c.execute(
        select(artifacts.c.kind, artifacts.c.id).where(
            artifacts.c.snapshot_id == sid, artifacts.c.kind.in_(["release", "quality"])
        )
    ).all()
    frame["catalog"] = {
        "app": snap["app"],
        "channel": snap["channel"],
        "snapshot_id": sid,
        "label": snap["label"],
        "versions": sorted(snap["versions"]),
        "platforms": snap["platforms"],
        "observed": [str(snap["start"]), str(snap["end"])],
        "declared": manifest.model_dump(mode="json", exclude={"file_key", "name"}),
        "sequence": [list(r) for r in order],
        "ordered": snap["ordered"] and len({r.position for r in order}) == len(order),
        "artifacts": sorted([list(r) for r in visible]),
    }
    if any(
        k and (kind, k) not in visible
        for kind, k in [("release", base.get("release")), ("quality", ctx.run)]
    ):
        stop("artifact", "请核对当前快照的发布或检测批次。")
    supplied = given.model_fields_set if given else set(base)
    if window:
        if any(k in supplied and base[k] != v for k, v in zip(("start", "end"), window)):
            stop("time_conflict", "请确认要替换的起止时间。")
        for k, v in zip(("start", "end"), window):
            base[k] = v
            mark(k, v, state="explicit" if v else "all")
    if (
        resolving
        and not given
        and base.get("mode") == "pair"
        and len(versions) == 1
        and not versions[0]["role"]
        and not all_versions
        and not vals("role")
        and versions[0]["id"] in base["versions"]
    ):
        # Keep the ordered base available for later turns. Select only the named side.
        ctx.selected_version = "old" if versions[0]["id"] == base["versions"][0] else "new"
        frame["selected_version"] = ctx.selected_version
    elif versions or all_versions:
        ids = [v["id"] for v in versions]
        roles = [v["role"] for v in versions]
        if all_versions and ids or len(ids) > 2:
            stop("parallel", "不能无损表达并列范围，请拆开查询。", True)
        if len(ids) == 2:
            if set(roles) != {"基准", "目标"} or len(set(ids)) != 2:
                stop("order", "请指定两个不同版本的基准和目标。")
            ids = [ids[roles.index(k)] for k in ["基准", "目标"]]
        elif any(roles):
            stop("order", "请确认缺少的比较版本。")
        if ("mode" in supplied or "versions" in supplied or ctx.turn.confirmed) and ids != base[
            "versions"
        ]:
            stop("version_conflict", "请确认与当前筛选不同的版本范围。")
        if not set(ids) <= set(snap["versions"]):
            stop("version", "版本不属于当前快照，请核对。")
        base.update(mode=["all", "single", "pair"][len(ids)], versions=ids)
        mark("versions", ids, state="explicit" if ids else "all")
    missing = []
    # A submitted form is a complete snapshot. Only unanchored language lacks defaults.
    if "start" not in base:
        missing.append("时间窗口")
    if "versions" not in base:
        missing.append("版本范围")
    clearing = one("clear_platform") is not None
    if clearing:
        if not ctx.previous and not ctx.subject:
            # Record unresolved modifiers even when there is no focus to clear.
            edit = next(s for s in spans if s["field"] == "clear_platform")
            interpret(q[: edit["start"]] + " " + q[edit["end"] :], unbound=ctx.unbound)
            if ctx.unbound:
                stop("focus", ctx.unbound["message"])
            stop("focus", "当前没有可恢复的查询对象，请明确版本、星级和指标后重查。")
        if ctx.previous and (
            ctx.previous["topic"]
            or ctx.previous["intent"]["operations"] != ["ratings"]
            or ctx.previous["intent"]["opinion"]
        ):
            stop("focus", "请明确要保留的主题、版本和指标后重查。")
        if platforms or (given and base["platform"]):
            stop("platform_conflict", "清除与指定平台冲突，请确认。")
        base["platform"] = ""
        ctx.changed.add("platform")
        ctx.resolution["changed"] = sorted(ctx.changed)
        mark("platform", "", state="clear")
    if platforms:
        if platforms[0] and platforms[0] not in snap["platforms"]:
            stop("platform", "平台不属于该快照。")
        if (
            given
            and "platform" in given.model_fields_set
            and platforms[0] != base["platform"]
            and not (ctx.resolution.get("arm") == "N" and not base["platform"] and platforms[0])
        ):
            stop("platform_conflict", "平台与本轮确认筛选冲突，请明确平台。")
        mark("platform", platforms[0], state="explicit" if platforms[0] else "all")
    if missing:
        frame["missing"] = missing
        ctx.missing = "scope"
        stop("missing", "请补充" + "、".join(missing) + "。")
    if base.get("mode") == "pair" and bool(base.get("start")) != bool(base.get("end")):
        stop("window", "请确认共同起止日期。")
    frame["requested_window"] = [base["start"], base["end"]]
    if base["mode"] == "pair" and not any(frame["requested_window"]):
        if not (
            manifest.complete
            and manifest.zone == "Asia/Shanghai"
            and manifest.start.time() == manifest.end.time() == time.min
            and manifest.start.date() <= snap["start"] <= snap["end"] < manifest.end.date()
        ):
            stop("coverage", "双版全期没有可证明的共同完整窗口，请明确起止日期。", True)
        base.update(
            start=str(manifest.start.date()), end=str(manifest.end.date() - timedelta(days=1))
        )
        for k in ("start", "end"):
            mark(k, base[k], "declared_complete")
    try:
        scope = AnalysisScope.model_validate(base)
        frame["catalog_reads"].append("label")
        label = label_for(c, scope)
    except ValueError:
        stop("invalid", "请核对日期、标签和筛选范围。")
    if (
        not set(scope.versions) <= set(snap["versions"])
        or scope.platform
        and scope.platform not in snap["platforms"]
    ):
        stop("catalog", "版本或平台不属于当前快照。")
    ctx.base = scope.model_dump(mode="json")
    ctx.base["label_version"] = label
    if not given and not ctx.old["base"]:
        ctx.resolution["source"] = "question"
    bound = dict(ctx.base, app=snap["app"], channel=snap["channel"])
    if platforms:
        bound["platform"] = platforms[0]
    elif ctx.previous and "platform" not in ctx.changed:
        bound["platform"] = ctx.previous["platform"]
    frame["bound"] = bound
    frame["release_evidence"] = (
        "positions_only"
        if not all(r.published_at for r in order) or not order
        else "timestamps_available"
    )
    roles = {
        "new"
        if x.startswith(("新", "目标", "更新后"))
        else "old"
        if x.startswith(("旧", "基准", "更新前"))
        else "pair"
        for x in vals("role")
    }
    if ctx.selected_version:
        roles.add(ctx.selected_version)
    target = bound.copy()
    if len(roles) > 1:
        stop("parallel", "无法无损表达并列版本目标，请拆开查询。", True)
    if roles:
        if scope.mode != "pair":
            stop("order", "请指定有序版本对。")
        role = next(iter(roles))
        if role != "pair":
            target.update(mode="single", versions=[scope.versions[int(role == "new")]])
    elif (
        ctx.previous
        and scope.mode == "pair"
        and ctx.previous["version"] in ("new", "old")
        and not (ctx.changed - {"platform"})
        and not q.startswith("重新")
    ):
        target.update(
            mode="single", versions=[scope.versions[int(ctx.previous["version"] == "new")]]
        )
    if clearing and ctx.previous and not ctx.subject:
        target["stars"] = ctx.previous["stars"]
        frame["retained"] = {
            "run_id": ctx.previous["run_id"],
            "stars": target["stars"],
            "version": ctx.previous["version"],
        }
    frame["target"] = target
    frame["target_origin"] = "question" if roles else "focus" if target != bound else "bound"
    for k, v in bound.items():
        if k not in frame["resolved"]:
            origin = frame["fields"].get(k, {}).get("source", "catalog")
            if k == "label_version" and not base.get(k):
                origin = "catalog"
            if origin == "missing":
                origin = "default"
            if k == "mode" and (versions or all_versions):
                origin = "question"
            if k == "platform" and ctx.previous and "platform" not in ctx.changed:
                origin = "focus"
            mark(
                k,
                v,
                origin,
                frame["fields"].get(k, {}).get("state", origin)
                if origin in ("request", "context")
                else origin,
            )
    removed = {i for s in transferred for i in range(s["start"], s["end"])}
    indices = [i for i in range(offset, len(q)) if i not in removed]
    remaining = "".join(q[i] for i in indices)
    frame.update(indices=indices, remaining=remaining)
    for s in spans:
        s["transferred"] = s["transfer"]
    if any(
        a + 1 != b and q[a].isalnum() and q[b].isalnum() for a, b in itertools.pairwise(indices)
    ):
        stop("join", "范围片段切断词语，请用空格或逗号分隔。")
    if clearing and not remaining.strip(" ，,。？！?!"):
        ctx.clear_only = True
    return remaining


def target_stars(ctx, scope, proposal):
    """Complete a single rating target before bind_scope runs, never from its result."""
    frame = ctx.resolution.get("frame")
    if not frame or not proposal or "retained" in frame:
        return
    if proposal.operations != ["ratings"] or len(proposal.metrics) > 1 or proposal.opinion:
        return
    if proposal.stars != "same":
        stars = REVISION_FILTER[proposal.stars]
        source = "focus" if ctx.replay else "question"
    elif proposal.topic:
        stars = [1, 2]
        source = "issue"
    else:
        stars = scope.stars
        source = "focus" if "inherited_stars" in ctx.resolution else "scope"
    frame["target"]["stars"] = list(stars)
    frame["star_origin"] = source


def guard(ctx, scope):
    """Never allow the old parser to silently overwrite a transferred constraint."""
    frame = ctx.resolution.get("frame")
    if not frame:
        return
    explicit = {s["field"] for s in frame["spans"]}
    # In an existence check, "new" names one side of a comparison, not a filter.
    if ctx.mode == "existence" and "role" in explicit and frame["bound"]["mode"] == "pair":
        frame["role_reference"] = frame["target"]["versions"]
        frame["target"] = frame["bound"].copy()
        frame["target_origin"] = "comparison"
    actual = scope.model_dump(mode="json")
    frame["compiled_scope"] = actual
    keys = {"snapshot_id", "start", "end", "label_version"}
    if explicit & {"version", "all_versions", "role"}:
        keys.update(["mode", "versions"])
    if "clear_platform" in explicit:
        keys.update(["mode", "versions"])
    if "retained" in frame or "star_origin" in frame:
        keys.add("stars")
    if explicit & {"platform", "clear_platform"}:
        keys.add("platform")
    if any(actual[k] != frame["target"][k] for k in keys):
        frame["stop"] = "lossy"
        raise Clarify("执行范围与原始条件不一致，请拆开查询。")
