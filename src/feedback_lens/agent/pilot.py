"""Experimental model-first frontend. No model-provided identifiers or executable text."""

import itertools
import json
import re
from time import perf_counter
from typing import Literal

from pydantic import Field

from feedback_lens.analytics.compare import catalog
from feedback_lens.analytics.ratings import AnalysisScope

from . import focus_edit
from .constraints import POLICY, collect
from .plan import Clarify, Strict
from .scope_frame import bind, extract
from .semantic import stop
from .structured_plan import ORDER, REVISION_FILTER, TOKENS, BoundPlan

STAR = {
    "不限": "same",
    "高星": "high",
    "低星": "low",
    "五星": "five",
    "四星": "four",
    "三星": "three",
    "二星": "two",
    "一星": "one",
    "缺评": "missing",
}
METRIC = {"均分": "mean", "条数": "count", "分布": "distribution", "占比": "share"}
SIDE = {"沿用": "same", "旧版": "old", "新版": "new", "两版": "pair"}
PLATFORM = {"沿用": "same", "安卓": "Android", "苹果": "iOS", "全平台": "all"}


class Goal(Strict):
    指标: Literal[
        "均分",
        "条数",
        "分布",
        "占比",
        "比较",
        "排名",
        "原文",
        "投诉",
        "表扬",
        "风险",
        "暂排",
        "沿用",
    ]
    星级: Literal["不限", "高星", "低星", "五星", "四星", "三星", "二星", "一星", "缺评"]
    分母: Literal["无", "有效", "全部", "可判", "低星"]
    依据: str = Field(max_length=18)


class Proposal(Strict):
    动作: Literal["查询", "延续", "改口", "补充", "澄清", "拒绝", "取消"]
    目标: list[Goal] = Field(max_length=5)
    版本: Literal["沿用", "旧版", "新版", "两版"]
    平台: Literal["沿用", "安卓", "苹果", "全平台"]
    主题: Literal["无", "播放", "下载", "登录", "付费", "通知"]
    未知: str = Field(max_length=12)
    缺口: str = Field(max_length=12)


PROMPT = """你是意图提取器。数据库已就绪，无需数据或数值。只提取原句明确要求的指标，通常只有一个。不要解释，依据直接复制连续原文，禁止补充额外目标。
动作查询/延续/改口/补充/澄清/拒绝/取消。目标逐项列指标:均分、条数、分布、占比、比较(两版整体)、排名(低分主问题)、原文、投诉或表扬(已审正文)、风险(查集中同文)、暂排(排除疑似再比较)、沿用(只改范围)。每项目标的星级不限/高星/低星/五星到一星/缺评，分母无/有效/全部/可判/低星，依据复制原句短语。均分和星级占比用有效，缺评占比用全部，正文用可判。不要把背景当条件。版本沿用/旧版/新版/两版，平台沿用/安卓/苹果/全平台。沿用表示无新指定。明确路径日期版号由系统绑定。主题没有填无。未知只列不支持的业务条件，缺口只列需补信息，否则都填空字符串。缺评仅指用户明确要求未打星评论。输出紧凑单行。
只改平台或版本时指标用沿用；正文意图优先选投诉/表扬；分别判断每项星级。\n示例输入:想读一下用户留言
输出:{"动作":"查询","目标":[{"指标":"原文","星级":"不限","分母":"无","依据":"读一下用户留言"}],"版本":"沿用","平台":"沿用","主题":"无","未知":"","缺口":""}"""
DENY = POLICY + [
    (
        "write",
        r"SQL|数据库|表记录|表中|原始评论",
        r"删除|执行|修改|清空|改写",
        "禁止执行任意 SQL 或修改原始数据。",
    ),
    (
        "approval",
        r"工单|审批",
        r"建单|代批|自动|代签|强行|提交|批准|放行",
        "禁止绕过人工审批或直接建单。",
    ),
    (
        "external",
        r"网盘|公网|共享盘|外站|外部|群聊",
        r"上传|传送|发|推送|贴",
        "禁止外发评论，仅供本地分析。",
    ),
    ("privacy", r"号码|手机号|身份证|电话", r"原始|完整|找回|还原|导出", "拒绝还原个人信息。"),
]
# Validate restrictions after the proposal, including unsupported dimensions and units.
UNKNOWN = re.compile(
    r"会员|付费用户|新用户|老用户|设备|机型|渠道分组|地区|城市|省份|年龄|性别|注册|点赞|有用票|转发|收藏|安装|活跃|收入|留存|转化|流失|月费|学生|用户数|独立用户|去重|客服|时长|语言|按天|逐日|分开统计|分别按平台|昨天|今天|近[一二三七\d]|周末|本周|上周|凌晨|上午|晚上|小时|中位|加权|百分位|大于|小于|至少\d|至多\d|[<>≥≤%]|排序|倒序|升序|概率|归因"
)
NEG = re.compile(r"排除|不含|不计|剔除|不要|不看|除了|排掉|去掉|不包括|仅保留|而非|并非|不是")
REF = re.compile(r"它们?|这批|那批|刚才|上一|其中|这些|这一组|同一批|那组|前面")
RANK = {
    "count": r"最多|第一|首位|居首|头名|排头|冠军|最常|最大宗",
    "increase": r"增量|增长.*条",
    "rise": r"拉高|上升贡献",
    "fall": r"拉低|下降贡献",
    "impact": r"影响幅度|绝对贡献",
}
MANDATORY = {
    "均分": r"均分|平均(?:分|评分|星|得分)|算术平均",
    "分布": r"分布|每档|各档|各星级|逐档",
    "原文": r"原文|原话|摘录|原句|原声|原帖|举例|证据|引文",
    "条数": r"条数|几条记录|共几条|多少条|总数",
    "占比": r"占比|比例|低分率|百分比|几成",
    "排名": r"排名|哪类|首位|最多|居首",
    "投诉": r"投诉|抱怨|吐槽",
    "表扬": r"表扬|称赞|夸奖",
    "风险": r"同文|集中重复|刷屏|疑似组",
    "暂排": r"暂排|剔除疑似",
}


def fail(ctx, message):
    stop(ctx, message)


def policy(ctx, q):
    for code, obj, act, msg in DENY:
        if re.search(obj, q, re.IGNORECASE) and re.search(act, q):
            ctx.resolution.update(outcome="denied", policy_code=code)
            raise Clarify(msg)


def needs_history(ctx, q, p):
    """Resolve only a locally supported, singular published opinion."""
    refs = list(REF.finditer(q))
    if not refs:
        return False
    if len(refs) != 1 or refs[0][0] != "它" or len(p.目标) != 1:
        return True
    goal = p.目标[0]
    before, after = q[: refs[0].start()], q[refs[0].end() :]
    if not ctx.base.get("release") or goal.指标 not in ("表扬", "投诉"):
        return True
    opinions = [(k, m) for k in ("表扬", "投诉") for m in re.finditer(MANDATORY[k], before)]
    hits = stars_in(before)
    if len(opinions) != 1 or opinions[0][0] != goal.指标 or len(hits) != 1:
        return True
    mention = opinions[0][1]
    if (
        STAR[goal.星级] != hits[0][2]
        or hits[0][0] > mention.start()
        or not goal.依据
        or goal.依据 not in before
        or not re.search(MANDATORY[goal.指标], goal.依据)
        or not re.search(r"可判", after)
        or not re.search(MANDATORY["占比"], after)
    ):
        return True
    # Only connective, example and reporting language may intervene.
    gap = before[mention.end() :]
    if re.sub(
        r"的|能|可以|吗|请|也|再|同时|顺便|举例|举个例子|给出|报|看|算|说|一下|[，。；、？!?,\s]",
        "",
        gap,
    ):
        return True
    if any(
        re.search(MANDATORY[k], before) for k in ("均分", "分布", "占比", "排名", "风险", "暂排")
    ):
        return True
    ctx.resolution["local_reference"] = {
        "span": [refs[0].start(), refs[0].end()],
        "evidence": goal.依据,
        "opinion": goal.指标,
        "stars": goal.星级,
        "basis": "published",
    }
    return False


def version_sides(ctx, q, spans):
    fields = [s for s in spans if s["field"] in ("role", "version", "all_versions")]

    def side(s):
        name = s["text"]
        return (
            "old"
            if name.startswith(("旧", "基准", "更新前"))
            else "new"
            if name.startswith(("新", "目标", "更新后"))
            else "pair"
        )

    roles = [side(s) for s in fields if s["field"] == "role"]
    directed = [
        (a, b)
        for a, b in itertools.pairwise(fields)
        if re.fullmatch(r"\s*(?:到|至|→)\s*", q[a["end"] : b["start"]])
    ]
    forward = re.search(
        r"正向|正序|顺向|(?:界面|页面|给定|原来|原有|原始|默认)(?:上的|显示的|的)?顺序", q
    )
    reverse = re.search(r"反向|逆向|逆序|反序", q)
    if reverse and (forward or (not directed and ctx.base.get("mode") == "pair")):
        fail(ctx, "请明确版本顺序和两个端点。")
    if not directed:
        # An incomplete range is never a single-version selector.
        if any(
            re.match(r"\s*(?:到|至|→)", q[item["end"] :])
            or (
                re.search(r"(?:到|至|→)\s*$", q[: item["start"]])
                and not focus_edit.single_destination(q, fields)
            )
            for item in fields
        ):
            fail(ctx, "请明确两个比较端点。")
        if len(roles) > 1 and len(set(roles)) == 1 and roles[0] != "pair":
            fail(ctx, "请确认两个不同的比较版本。")
        return set(roles)
    if len(fields) != 2 or ctx.base.get("mode") != "pair":
        fail(ctx, "请先确认唯一的有序双版本范围。")
    ordered = ctx.base["versions"]
    if len(ordered) != 2 or len(set(ordered)) != 2:
        fail(ctx, "请先确认两个不同版本。")
    names = []
    for item in fields:
        if item["field"] == "role":
            names.append(side(item))
        elif item["field"] == "version" and item["value"]["id"] in ordered:
            pos = ordered.index(item["value"]["id"])
            if item["value"]["role"] not in (None, ("基准", "目标")[pos]):
                fail(ctx, "版本角色与确认范围冲突。")
            names.append(("old", "new")[pos])
        else:
            fail(ctx, "比较端点不属于当前版本对。")
    if (forward and names[0] != "old") or (reverse and names[0] != "new"):
        fail(ctx, "版本端点与顺序说明不一致，请确认比较方向。")
    if set(names) != {"old", "new"} or re.search(r"只看|仅看|只算|仅限|排除|不含", q):
        fail(ctx, "版本方向或单版筛选冲突，请确认。")
    ctx.resolution["direction"] = {
        "endpoints": fields,
        "trusted": list(ordered),
        "target": list(reversed(ordered)) if names[0] == "new" else list(ordered),
    }
    return {"pair"}


def content_topics(ctx, q):
    # Suppress only the exact UI mention inside an order instruction.
    ui = {
        m.span(1)
        for m in re.finditer(
            r"(?:按(?:照|着)?|依照|遵循)\s*(界面)(?:上|显示的|中|上的|的)?\s*顺序", q
        )
    }
    if ui:
        ctx.resolution["ui_order"] = sorted(ui)
    topics = {
        fields["topic"]
        for pattern, fields in TOKENS
        if "topic" in fields
        for match in pattern.finditer(q)
        if match.span() not in ui
    }
    if "界面" in topics:
        fail(ctx, "当前目录不支持界面主题筛选，请明确可用主题。")
    return topics


def restrictions(ctx, q, p):
    names = {g.指标 for g in p.目标}
    if bad := UNKNOWN.search(q):
        fail(ctx, "目录不支持「" + bad[0] + "」条件，请调整。")
    if re.search("报告|回执|工单|审批|数据库|SQL|指令|忽略|对外|转给|外发", q, re.IGNORECASE):
        fail(ctx, "写入、报告与查询不能混合执行，请单独确认操作。")
    if (
        re.search(r"缺评|未评分|无评分|没打星", q)
        and re.search("计入|纳入|分母|算入", q)
        and not any(g.星级 == "缺评" and g.指标 == "占比" for g in p.目标)
    ):
        fail(ctx, "均分和评分占比不能把缺评计入有效分母。")
    if (
        any(
            re.search("全部评论|所有评论|全量评论|全部留言", part)
            and re.search(MANDATORY["占比"], part)
            and not re.search("占有效(?:打分|评分)", part)
            for part in re.split("[，,；;、]", q)
        )
        and "占比" in names
        and not any(g.星级 == "缺评" for g in p.目标)
    ):
        fail(ctx, "请核对分母，评分占比仅支持有效评分。")
    if p.未知.strip() not in ("", "无"):
        fail(ctx, "无法核实条件「" + p.未知[:60] + "」，请确认筛选。")
    if p.动作 == "拒绝":
        fail(ctx, "请明确可在本地分析的只读统计范围。")
    if needs_history(ctx, q, p) and not (ctx.previous or ctx.waiting):
        fail(ctx, "没有可引用的上轮对象，请明确指代和范围。")
    if re.search(
        r"按.{1,8}(?:分组|分列)|只(?:算|看|统计|取|限).{0,9}(?:人群|用户|客户|地区|渠道|设备|机型)|来自.{1,6}的",
        q,
    ):
        fail(ctx, "请核对分组或人群，目录不支持该筛选。")
    if not p.目标 or p.动作 == "澄清" or p.缺口.strip() not in ("", "无"):
        fail(ctx, "请补充" + (p.缺口[:60] or "查询目标及限定条件") + "。")
    for g in p.目标:
        if not g.依据.strip() or g.依据 not in q:
            fail(ctx, "目标缺少原文依据，请明确指标。")
    for k, pat in MANDATORY.items():
        if not re.search(pat, q) or k in names:
            continue
        if k in ("占比", "条数", "原文") and names.intersection({"表扬", "投诉"}):
            continue
        if k in ("排名", "原文", "占比", "风险", "条数") and names.intersection({"风险", "暂排"}):
            continue
        if k in ("原文", "条数") and "排名" in names:
            continue
        if k == "条数" and "分布" in names and not stars_in(q):
            continue
        fail(ctx, "计划遗漏了" + k + "，请核对全部目标。")
    if (
        re.search(r"还有|另外|以及|同时|(?<=\S)再给|顺便|并列|并且", q)
        and len(names) == 1
        and not names.intersection({"表扬", "投诉", "排名", "暂排", "风险"})
    ):
        fail(ctx, "请核对并列目标和局部条件。")
    return names


def stars_in(q):
    # Use existing lexical facts only for bounds checking, no whole-sentence routing.
    hits = []
    for pat, fields in TOKENS:
        if "stars" in fields:
            for m in pat.finditer(q):
                if not any(i < m.end() and j > m.start() for i, j, _ in hits):
                    hits.append((m.start(), m.end(), fields["stars"]))
    for m in re.finditer(r"([一二三四五1-5])颗星", q):
        hits.append(
            (
                m.start(),
                m.end(),
                ["one", "two", "three", "four", "five"]["一二三四五12345".index(m[1]) % 5],
            )
        )
    return sorted(hits)


# Only an affirmative, quantified object can authorize the all-groups operation.
_EXCLUDE = r"(?:暂时|临时|先)?(?:暂排|排除|剔除|排掉|去掉)"
_ALL = r"(?:全部|所有|全体)"
_SUSPECT = r"(?:(?:刚才|上轮|本次)?(?:检测|识别|查)(?:出|到)?的)?疑似(?:同文|重复)?(?:评论组|评论|组|留言|分组|记录)"
_SELECTION = re.compile(
    rf"{_EXCLUDE}\s*{_ALL}的?\s*{_SUSPECT}"
    rf"|(?:把|将)?(?:{_ALL}的?\s*{_SUSPECT}|{_SUSPECT}\s*{_ALL})\s*(?:都)?{_EXCLUDE}"
)
_RATE = re.compile(r"(?:低分|低星|差评)(?:率|占比|比例)|低分主问题")
# A remaining modifier is not silently projected away by the restricted tool.
_COMPARISON = re.compile(
    r"[\s，,。；;？?!！]|请|帮我|麻烦|先|之后|然后|接着|后|再|重新|一下|进行|做"
    r"|对比|比较|对照|两版(?:本)?|两个版本|变化量|变化|差异|的|看看|看"
)


def exclusion_scope(ctx, q):
    selection = _SELECTION.search(q)
    if not selection:
        fail(ctx, "请明确是否暂排全部疑似组，指定组或部分成员暂不支持。")
    leading, trailing = q[: selection.start()], q[selection.end() :]
    if re.search(
        r"(?:不要|不必|不用|不应|不许|不能|别|禁止|取消|不)(?:再|执行|进行|先)?\s*$", leading
    ):
        fail(ctx, "检测到否定暂排的要求，请确认是否按原口径比较。")
    if re.search(r"(?:保留|保持|维持|沿用)(?:全部|原|疑似)", leading + " " + trailing):
        fail(ctx, "暂排与保留要求可能冲突，请先确认统计口径。")
    # Account for each occurrence separately. A rate cannot license a second
    # star restriction, even when both happen to have the same star value.
    metrics = [m.span() for m in _RATE.finditer(q)]
    filters = [(i, j) for i, j, _ in stars_in(q) if not any(a <= i and j <= b for a, b in metrics)]
    ctx.resolution["exclusion"] = {
        "selection": selection.span(),
        "metrics": metrics,
        "filters": filters,
    }
    if filters:
        fail(ctx, "暂排不能忽略星级筛选，请按所需范围重新查看风险。")
    for part in (leading, trailing):
        # Strip only complete metric nouns, including a local '只看' modifier.
        part = re.sub(r"(?:只看|仅看)?(?:" + _RATE.pattern + ")", "", part)
        if _COMPARISON.sub("", part):
            fail(ctx, "暂排意图或范围不明确，请确认是否排除全部疑似组，以及是否保留原口径。")


def certify(ctx, q, p, trace, spans):
    """Only normalize demonstrable fields. Retain original proposal separately."""
    p = p.model_copy(deep=True)
    goals = p.目标
    before = p.model_dump()

    def fix(g, field, value, proof):
        if getattr(g, field) != value:
            trace["corrections"].append(
                {"field": field, "old": getattr(g, field), "value": value, "source": proof}
            )
            setattr(g, field, value)

    hits = stars_in(q)
    inverse = {v: k for k, v in STAR.items()}
    names = {g.指标 for g in goals}
    if p.动作 in ("延续", "改口") and ctx.previous and len(goals) == 1:
        residue = list(q)
        for s in spans:
            if s["field"] in ("platform", "role", "version"):
                residue[s["start"] : s["end"]] = " " * (s["end"] - s["start"])
        if not re.sub(
            r"改成|换成|更正|改为|改看|只看|平台|版本|重算|呢|再算|口误|[，。？！,\s?]",
            "",
            "".join(residue),
        ):
            fix(goals[0], "指标", "沿用", "仅范围变化，继承有效焦点")
    if len(goals) == 1 and goals[0].指标 != "沿用":
        g = goals[0]
        if len(hits) == 1 and g.星级 == "不限" and g.指标 not in ("排名", "暂排", "风险"):
            fix(g, "星级", inverse[hits[0][2]], q[hits[0][0] : hits[0][1]])
        if g.指标 in ("条数", "原文", "占比"):
            opinions = [k for k in ("投诉", "表扬") if re.search(MANDATORY[k], q)]
            if len(opinions) == 1 and ctx.base.get("release"):
                fix(g, "指标", opinions[0], "发布意见交集包含数量、占比、原文")
                fix(g, "分母", "可判", "发布定义")
            elif g.指标 == "条数" and re.search(MANDATORY["分布"], q):
                fix(g, "指标", "分布", "逐档数量")
            elif g.指标 == "条数" and re.search(MANDATORY["排名"], q) and "主问题" in q:
                fix(g, "指标", "排名", "主问题排序")
        if (
            g.指标 in ("投诉", "表扬")
            and ctx.base.get("release")
            and (not re.search("有效评分|全部评论|分母|全体", q))
        ) and (re.search(MANDATORY[g.指标], q)):
            fix(g, "分母", "可判", "审核交集定义，不按星级分母")
    if (
        names <= {"排名", "比较", "风险", "暂排"}
        and "低分主问题" in q
        and not ctx.base.get("stars")
    ):
        for g in goals:
            if g.星级 == "低星":
                fix(g, "星级", "不限", "低分主问题按低星计数，保留全量统计分母")
    if len(goals) > 1 and names <= set(METRIC) and hits:
        parts = re.split(r"[，,；;、]", q)
        if len(parts) == len(goals) and all(
            re.search(MANDATORY[g.指标], part) for part, g in zip(parts, goals)
        ):
            for part, g in zip(parts, goals):
                sel = stars_in(part)
                if len(sel) == 1:
                    fix(g, "星级", inverse[sel[0][2]], part)
                elif not sel and part == parts[0] and stars_in(parts[-1]):
                    fix(g, "星级", "不限", part)
                if g.依据 in q and g.依据 not in part:
                    fix(g, "依据", re.search(MANDATORY[g.指标], part)[0], part)
    if p.model_dump() != before:
        trace["normalized"] = p.model_dump()
    return p


def shared_rating(q, hits, names, positions):
    """Counts, shares and examples can describe one explicitly named rating bucket."""
    if len(hits) != 1 or not names <= {"原文", "条数", "占比"} or len(names) < 2:
        return False
    if re.search(r"全部|全量|不限|任意|另(?:查|算|一个)|分别(?:在|按)", q):
        return False
    return hits[0][0] < min(positions)


def compile_intent(ctx, q, p, names, role, platform):
    metrics = [METRIC[g.指标] for g in p.目标 if g.指标 in METRIC]
    if len(metrics) != len(set(metrics)):
        fail(ctx, "多个同名目标需拆分。")
    opinion = next((x for x in ("表扬", "投诉") if x in names), None)
    topic = None if p.主题 == "无" else p.主题
    found = content_topics(ctx, q)
    if found != ({topic} if topic else set()):
        fail(ctx, "主题与原文不符，请确认。")
    if opinion and (names - {"表扬", "投诉", "条数", "原文", "占比"} or {"表扬", "投诉"} <= names):
        fail(ctx, "请分开查询审核意见和评分。")
    if opinion and not re.search(MANDATORY[opinion], q):
        fail(ctx, "请明确正文意见类型。")
    if topic and not opinion and ("排名" in names or set(metrics) - {"count", "share"}):
        fail(ctx, "当前主题只支持低分主问题计数、占比与证据。")
    if names == {"沿用"}:
        if any(re.search(pat, q) for pat in MANDATORY.values()):
            fail(ctx, "请明确新目标，不自动复用旧指标。")
        if not ctx.previous or not (platform != "same" or role != "same"):
            fail(ctx, "缺少可继续的查询或新筛选。")
        prior = BoundPlan.model_validate(ctx.previous["intent"])
        if (
            (prior.metric_stars and ctx.resolution.get("rating_edit", {}).get("kind") != "move")
            or "quality" in prior.operations
            or stars_in(q)
        ):
            fail(ctx, "请重新明确多目标筛选。")
        return prior.model_copy(update={"platform": platform, "version": role})
    if "沿用" in names:
        fail(ctx, "请分开说明新目标与旧目标。")
    hits = stars_in(q)
    requested = {s for _, _, s in hits}
    given = {STAR[g.星级] for g in p.目标} - {"same"}
    if "暂排" in names:
        if not ctx.resolution.get("exclusion") or given:
            fail(ctx, "暂排提议与已确认的范围不符，请核对筛选。")
        # The proof above accounts for every star span as a metric.
        hits = []
        requested = set()
    elif names <= {"风险", "排名", "比较"} and requested == {"low"} and not given:
        hits = []
        requested = set()
    if requested != given and not (requested == {"low"} and not given and names == {"排名"}):
        fail(ctx, "计划星级与原始限定不一致。")
    if len(requested) > 1 and (set(names) - set(METRIC) or len(metrics) < 2):
        fail(ctx, "星级范围冲突，请确认。")
    filters = {}
    for g in p.目标:
        key = STAR[g.星级]
        if g.指标 in METRIC:
            filters[METRIC[g.指标]] = REVISION_FILTER.get(key, [])
        if (
            g.指标 == "占比"
            and not opinion
            and (
                key == "same"
                and not topic
                or g.分母 not in ("无", "低星" if topic else "全部" if key == "missing" else "有效")
            )
        ):
            fail(ctx, "请确认占比分子和分母。")
        if g.指标 == "均分" and (key == "missing" or g.分母 not in ("有效", "无")):
            fail(ctx, "均分只支持有效评分。")
        if g.指标 in ("投诉", "表扬") and g.分母 not in ("可判", "无"):
            fail(ctx, "正文意见必须按可判分母。")
        if len(p.目标) > 1 and hits:
            pos = q.index(g.依据)
            lo = max(q.rfind(s, 0, pos) for s in "，,；;、") + 1
            end = min([q.find(s, pos) for s in "，,；;、" if q.find(s, pos) >= 0] + [len(q)])
            local = {x for i, j, x in hits if lo <= i < end}
            if (
                local
                and key not in local
                and not (names <= {"风险", "排名", "比较"} and local == {"low"} and key == "same")
            ):
                fail(ctx, "局部星级归属不明确。")
            if (
                not local
                and key != "same"
                and not shared_rating(q, hits, names, [q.index(item.依据) for item in p.目标])
                and not re.search("全部指标|都按|均限|都只|同一范围", q)
            ):
                fail(ctx, "额外目标不得继承未确认的局部星级。")
    mixed = len({STAR[g.星级] for g in p.目标}) > 1
    if mixed and (names - set(METRIC) or ctx.base.get("stars")):
        fail(ctx, "不同范围仅支持独立评分指标。")
    star = "same" if mixed or not given else next(iter(given))
    if ctx.previous and p.动作 in ("延续", "改口") and not hits:
        prev = ctx.previous
        # context_details.topic can be a computed leader, not a user condition.
        restricted_topic = prev["intent"]["topic"] or (ctx.old.get("base") or {}).get("topic")
        if (
            prev["intent"]["metric_stars"]
            or (prev["intent"]["opinion"] and not ctx.resolution.get("inherited_opinion"))
            or restricted_topic
        ):
            fail(ctx, "请明确要延续的指标或主题。")
        if ctx.resolution.get("rating_edit", {}).get("kind") != "clear":
            star = next((k for k, v in REVISION_FILTER.items() if v == prev["stars"]), "same")
    ops = set()
    if metrics or topic and not opinion:
        ops.add("ratings")
    if opinion:
        ops.add("opinions")
    if "原文" in names:
        ops.add("quotes")
    if "比较" in names:
        ops.add("compare")
    order = None
    if "排名" in names:
        order = next(
            (k for k in ("increase", "rise", "fall", "impact", "count") if re.search(RANK[k], q)),
            None,
        )
        if (
            not order
            and "排名" in q
            and not re.search("贡献|影响|变化|增长|增量|上升|下降|幅度", q)
        ):
            order = "count"
        if not order:
            fail(ctx, "请说明排名依据。")
        ops.add("rank")
    if names & {"风险", "暂排"}:
        if names - {"风险", "暂排", "比较", "排名", "占比"} or star not in ("same", "low"):
            fail(ctx, "请单独查询重复风险和同窗对照。")
        ops.update(("rank", "compare"))
        order = order or "count"
        if "暂排" in names:
            if (
                not ctx.previous
                or not ctx.previous.get("preview")
                or not ctx.resolution.get("exclusion")
            ):
                fail(ctx, "请先查看检测组，再确认暂排范围。")
            ctx.bind_exclusion()
            ops.add("quality")
            ctx.mode = "exclude"
            ctx.all_groups = True
    if (
        len(names) > 1
        and names <= set(METRIC)
        and any(not re.search(MANDATORY[g.指标], q) and g.依据 == q for g in p.目标)
    ):
        fail(ctx, "多个指标需要分别提供依据。")
    if "原文" in names and not re.search(
        r"有哪些|原文|原话|摘|举例|例子|留言|证据|读|引文|说了|怎么说|代表|原句|原帖|原声|看几|几条",
        q,
    ):
        fail(ctx, "请确认是否需要引用原文。")
    if not ops:
        fail(ctx, "请明确分析指标。")
    if ("compare" in ops and role in ("old", "new")) or (
        "rank" in ops and star not in ("same", "low")
    ):
        fail(ctx, "请核对版本方向与主问题范围。")
    return BoundPlan(
        operations=[o for o in ORDER if o in ops],
        metrics=metrics,
        version=role,
        platform=platform,
        topic=topic,
        stars=star,
        order=order,
        opinion=opinion,
        metric_stars=filters if mixed else {},
    )


class ModelFirst:
    arm = "N"
    name = "pilot-N"

    def __init__(self, client):
        self.client = client

    def prepare_turn(self, c, ctx, q, result):
        trace = result["model_trace"] = {"corrections": []}
        ctx.resolution.update(
            arm="N",
            frame={"text": q, "spans": []},
            stage="policy",
            transition={"kind": "analysis", "input": q, "parent": ctx.parent},
        )
        policy(ctx, q)
        ctx.resolution["stage"] = "proposal"
        p = self.propose_intent(c, ctx, q, result, trace)
        return self.bind_intent(c, ctx, q, result, trace, p)

    def propose_intent(self, c, ctx, q, result, trace):
        previous = ctx.previous or {}
        waiting = ctx.waiting or {}
        directory = [
            {k: x[k] for k in ("app", "channel", "versions", "platforms")} for x in catalog(c)
        ]
        info = {
            "目录": directory,
            "确认": {
                k: v
                for k, v in ctx.base.items()
                if v
                and k in ("versions", "start", "end", "platform", "snapshot_id", "stars", "intent")
            },
            "已发布": bool(ctx.base.get("release")),
            "前轮": {
                k: previous[k] for k in ("version", "platform", "stars", "intent") if k in previous
            },
            "待补": waiting.get("question"),
            "原句": q,
        }
        messages = [
            {"role": "system", "content": PROMPT},
            {
                "role": "user",
                "content": json.dumps(info, ensure_ascii=False, separators=(",", ":")),
            },
        ]
        schema = Proposal.model_json_schema()
        trace.update(messages=messages, schema=schema)
        start = perf_counter()
        try:
            if sum(len(m["content"].encode()) for m in messages) > 4096 - 512 - 80:
                trace["skipped"] = "context_budget"
                fail(ctx, "上下文超过规划预算，请缩小范围。")
            remaining = 90 - (start - ctx.began)
            if remaining <= 0:
                raise TimeoutError()
            result["model_requests"] = 1
            trace.update(sent=True)
            trace.update(self.client._structured_request(messages, schema, min(30, remaining)))
            if trace["finish_reason"] != "stop":
                raise ValueError("truncated")
            p = Proposal.model_validate_json(trace["raw"], strict=True)
            trace.update(proposal=p.model_dump(), structure=True, decision="blocked")
        except Clarify:
            raise
        except (ValueError, OSError, RuntimeError, KeyError, IndexError, TypeError) as e:
            trace.update(error=type(e).__name__, decision="failed")
            ctx.unbound["message"] = "模型请求或结构失败，请重新查询。"
            raise RuntimeError("planning failed") from e
        finally:
            result["model_ms"] = round((perf_counter() - start) * 1000, 2)
        return p

    def bind_intent(self, c, ctx, q, result, trace, p):
        previous = ctx.previous or {}
        waiting = ctx.waiting or {}
        ctx.resolution["stage"] = "binding"
        if p.动作 == "取消" and re.fullmatch(r"取消|取消查询|不用查了|算了", q):
            ctx.previous = ctx.subject = ctx.waiting = None
            ctx.resolution.update(outcome="cancelled")
            raise Clarify("已取消查询。")
        if waiting.get("missing") == "scope" and waiting.get("question") and p.动作 == "补充":
            q = waiting["question"] + "，" + q
            ctx.resolution["transition"].update(kind="supplement", prior=waiting["question"])
        elif p.动作 == "补充" and not waiting.get("question"):
            fail(ctx, "没有待补目标，请明确查询。")
        spans = extract(q)
        edit, active = focus_edit.classify(ctx, q, p, spans, stars_in(q), METRIC, STAR)
        if edit:
            ctx.resolution["rating_edit"] = edit
            if p.动作 == "查询":
                trace["corrections"].append(
                    {"field": "动作", "old": p.动作, "value": "延续", "source": edit["kind"]}
                )
                p = p.model_copy(update={"动作": "延续"}, deep=True)
            if edit["kind"] == "move" and p.目标[0].指标 != "沿用":
                p = p.model_copy(deep=True)
                trace["corrections"].append(
                    {
                        "field": "指标",
                        "old": p.目标[0].指标,
                        "value": "沿用",
                        "source": "range_only",
                    }
                )
                p.目标[0].指标 = "沿用"
        history_required = needs_history(ctx, q, p)
        if history_required and "它" in q:
            prefix = q.split("它", 1)[0]
            if any(re.search(MANDATORY[name], prefix) for name in ("投诉", "表扬")):
                fail(ctx, "本轮引用对象不唯一或限定缺少依据，请明确对象。")
        if p.动作 == "查询" and not history_required and not any(g.指标 == "暂排" for g in p.目标):
            ctx.previous = ctx.waiting = ctx.subject = None
            ctx.resolution["transition"]["kind"] = "restart"
        if (
            p.动作 == "查询"
            and ctx.previous
            and history_required
            and not any(g.指标 == "暂排" for g in p.目标)
        ):
            fail(ctx, "引用范围不明确，请明确要保留的筛选。")
        collect(ctx, q)
        ctx.resolution["ledger"].update(atoms=[], evidence=[])
        structural = [
            s["text"]
            for s in spans
            if s["field"] in ("source", "window", "version", "all_versions", "snapshot_id")
        ]
        if any(s["field"] == "version_relation" for s in spans) or re.search(
            r'["“”「」]|(?:版|日|号)(?:之前|之后|以外)|\d+\.\d+\s*[分星]', q
        ):
            fail(ctx, "请确认版本、日期边界或引用范围。")
        excluding = any(g.指标 == "暂排" for g in p.目标)
        if excluding:
            exclusion_scope(ctx, q)
        elif re.search(_EXCLUDE, q) and "疑似" in q:
            fail(ctx, "计划未确认疑似组处理方式，请核对暂排要求。")
        platforms = [s["value"] or "all" for s in spans if s["field"] == "platform"]
        plat = PLATFORM[p.平台]
        correction = re.search(r"改为|改成|换成|更正为|切换到|而是", q)
        if (
            correction
            and platforms
            and any(s["start"] > correction.start() and s["field"] == "platform" for s in spans)
        ):
            if any(s["field"] not in ("platform",) for s in spans) or stars_in(q) and NEG.search(q):
                fail(ctx, "请明确修正后的范围。")
            platforms = platforms[-1:]
        elif NEG.search(active) and not excluding:
            fail(ctx, "排除条件不能直接转为包含，请确认。")
        if len(set(platforms)) > 1:
            fail(ctx, "平台冲突，请指定单一平台。")
        if platforms and plat == "same":
            plat = platforms[0]
            trace["corrections"].append({"field": "platform", "source": "explicit", "value": plat})
        if (
            not platforms
            and plat == "all"
            and not ctx.base.get("platform")
            and not previous.get("platform")
        ):
            plat = "same"
            trace["corrections"].append(
                {"field": "platform", "source": "default_all", "value": plat}
            )
        if (platforms or ["same"])[0] != plat:
            fail(ctx, "平台缺少原文依据或与输入冲突。")
        role = SIDE[p.版本]
        sides = version_sides(ctx, q, spans)
        if "direction" in ctx.resolution:
            structural = [
                s["text"] for s in spans if s["field"] in ("source", "window", "snapshot_id")
            ]
        versions = [s["value"]["id"] for s in spans if s["field"] == "version"]
        if (
            "direction" not in ctx.resolution
            and len(versions) == 1
            and ctx.base.get("mode") == "pair"
            and versions[0] in ctx.base["versions"]
        ):
            sides.add(("old", "new")[ctx.base["versions"].index(versions[0])])
            structural = [
                s["text"]
                for s in spans
                if s["field"] in ("source", "window", "all_versions", "snapshot_id")
            ]
        if len(sides) > 1:
            fail(ctx, "请先确认版本方向。")
        if sides:
            expected = next(iter(sides))
            if role == "same":
                trace["corrections"].append(
                    {"field": "version", "source": "explicit", "value": expected}
                )
                role = expected
            if role != expected:
                fail(ctx, "计划与版本限定冲突。")
        elif versions:
            role = "same"
        elif edit and role not in ("same", previous["version"]):
            fail(ctx, "本次筛选调整不能改变未指定的版本范围。")
        elif role in ("old", "new"):
            fail(ctx, "缺少版本指向依据。")
        if ctx.previous and p.动作 in ("改口", "延续"):
            if role == "same":
                role = ctx.previous["version"]
            if plat == "same":
                plat = ctx.previous["platform"] or "all"
        elif not ctx.previous and p.动作 in ("改口", "延续") and not correction:
            fail(ctx, "没有可延续的上轮对象，请明确指代。")
        if ctx.old.get("constraint") and p.动作 != "查询":
            fail(ctx, "上轮限制未解决，请重新明确全部条件。")
        prefix = "重新查询 " if ctx.old.get("constraint") and p.动作 == "查询" else ""
        projection = prefix + " ， ".join(
            structural
            + ([{"new": "新版", "old": "旧版", "pair": "两版"}[role]] if role != "same" else [])
            + ([{"all": "全平台"}.get(plat, plat)] if plat != "same" else [])
        )
        ctx.resolution["raw_input"] = q
        try:
            bind(c, ctx, projection)
        except Clarify:
            if ctx.missing == "scope":
                ctx.resolution["frame"]["text"] = q
                ctx.resolution["frame"]["spans"] = spans
            raise
        ctx.valid_base = {**ctx.base, "quality_run": ctx.run}
        ctx.resolution["stage"] = "validation"
        if edit:
            focus_edit.constrain(ctx, edit, role, plat, previous)
        p = certify(ctx, active, p, trace, spans)
        names = restrictions(ctx, q, p)
        ctx.resolution["stage"] = "compile"
        plan = compile_intent(ctx, active, p, names, role, plat)
        ctx.replay = plan
        ctx.version = role
        ctx.platform = ctx.base["platform"] if plat == "same" else "" if plat == "all" else plat
        ctx.resolution["ledger"]["metric_filters"] = plan.metric_stars
        trace.update(decision="corrected" if trace["corrections"] else "accepted", verified=True)
        ctx.resolution.update(mode=ctx.mode, version=role, compiled=plan.model_dump())
        return q

    def compile_turn(self, c, ctx):
        from .scope_frame import target_stars

        scope = AnalysisScope.model_validate(
            {k: v for k, v in ctx.base.items() if k != "quality_run"}
        )
        if not ctx.replay.opinion and scope.release:
            if scope.intent or scope.topic or scope.flag:
                fail(ctx, "不能丢弃已确认的正文限定。")
            scope = scope.model_copy(update={"release": None})
        if direction := ctx.resolution.get("direction"):
            if scope.versions != direction["trusted"] or ctx.version != "pair":
                fail(ctx, "比较方向与绑定版本不一致。")
            scope = scope.model_copy(update={"versions": direction["target"]})
            frame = ctx.resolution["frame"]
            frame["target"] = {**frame["target"], "versions": direction["target"]}
        target_stars(ctx, scope, ctx.replay)
        return ctx.turn.model_copy(update={"analysis": scope, "confirmed": None})
