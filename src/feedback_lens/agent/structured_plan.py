"""A7.2 vocabulary, proposal and deterministic binding of one shared scope."""

import re
from typing import Literal

from pydantic import Field

from .plan import Clarify, Strict

Operation = Literal[
    "ratings", "compare", "rank", "opinions", "quotes", "quality", "cause", "clarify"
]
Order = Literal["count", "increase", "rise", "fall", "impact"]


Metric = Literal["count", "share", "mean", "distribution"]
ISSUES = {
    "播放": "播放卡顿",
    "下载": "离线下载",
    "登录": "登录",
    "付费": "课程退款",
    "通知": "通知",
}


class OutputChoice(Strict):
    output: Literal["均分", "分布", "原文", "均分和原文", "分布和原文", "澄清"]

    def slots(self):
        names = {"均分": "mean", "分布": "distribution", "原文": "quotes"}
        return [names[key] for key in self.output.split("和") if key in names]


class ToolProposal(Strict):
    operations: list[Operation] = Field(min_length=1, max_length=6)
    metrics: list[Metric] = Field(default_factory=list, max_length=4)
    version: Literal["same", "new", "old", "pair"] = "same"
    stars: Literal["same", "high", "low", "five", "four", "three", "two", "one", "missing"] = "same"
    order: Order | None = None
    opinion: Literal["投诉", "表扬"] | None = None
    platform: Literal["same", "Android", "iOS", "all"] = "same"
    topic: Literal["播放", "下载", "登录", "付费", "课程", "通知", "稳定性", "界面"] | None = None


# Each token binds a set of typed conditions. Longest match preserves compound terms.
TOKENS = [
    (r"对?(?:低分率|差评率)上升贡献最大|拉高最多", {"order": "rise"}),
    (r"对?(?:低分率|差评率)下降贡献最大|拉低最多", {"order": "fall"}),
    (r"增加条数最多|增量最大|增长条数最多|增长最多", {"order": "increase"}),
    (r"影响幅度最大|绝对贡献最大", {"order": "impact"}),
    (r"数量最多|条数最多|最多", {"order": "count"}),
    (r"主问题|哪些类型|什么类型|哪类|哪种|有哪些问题", {"op": "rank"}),
    (r"给几条原话|代表评论|代表原文|原文|原话|例子|举例|证据|有哪些", {"op": "quotes"}),
    (r"整体评价如何|整体评价|整体口碑|整体表现|两版评价如何", {"op": "compare", "overview": True}),
    (r"比较|对比|并排|变化|相比", {"op": "compare"}),
    (r"(?:评分|星级)?分布", {"metric": "distribution"}),
    (r"均分|平均分", {"metric": "mean"}),
    (r"占比|比例|占多少", {"metric": "share"}),
    (r"多少|几条|条数|总数|数量|有多少", {"metric": "count"}),
    (r"评分", {"op": "ratings"}),
    (r"低分率|差评率", {"stars": "low", "metric": "share"}),
    (r"高星|高分|四五星|4\s*[、和至]\s*5\s*星|好评", {"stars": "high"}),
    (r"一二星|1\s*[、和至]\s*2\s*星|低星|低分|差评", {"stars": "low"}),
    (r"五星|5\s*星|满分", {"stars": "five"}),
    (r"四星|4\s*星", {"stars": "four"}),
    (r"三星|3\s*星", {"stars": "three"}),
    (r"二星|两星|2\s*星", {"stars": "two"}),
    (r"一星|1\s*星", {"stars": "one"}),
    (r"无评分|没有评分|没打星|缺评|未评分", {"stars": "missing"}),
    (r"新版本|新版|更新后|目标版|刚发布的版本", {"version": "new"}),
    (r"旧版本|旧版|更新前|基准版", {"version": "old"}),
    (r"两版|两个版本", {"version": "pair"}),
    (r"安卓|Android", {"platform": "Android"}),
    (r"苹果|iOS", {"platform": "iOS"}),
    (r"全平台|全部平台", {"platform": "all"}),
    (r"(?:大家)?(?:夸|表扬|称赞)(?:了)?什么", {"opinion": "表扬", "op": "quotes"}),
    (r"哪些(?:真的|确实|实际)?(?:在|是)?", {"op": "quotes"}),
    (r"正文表扬|表扬|称赞|夸奖", {"opinion": "表扬"}),
    (r"实际投诉|正文投诉|投诉|吐槽|抱怨", {"opinion": "投诉"}),
    (r"播放卡顿|卡顿|播放", {"topic": "播放"}),
    (r"离线下载|下载", {"topic": "下载"}),
    (r"登录", {"topic": "登录"}),
    (r"课程退款|退款|付费", {"topic": "付费"}),
    (r"课程|教学", {"topic": "课程"}),
    (r"通知|推送", {"topic": "通知"}),
    (r"闪退|崩溃|稳定性", {"topic": "稳定性"}),
    (r"界面", {"topic": "界面"}),
    (
        r"暂排这些疑似评论|暂排所选疑似评论|暂排全部疑似评论|暂排疑似评论|异常对照|质量对照",
        {"op": "quality"},
    ),
    (r"(?:是不是|是否|是)?(?:版本)?更新(?:导致|造成|引起)|关联|因果", {"op": "cause"}),
    (
        (
            r"帮我|请问|麻烦|核对|核算|统计|汇总|看一下|查一下|我想知道|想知道|能不能|能否|请|只看|看看|看|查|列出|列|给出|给我|给|"
            r"一下|各自|分别|先|然后|再|并且|并|同时|还有|以及|跟|和|与|及|按|的|里|中|内|有没有|有|是|也|吗|呢|"
            r"后|了|还成立|情况|评论|反馈|评价|在|[，、,。？?！!；;：:\s]"
        ),
        {},
    ),
]
TOKENS = [(re.compile(pattern, re.IGNORECASE), conditions) for pattern, conditions in TOKENS]
REVISION_FILTER = {
    "high": [4, 5],
    "low": [1, 2],
    "five": [5],
    "four": [4],
    "three": [3],
    "two": [2],
    "one": [1],
    "missing": [0],
}
ORDER = ("ratings", "compare", "rank", "opinions", "quality", "quotes", "cause")


# Validators for proposed output types. Each consumes one whole construction,
# never an arbitrary gap. No candidate can bind a filter or a permission here.
OUTPUT_PROOFS = {
    "distribution": re.compile(
        r"(?:按|分|逐)(?:各个?)?(?:星级|星等|星档|档)(?:分别|逐一|各)?(?:列出|列|统计|看)(?:各档)?(?:有多少|条数|数量)"
    ),
    "mean": re.compile(r"(?:平均|平摊)(?:下来|起来)?(?:是|有|能得)?(?:几|多少)分"),
    "quotes": re.compile(
        r"(?:摘|挑|选)(?:出|取)?几条(?:有代表性的)?(?:评论|留言|原话)(?:看看|给我看)?"
    ),
}


def interpret(question, slots=(), *, unbound=None):
    """Parse all spans, keeping unknown residue to prevent partial execution."""
    fields, ops, bindings = {}, set(), []
    metrics = []
    pos = 0
    while pos < len(question):
        matches = [
            (hit.end(), payload, "rule")
            for pattern, payload in TOKENS
            if (hit := pattern.match(question, pos))
        ]
        if slots:
            for name in slots:
                proof = OUTPUT_PROOFS.get(name)
                if proof and (hit := proof.match(question, pos)):
                    matches.append(
                        (hit.end(), {"op" if name == "quotes" else "metric": name}, "candidate")
                    )
        if not matches:
            message = f"仍有未核实的条件「{question[pos : pos + 14]}」，请确认或改问已支持的指标。"
            if unbound is not None:
                unbound["message"] = message
            return None, bindings, message
        end, payload, source = max(matches, key=lambda match: match[0])
        for key, value in payload.items():
            bindings.append(
                {"field": key, "value": value, "start": pos, "end": end, "source": source}
            )
            if key == "metric":
                if value not in metrics:
                    metrics.append(value)
                ops.add("ratings")
            elif key == "op":
                ops.add(value)
            elif key in fields and fields[key] != value:
                message = "本轮只能共用一组版本、星级、平台及意图，请拆开查询。"
                if unbound is not None:
                    unbound["message"] = message
                return None, bindings, message
            else:
                fields[key] = value
        pos = end
    overview = fields.pop("overview", False)
    if "order" in fields:
        ops.add("rank")
    if fields.get("opinion"):
        ops.add("opinions")
    if ops & {"rank", "quality", "cause", "compare"}:
        if ops & {"quality", "cause", "compare"}:
            ops.add("compare")
        if fields.get("version") in {"new", "old"} and "compare" in ops:
            return None, bindings, "比较需要两个版本，请确认是否仍使用两版。"
    if overview:
        ops.update(("rank", "quotes"))
        fields.setdefault("order", "impact")
    if "rank" in ops:
        fields.setdefault("order", "count")
        if fields.get("stars") not in (None, "low") or "opinions" in ops:
            return None, bindings, "低分主问题排名和正文意见或其他评分档请分开查询。"
    if "cause" in ops:
        ops.add("quotes")
        if not fields.get("topic") and "rank" not in ops:
            return None, bindings, "请明确要核验的主题及两个版本。"
    if not ops and "stars" not in fields:
        return None, bindings, "请明确要查询的评分、主题排名或原文。"
    if not ops or ("stars" in fields and "opinions" not in ops):
        ops.add("ratings")
    if fields.get("topic") and not fields.get("opinion"):
        if fields["topic"] not in ISSUES:
            return (
                None,
                bindings,
                "该主题没有固定低分主问题映射，请选择已发布的正文意见或另选主问题。",
            )
        if "rank" in ops or "quality" in ops or set(metrics) - {"count", "share"}:
            return None, bindings, "指定主问题仅支持低分计数、占比与原文，请拆开查询。"
        if any(
            b["value"] == "quotes"
            and any(t["field"] == "stars" and t["start"] > b["end"] for t in bindings)
            for b in bindings
        ):
            return None, bindings, "原文和统计是否都限定同一主问题？"
        if "cause" not in ops:
            ops.add("ratings")
    if fields.get("opinion") and (set(metrics) - {"count", "share"} or "compare" in ops):
        return None, bindings, "正文意见仅支持当前交集的数量、比例与举例。"
    return (
        ToolProposal(metrics=metrics, operations=[op for op in ORDER if op in ops], **fields),
        bindings,
        "",
    )


class BoundPlan(ToolProposal):
    """Server-only selection. The model cannot submit per-metric filters."""

    metric_stars: dict[Metric, list[int]] = Field(default_factory=dict)


CLAUSE_BREAK = re.compile(r"[，、,。；;]|再|然后|并|和|与|及|同时")


def bind_scope(question, confirmed, proposal, bindings):
    # Validate every explicit constraint against the confirmed scope first.
    scope = resolve_scope(confirmed, proposal)
    plan = BoundPlan.model_validate(proposal.model_dump())
    first = {}
    outputs = []
    for b in bindings:
        field = b["field"]
        if field in {"stars", "platform", "version", "topic", "opinion"}:
            first.setdefault(field, b)
        if (
            field == "metric"
            or field == "overview"
            or field == "order"
            or (field == "op" and b["value"] in {"quotes", "rank", "ratings", "cause", "quality"})
        ):
            outputs.append(b)
    if not outputs:
        return scope, plan

    # A newly introduced filter may not reach back over a completed request.
    # Interrogatives such as “有哪些好评” and “有多少实际投诉” take a following object.
    late_star = False
    for field, b in first.items():
        earlier = [o for o in outputs if o["end"] <= b["start"]]
        if not earlier:
            continue
        prev = earlier[-1]
        gap = question[prev["end"] : b["start"]]
        if (
            len(earlier) == 1
            and not gap
            and question[prev["start"] : prev["end"]]
            in {"有哪些", "哪些", "有多少", "多少", "什么类型", "哪类", "哪种"}
        ):
            continue
        if field == "stars" and confirmed.stars == scope.stars:
            continue
        if field == "stars" and any(
            o["start"] >= b["start"] and o["field"] == "metric" for o in outputs
        ):
            late_star = True
            continue
        if any(o["field"] == "metric" for o in earlier) or CLAUSE_BREAK.search(gap):
            raise Clarify("后半句新增的筛选范围可能改变前一项，请拆开查询或把共同条件写在前面。")

    star = first.get("stars")
    if not star or confirmed.stars or len(outputs) < 2:
        return scope, plan
    # A rate token binds its own numerator (“低分率”), unlike a leading
    # independent qualifier (“低分平均分和占比”).
    inline = any(o["field"] == "metric" and o["start"] == star["start"] for o in outputs)
    if not late_star and (not inline or len(plan.metrics) < 2):
        return scope, plan
    if (
        set(plan.operations) != {"ratings"}
        or plan.topic
        or any(o["field"] != "metric" for o in outputs)
    ):
        raise Clarify("统计和其他操作的星级范围不明确，请拆开查询。")
    if (
        len(outputs) != len(plan.metrics)
        or len([b for b in bindings if b["field"] == "stars"]) != 1
    ):
        raise Clarify("存在重复指标或多组星级限定，请拆开查询。")
    if not inline:
        prior = [o for o in outputs if o["end"] <= star["start"]]
        later = [o for o in outputs if o["start"] > star["start"]]
        if len(later) != 1 or not CLAUSE_BREAK.search(question[prior[-1]["end"] : star["start"]]):
            raise Clarify("请明确星级限定对应哪个指标，或拆开查询。")
    for o in outputs:
        narrowed = o["start"] == star["start"] if inline else o["start"] > star["start"]
        plan.metric_stars[o["value"]] = scope.stars if narrowed else []
    if "share" in plan.metric_stars and not plan.metric_stars["share"]:
        raise Clarify("请明确前一项占比的星级范围。")
    # Only an originally unfiltered scope reaches this point. Keep the SQL
    # histogram complete and apply each selection to its own output.
    plan.stars = "same"
    return scope.model_copy(update={"stars": []}), plan


def resolve_scope(scope, proposal):
    if scope is None:
        raise Clarify("请先确认快照、时间窗口和版本范围。")
    update = {}
    if proposal.version in ("new", "old"):
        if scope.mode != "pair":
            raise Clarify("请先确认旧版和新版的顺序。")
        update.update(mode="single", versions=[scope.versions[int(proposal.version == "new")]])
    if proposal.platform != "same":
        update["platform"] = "" if proposal.platform == "all" else proposal.platform
    if proposal.stars != "same":
        stars = REVISION_FILTER[proposal.stars]
        if scope.stars and scope.stars != stars:
            raise Clarify("问题与已确认星级冲突，请调整筛选。")
        update["stars"] = stars
    if proposal.opinion:
        if not scope.release:
            raise Clarify("请先选择当前快照已发布的语义版本。")
        if (scope.intent and scope.intent != proposal.opinion) or (
            scope.topic and proposal.topic and scope.topic != proposal.topic
        ):
            raise Clarify("问题与已确认的意见条件冲突。")
        update.update(intent=proposal.opinion, topic=proposal.topic or scope.topic)
    elif scope.release or scope.topic or scope.intent or scope.flag or scope.view != "merged":
        raise Clarify("当前带有语义筛选，请明确要统计的意见。")
    s = type(scope).model_validate({**scope.model_dump(), **update})
    if (
        "compare" in proposal.operations
        or proposal.version == "pair"
        or proposal.order in {"increase", "rise", "fall", "impact"}
    ) and s.mode != "pair":
        raise Clarify("请先确认有序的两个版本。")
    if s.mode == "pair" and (not s.start or not s.end):
        raise Clarify("请为两版确认同一个起止日期。")
    if "rank" in proposal.operations and s.stars not in ([], [1, 2]):
        raise Clarify("主问题排名使用一至二星，请调整已确认范围。")
    if proposal.topic and not proposal.opinion and s.stars not in ([], [1, 2]):
        raise Clarify("当前主题原文为低分主问题口径，请明确低分或正文意见。")
    if proposal.topic and not proposal.opinion and "cause" not in proposal.operations:
        s = s.model_copy(update={"stars": [1, 2]})
    if "quality" in proposal.operations and (proposal.opinion or (s.stars and s.stars != [1, 2])):
        raise Clarify("当前质量对照只支持全评分或低分率。")
    return s
