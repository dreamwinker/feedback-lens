"""Turn-local edits. A missing star span cannot express a removal by itself."""

import re

from .plan import Clarify
from .structured_plan import REVISION_FILTER

_NUM = r"(?:[一二三四五1-5]颗?星|高星|低星|低分|缺评)"
_FIELD = rf"(?:星级|星数|评分|星等|{_NUM})(?:的)?(?:筛选|限定|限制|条件|过滤|约束)?"
_REMOVE = r"(?:取消|撤掉|撤销|去掉|清除|移除|解除|清空|清掉|删除|拿掉|去除|放开)"
_OLD = r"(?:上轮|之前|原来|原先|刚才|先前|当前|原有)的?"
# The verb and its object may occur in either order. Only neutral particles
# can bridge their spans. Unknown modifiers do not prove permission.
_BREAK = re.compile(r"[，,；;。！？?!\n]")
_PARTICLES = re.compile(
    r"\s+|暂时|现在|先行|先|暂且|暂|目前|请|给|都|全部|直接|一下|掉|再|把|对|按|将|的"
)
_PRESERVE = re.compile(r"保留|沿用|维持(?:不变)?|保持(?:不变)?|照旧|不动|不变")
_BUCKET = re.compile(r"(?:这|那|上|该|同)(?:一|个)?(?:档|星级|分段|分数段|档位)")
_NO_NEED = re.compile(r"不需要|不必|无需|不用")
_NEGATIVE = re.compile(r"不|未(?!评分|打星)|(?<!分)别|勿|莫|无须|无需|禁止|拒绝")
_QUESTION = re.compile(
    r"是否|要不要|还是|要是|如果|假如|能否|不确定|可能|大概|也许|酌情|吗|不算|不含|排除|除了"
)
_STOP_FILTER = re.compile(
    rf"(?:不再|不要再)(?:只看|只算|限定|限制|限于)(?:为)?{_NUM}"
    rf"|(?:不再|不)(?:按{_FIELD}(?:筛选|过滤|限制)|(?:限制|限定|限){_FIELD})"
    rf"|{_FIELD}(?:不再限制|不限|不做限制|不限制|不设限)"
)
_SWITCH = re.compile(r"(?:移(?:动)?|切(?:换)?|转(?:换)?|换|调(?:整)?|改)(?:到|至)\s*$")
_CHANGE = re.compile(r"改成|换成|换为|改为|替换|改看|改查|移到|移至|切换|换到|改用|切到|转到")
_CONDITION = re.compile(r"(?:星级|星数|评分|星等)(?:的)?(?:筛选|限定|限制|条件|过滤|约束)")


def _clauses(text):
    start = 0
    for end in _BREAK.finditer(text):
        if end.start() > start:
            yield start, text[start : end.start()]
        start = end.end()
    if start < len(text):
        yield start, text[start:]


def _neutral(fragment):
    return not _PARTICLES.sub("", re.sub(_OLD, "", fragment))


def _direct(text, start, end, prefix):
    """A request to change scope needs a direct instruction, not a mention or a question."""
    if not _neutral(prefix):
        raise Clarify("无法确定是否要求现在变更范围，请确认。")
    tail = text[end:].lstrip()
    # Preserve punctuation: a question mark ends a clause but changes its force.
    if tail.startswith("不"):
        raise Clarify("请确认是否要执行这项变更。")
    for offset, clause in _clauses(text):
        if offset <= start < offset + len(clause):
            if text[offset + len(clause) :].startswith(("?", "？")):
                raise Clarify("请确认要执行的操作。")
            continue
        # A detached veto can refer back to the operation. An explicit invariant
        # such as 口径不变 has its own subject and is not a veto.
        if re.search(r"(?:别|勿|不要|不必|不需要|不用|暂不)\s*$", clause):
            raise Clarify("检测到未说明对象的否定，请确认变更。")


def _star_command(text):
    """Locate the operator and its argument before resolving its polarity."""
    commands = []
    for offset, clause in _clauses(text):
        field = re.search(_FIELD, clause)
        if not field:
            continue
        stop = _STOP_FILTER.search(clause)
        remove = re.search(_REMOVE, clause)
        keep = _PRESERVE.search(clause)
        if stop:
            if remove or keep or _NEGATIVE.search(clause[: stop.start()]):
                raise Clarify("请确认要保留还是解除星级筛选。")
            _direct(text, offset + stop.start(), offset + stop.end(), clause[: stop.start()])
            commands.append(("clear", offset + stop.start(), offset + stop.end()))
            continue
        if (remove and keep) or (_QUESTION.search(clause) and (remove or keep)):
            raise Clarify("请明确星级变更的方向。")
        op = remove or keep
        if not op:
            continue
        left, right = sorted((field, op), key=lambda m: m.start())
        gap = clause[left.end() : right.start()]
        prefix = clause[: left.start()]
        # The modifier can precede the entire phrase or qualify the verb.
        context = prefix + " " + gap
        modal = _NO_NEED.search(context)
        if modal:
            context = context[: modal.start()] + context[modal.end() :]
        if _NEGATIVE.search(context) or (modal and not remove):
            raise Clarify("请明确是否要调整当前星级筛选。")
        gap = _NO_NEED.sub("", gap)
        if not _neutral(gap) or (
            remove and modal and modal.start() > len(prefix) and left is remove
        ):
            raise Clarify("未能确定操作修饰的是哪个筛选，请确认。")
        if remove and re.fullmatch(_NUM, field[0]):
            raise Clarify("请区分去掉筛选与排除某档评论。")
        if remove and field[0] == "评分":
            raise Clarify("请明确要解除的星级筛选。")
        kind = "retain" if keep or modal else "clear"
        _direct(text, offset + left.start(), offset + right.end(), _NO_NEED.sub("", prefix))
        begin = min(left.start(), modal.start()) if modal else left.start()
        commands.append((kind, offset + begin, offset + right.end()))
    if not commands:
        if (_CONDITION.search(text) and not (_CHANGE.search(text) and re.search(_NUM, text))) or (
            re.search(_REMOVE, text) and re.search(_FIELD, text)
        ):
            raise Clarify("请明确星级条件是否变更以及变更后的范围。")
        return None
    if len(commands) != 1 or _QUESTION.search(text):
        raise Clarify("星级变更有多个解释，请拆开说明。")
    kind, i, j = commands[0]
    remaining = text[:i] + " " + text[j:]
    if (
        re.search(_REMOVE, remaining)
        or (kind == "clear" and re.search(r"保留|维持|改回|恢复|沿用原筛选", remaining))
        or (
            kind == "retain"
            and re.search(r"整体|不限星级|全部星级", remaining)
            and _NO_NEED.search(text)
        )
    ):
        raise Clarify("星级限定与要求的范围冲突，请确认。")
    return kind, i, j


_INVARIANT = re.compile(r"(?:口径|条件|星级|指标|范围)不变")


def _affirm_move(text, spans):
    """An endpoint alone is not authority to change versions."""
    targets = [s for s in spans if s["field"] in ("role", "version", "all_versions")]
    if not targets:
        return
    for offset, clause in _clauses(text):
        if not (
            any(offset <= s["start"] < offset + len(clause) for s in targets)
            or _CHANGE.search(clause)
            or "版本" in clause
        ):
            continue
        # A fixed basis is compatible with an affirmative destination.
        decision = _INVARIANT.sub("", clause)
        if len(targets) == 1 and offset <= targets[0]["start"] < offset + len(clause):
            prefix = clause[: targets[0]["start"] - offset]
            verb = _SWITCH.search(prefix) or _CHANGE.search(prefix)
            if verb:
                lead = re.sub(r"只|那|版本", "", _INVARIANT.sub("", prefix[: verb.start()]))
                _direct(text, offset + verb.start(), targets[0]["end"], lead)
        if _NEGATIVE.search(decision) or _QUESTION.search(decision):
            raise Clarify("未能确认版本切换指令，请指定要使用的版本。")


def single_destination(text, fields):
    if len(fields) != 1 or fields[0]["field"] == "all_versions":
        return False
    prefix = text[: fields[0]["start"]]
    return bool(
        _SWITCH.search(prefix)
        and not re.search(
            r"从|对比|比较|相比|方向|正向|逆向|反向|顺序|百分点|差值|还是|不要|别|不切|不换", text
        )
    )


def classify(ctx, q, proposal, spans, hits, metrics, star_names):
    """Return a local edit plus the text outside the removal object."""
    prev = ctx.previous
    mask = q
    kind = None
    replacement = re.search(
        rf"({_NUM})(?:的)?(?:筛选|限制|条件|限定)?(?:改成|改为|换为|换成|替换为)({_NUM})", q
    )
    if prev:
        _affirm_move(q, spans)
    command = _star_command(q)
    if command:
        if not prev:
            raise Clarify("请先确认要编辑的星级范围。")
        kind, i, j = command
        if kind == "clear" and (ctx.base.get("stars") or (ctx.old.get("base") or {}).get("stars")):
            raise Clarify("请先调整已确认的星级范围。")
        if not prev["stars"] or prev["intent"]["metric_stars"]:
            raise Clarify("请明确要编辑的局部星级。")
        current = []
        for start, end, key in hits:
            if i <= start < end <= j:
                if REVISION_FILTER.get(key) != prev["stars"]:
                    raise Clarify("编辑指向的星级与上一轮不一致。")
            elif kind == "clear" and _CHANGE.search(q[j:start]):
                current.append((start, end, key))
            else:
                raise Clarify("请确认变更后的目标星级。")
        mask = q[:i] + " " * (j - i) + q[j:]
        hits = current
        if current:
            kind = "replace"
    elif replacement:
        if (
            not prev
            or _QUESTION.search(q)
            or _NEGATIVE.search(q)
            or len(hits) != 2
            or REVISION_FILTER[hits[0][2]] != prev["stars"]
        ):
            raise Clarify("原星级不匹配或替换目标不明确。")
        i, j, _ = hits[0]
        mask = q[:i] + " " * (j - i) + q[j:]
        hits = hits[1:]
        kind = "replace"
    elif (
        prev
        and prev["stars"]
        and (
            re.search(
                rf"{_REMOVE}(?:掉)?(?:限制|筛选|条件)|{_FIELD}.{{0,5}}(?:放一放|再说|算了|怎么办|改一下|换一下|处理)",
                q,
            )
            or (hits and re.search(r"不算|不选|不要|别看|不想|还是", q))
        )
    ):
        raise Clarify("请指出要改动的筛选和目标范围。")
    # In a quality comparison the existing exclusion validator owns star spans:
    # the low-rate numerator does not replace the review population.
    elif (
        prev
        and hits
        and not any(g.指标 == "暂排" for g in proposal.目标)
        and re.search(r"改成|换成|换为|替换|改为|改看|改查|只看", q)
    ):
        kind = "replace"

    # Asking for examples changes the output, not the review population. A model
    # may call this a new query even when it omitted the last explicit filter.
    if not kind and any(g.指标 == "原文" for g in proposal.目标):
        from .scope_frame import RESTART

        if _BUCKET.search(q) and not hits and (not prev or not prev["stars"]):
            raise Clarify("请指定要查看原文的星级。")
        if (
            prev
            and not RESTART.match(q)
            and proposal.主题 == "无"
            and {g.指标 for g in proposal.目标} <= {"原文", "条数", "占比"}
            and (prev["stars"] or prev["platform"] or prev["version"] in ("old", "new"))
        ):
            kind = "replace" if hits else "retain"

    # A range-only move has no independent metric. Match the residue, not a question.
    if (
        prev
        and not kind
        and not hits
        and any(s["field"] in ("role", "version", "platform") for s in spans)
    ):
        rest = list(q)
        for s in spans:
            if s["field"] in ("role", "version", "platform"):
                rest[s["start"] : s["end"]] = " " * (s["end"] - s["start"])
        residue = re.sub(
            r"维持|保持|沿用|照旧|不变|同样|同一|相同|口径|这个|指标|请|再|只|平台|版本|端|呢|那|重算|算|看|"
            r"切换|移动|转到|移到|移至|换到|切到|改用|改成|改为|换成|到|至|[，。！？,!?；;\s]",
            "",
            "".join(rest),
        )
        if not residue and len(proposal.目标) == 1:
            goal = proposal.目标[0]
            prior = prev["intent"]
            if goal.指标 == "沿用" or (
                prior["metrics"] == [metrics.get(goal.指标)] and prior["operations"] == ["ratings"]
            ):
                if (
                    goal.星级 != "不限"
                    and REVISION_FILTER.get(star_names[goal.星级]) != prev["stars"]
                ):
                    raise Clarify("模型星级与保留的范围冲突。")
                kind = "move"
            elif proposal.动作 == "查询":
                raise Clarify("范围变化不能引入未经要求的新指标。")
    if not kind:
        return None, mask
    if proposal.动作 not in ("查询", "改口", "延续"):
        raise Clarify("请确认本次筛选变更。")
    if (
        (prev["intent"]["opinion"] and not ctx.resolution.get("inherited_opinion"))
        or prev["intent"]["topic"]
        or prev.get("preview")
    ):
        raise Clarify("请核对前轮正文或检测范围后重新查询。")
    if ctx.changed - {"platform"}:
        raise Clarify("确认范围已改变，请重新确认要延续的条件。")
    if kind == "replace":
        options = {key for _, _, key in hits}
        if len(options) != 1:
            raise Clarify("请指定唯一的新星级。")
        stars = REVISION_FILTER[next(iter(options))]
    else:
        stars = [] if kind == "clear" else prev["stars"]
    if kind == "clear" and any(g.星级 != "不限" for g in proposal.目标):
        raise Clarify("计划与撤销星级筛选的要求冲突。")
    return {
        "kind": kind,
        "stars": list(stars),
        "evidence": q[command[1] : command[2]] if command else None,
    }, mask


def constrain(ctx, edit, role, platform, prior):
    """Preserve the confirmed source and the dimensions that the user did not edit."""
    base = ctx.old["base"]
    versions = list(base["versions"])
    if role in ("old", "new"):
        if base["mode"] != "pair":
            raise Clarify("请确认有序版本对。")
        versions = [versions[int(role == "new")]]
    edit["scope"] = {k: base[k] for k in ("snapshot_id", "start", "end", "label_version")}
    edit["scope"].update(
        versions=versions,
        platform=prior["platform"] if platform == "same" else "" if platform == "all" else platform,
        stars=edit["stars"],
    )
    edit["metric_stars"] = prior["intent"]["metric_stars"] if edit["kind"] == "move" else {}
    if edit["kind"] == "move":
        edit["metrics"] = prior["intent"]["metrics"]
        edit["operations"] = prior["intent"]["operations"]


def check_authority(ctx, plan, scope):
    """Veto unauthorized effects from raw words + last verified state, never rating_edit."""
    prior = ctx.old.get("focus")
    text = ctx.resolution.get("raw_input")
    if not prior or not text:
        return
    old = prior["stars"]
    actual = scope.stars
    for offset, clause in _clauses(text):
        field = re.search(_FIELD, clause)
        if not field or not old:
            continue
        # Review the effect on the population independently of which transition
        # was compiled. Negating a filter and negating its removal have opposite effects.
        remove = re.search(_REMOVE, clause)
        if remove:
            veto = _NEGATIVE.search(clause[: remove.start()])
            if veto:
                if actual != old or plan.metric_stars != prior["intent"]["metric_stars"]:
                    raise Clarify("原句没有授权变更星级范围。")
            else:
                tail = text[offset + max(remove.end(), field.end()) :]
                new_filter = _CHANGE.search(tail) and re.search(_NUM, tail)
                if not new_filter and (actual or plan.metric_stars):
                    raise Clarify("已要求清除星级条件，执行范围仍受限。")
        elif _STOP_FILTER.search(clause) and (actual or plan.metric_stars):
            raise Clarify("原句已解除星级筛选，请确认执行范围。")
        elif _PRESERVE.search(clause) and actual != old:
            raise Clarify("用户要求保留的星级范围发生变化。")

    # Compare the *effective* version IDs, including a change introduced after binding.
    base = ctx.old["base"]
    was = base["versions"]
    if prior["version"] in ("old", "new") and base["mode"] == "pair":
        was = [was[int(prior["version"] == "new")]]
    if scope.versions != was:
        from .scope_frame import extract

        endpoints = [s for s in extract(text) if s["field"] in ("version", "role", "all_versions")]
        for offset, clause in _clauses(text):
            has_endpoint = any(offset <= s["start"] < offset + len(clause) for s in endpoints)
            if not (has_endpoint or _CHANGE.search(clause)):
                continue
            if _NEGATIVE.search(_INVARIANT.sub("", clause)) or _QUESTION.search(clause):
                raise Clarify("原句没有肯定授权切换版本。")
        if not endpoints and base["mode"] == "pair" and len(was) == 1 and len(scope.versions) == 1:
            raise Clarify("切换版本缺少原文依据。")


def check_examples(ctx, scope, plan):
    """Before any retrieval, compare the final target to the verified parent.

    Check the user's original text even when the planner has reset ctx.previous.
    Only plain review samples use this contract. Ranking, issue and opinion
    evidence have their own role-specific membership checks.
    """
    if (
        "quotes" not in plan.operations
        or set(plan.operations) - {"quotes", "ratings"}
        or plan.topic
        or plan.opinion
    ):
        return
    from .pilot import stars_in
    from .scope_frame import RESTART, extract

    text = ctx.turn.question.strip()
    parent = ctx.old.get("focus")
    hits = stars_in(text)
    # Compare with the explicit target, even if a future planner discards it.
    # A clear instruction can itself mention the old stars, e.g. 移除四星筛选.
    edit = _star_command(text)
    if hits and not edit and len(hits) == 1 and scope.stars != REVISION_FILTER[hits[0][2]]:
        raise Clarify("原文星级与要求不一致，请确认。")
    if (
        _BUCKET.search(text)
        and not hits
        and (not parent or not parent["stars"] or ctx.resolution.get("reset"))
    ):
        raise Clarify("请先确认要查看的星级。")
    if not parent or ctx.resolution.get("reset") or RESTART.match(text):
        return
    fields = {s["field"] for s in extract(text)}
    if not hits and (not edit or edit[0] != "clear"):
        if parent["intent"]["metric_stars"] or parent["topic"] or parent["intent"]["opinion"]:
            raise Clarify("前轮有多个指标或主题，请明确要取原文的范围。")
        if parent["stars"] and scope.stars != parent["stars"]:
            raise Clarify("原文范围未保留上轮星级，请指定要查看的星级。")
    if (not (fields & {"platform", "clear_platform"} or "platform" in ctx.changed)) and (
        scope.platform != parent["platform"]
    ):
        raise Clarify("原文范围未保留前轮平台，请确认平台。")
    if not (fields & {"role", "version", "all_versions"} or "versions" in ctx.changed):
        base = ctx.old["base"]
        versions = base["versions"]
        if parent["version"] in ("old", "new") and base["mode"] == "pair":
            versions = [versions[int(parent["version"] == "new")]]
        if scope.versions != versions:
            raise Clarify("原文范围未保留前轮版本，请确认版本。")
