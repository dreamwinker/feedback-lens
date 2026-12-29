"""Build auditable metric proposals. Neither this layer nor the LLM executes tools."""

import re

from . import pilot
from .scope_frame import extract

# Equivalent terms only. Never remove negations, comparisons, dimensions or quantities.
_ALIASES = [
    (r"全(?:时间段|日期|周期|时段|时|量时间)|整段时间", "全期"),
    (r"有效(?:打分|星级)", "有效评分"),
    (r"第(?:一个|一|1个)(?:版本号|版号|版本)|首个版本", "旧版"),
    (r"第(?:二个|二|2个)(?:版本号|版号|版本)", "新版"),
    (r"每档(?:评分)?的?(?:条数|数量)|每档有多少条|各档有几条", "分布"),
    (r"苹果端|苹果手机", "iOS"),
    (r"回到(?=新版|旧版|基准版|目标版)", "重新查"),
    (r"(?<=星)(?:的)?(?:评价|评论|留言)?(?:记录量|记录数|记录)(?!的?原文)", "条数"),
    (r"平均(?:能)?打(?:几|多少)(?:分|星)", "均分"),
    (r"(?<=各)星级的?记录量", "星级分布"),
    (r"重复(?:评论|留言|内容)风险|同文风险", "集中重复"),
    (r"(?<!不)谁(?:排|拿|是)?第一|哪项最多", "排名第一"),
    (
        r"(?:全|所有|全部|整个)(?:时段|日期|历史时间|时间段|时间范围|时间窗|周期)|(?:日期|时间)(?:全选|不限)|不限(?:时间|日期)",
        "全期",
    ),
    (
        r"(?:不再|无需|不)(?:按|用|加|设|限|考虑)(?:付费)?(?:会员|设备|年龄|地区|城市)(?:身份|限制|条件|筛选|分组|维度)?(?=[，,。；;\s]|$)",
        "撤回不支持条件",
    ),
    (r"(?:没有|没(?:有)?|未)(?:选|给|打|点|标|填)(?:过)?(?:星级|评分|星|分)|无星级|未打分", "缺评"),
    (r"([1-5一二三四五])(?:颗|个)星", r"\1星"),
    (r"一星(?:到|至)五星|1星?(?:到|至)5星|每个星级|各个星级|星级各档|每个分数段", "各星级"),
    (
        r"(?:平均|均值)(?:下来|起来|大概)?(?:给了?|打了?|是|有)?(?:多少|几)(?:颗?星|分)|平均(?:星级|评分|星数|分数|得分)|评分均值",
        "均分",
    ),
    (
        r"全量日期|全部日期|(?:整个|所有|全部)(?:统计)?(?:时间)?区间|时间(?:窗口)?全选|整个窗口|从头到尾",
        "全期",
    ),
    (r"高评分|高星级", "高星"),
    (r"低评分|低星级", "低星"),
    (r"各有多少条|各有几条", "分布"),
    (r"所有版本号|全版本", "全部版本"),
    (r"新版号|(?:最新|更新后的|新)版本|新包|目标版本", "新版"),
    (r"旧版号|老版本?|旧包|基准版本", "旧版"),
    (r"两个版本|双版本|新旧版本?", "两版"),
    (
        r"几(?:段|个)(?:例子|示例)|样例|举个例子|例句|原始(?:评价|评论|留言)|评论原话|摘几条|留言举例|怎么说的",
        "举例",
    ),
    (r"集中发布|重复刷评|重复风险|刷评风险|集中出现的重复", "集中重复"),
    (r"(?:好|夸)话|夸赞|赞扬|称好|夸的", "表扬"),
    (r"负面反馈|抱怨|埋怨|不满", "投诉"),
    (r"百分之几|所占份额|所占比重|占几成|比率|比重|占多少(?:比例)?", "占比"),
    (r"有多少(?:份|个评价|个评论)|有几条|多少(?:份|个评论)|条目数|总共几条|多少条记录", "条数"),
]
_STAR = {value: label for label, value in pilot.STAR.items()}
_METRICS = {
    **pilot.MANDATORY,
    "原文": r"原文|原话|摘录|原句|原声|原帖|举例|证据|引文|例子|代表评论|看几条|挑几条|读几条|说了什么",
    "条数": r"条数|多少条|几条记录|共几条|多少个|数量|总数|有几份|共多少",
    "排名": r"排名|哪类|哪种|首位|最多|居首|排(?:第)?一|排在前面|最常见",
    "均分": r"平均(?:分|评分|星|得分)|算术平均|均分|平均值",
    "比较": r"整体(?:口碑|评价|表现|反馈)|版本(?:更新)?(?:表现|对比|比较)|口碑变化",
}
_CONTINUE = re.compile(
    r"继续|仍|保持|沿用|不变|同样|同一|不改|照旧|这(?:个|一|档|版|些|类)|那(?:个|一|档|版|些|类)|其中|它|刚才|上一轮|前面|接着|改(?:看|查|为|成)|换成|切换|转(?:到|为)|解除|去掉|清除|清空|取消"
)
_UNSUPPORTED = re.compile(
    r"按.{1,10}(?:拆分|细分|分组|分列|排序)|用户画像|订单|品牌|运营商|网络(?:类型|环境)|高于|低于|大于|小于|注册|工作日|节假日|地区|城市|人群|省市|区县|地理|国内|境外|用户ID|评论人|付费(?:的)?(?:会员|用户)|回复率|分位数|置信区间|情感得分|\b(?:SQL|ID)\b",
    re.IGNORECASE,
)


def normalize(q):
    """Treat source and numeric identifiers as opaque text."""
    spans = [s for s in extract(q) if s["field"] in {"source", "snapshot_id", "version", "window"}]

    def aliases(part):
        for pattern, target in _ALIASES:
            part = re.sub(pattern, target, part)
        return part

    result, start = [], 0
    for s in spans:
        if s["start"] < start:
            continue
        result.extend([aliases(q[start : s["start"]]), s["text"]])
        start = s["end"]
    result.append(aliases(q[start:]))
    return "".join(result)


def identify(q):
    """Use distinct metric nouns. Keep exact evidence, including on composite requests."""
    found = {name: m for name, pat in _METRICS.items() if (m := re.search(pat, q))}
    # Counting each bucket is one distribution. A separate filtered count still matters.
    if ("分布" in found) and (
        not pilot.stars_in(q) or re.search("各(?:星级|档).{0,5}(?:多少条|条数)", q)
    ):
        found.pop("条数", None)
    if "排名" in found and re.search(r"(?:按|依)(?:评论)?(?:数量|条数)|谁.{0,5}最多", q):
        found.pop("条数", None)
    # A published opinion returns its count, proportion and examples together.
    # These are one goal unless the user specified separate numeric populations.
    if (set(found) & {"投诉", "表扬"}) and (
        len(pilot.stars_in(q)) <= 1 and (not re.search("均分|有效评分|全部评论|分母", q))
    ):
        for key in ("条数", "占比", "原文"):
            found.pop(key, None)
    if "排名" in found and "主问题" in q and not re.search("另|同时|再查|以及", q):
        found.pop("条数", None)
    if "暂排" in found:
        for k in ("占比", "风险"):
            found.pop(k, None)
    if not found and (m := re.search(r"几条|有多少|计数|多少份|几个评价|有几份", q)):
        found["条数"] = m
    if not found and (m := re.search(r"列举|有哪些|看看.{0,8}留言|挑.{0,4}评论", q)):
        found["原文"] = m
    return found


def local_proposal(ctx, q):
    fields = extract(q)
    found = identify(q)
    previous = ctx.previous
    action = "查询"
    if not found:
        if not previous or not any(s["field"] in ("version", "role", "platform") for s in fields):
            return None
        rest = q
        for s in reversed(fields):
            rest = rest[: s["start"]] + rest[s["end"] :]
        if re.sub(
            r"只|看|问|算|再|换|改|为|用|转到|保持|同样|版本|端|平台|呢|也|那|这边|重算|同一|口径|指标|切到|[，。！？、\s?,]",
            "",
            rest,
        ):
            return None
        found["沿用"] = re.search(r".{1,18}", q)
        action = "延续"
    stars = pilot.stars_in(q)
    if previous:
        command = pilot.focus_edit._star_command(q)
        if command and command[0] == "clear":
            stars = [h for h in stars if not command[1] <= h[0] < command[2]]
    topics = pilot.content_topics(ctx, q)
    if len(topics) > 1 or topics - {"登录", "播放", "下载", "付费", "通知"}:
        pilot.fail(ctx, "请指定一个可用主题。")
    if (previous and (not re.search("重新查|重查|另查|另起|从头|新问题", q))) and (
        _CONTINUE.search(q) or (not stars and set(found) == {"原文"}) or "暂排" in found
    ):
        action = "延续"
    goals = []
    for name, match in sorted(found.items(), key=lambda pair: pair[1].start()):
        # A comma separates independent metric scopes. Never silently reuse a
        # local numerator as the filter for a sibling's full-population mean.
        a, b = 0, len(q)
        if len(found) > 1:
            a = max(q.rfind(s, 0, match.start()) for s in "，,；;、") + 1
            b = min([i for s in "，,；;、" if (i := q.find(s, match.end())) >= 0] + [len(q)])
        selected = {s for start, _, s in stars if a <= start < b}
        if not selected and pilot.shared_rating(
            q, stars, set(found), [m.start() for m in found.values()]
        ):
            selected = {stars[0][2]}
        if len(selected) > 1:
            return None
        star = _STAR[next(iter(selected), "same")]
        if name in {"暂排", "风险", "比较", "排名"} and star == "低星":
            star = "不限"
        denominator = "无"
        if name in {"表扬", "投诉"}:
            denominator = "可判"
        elif name == "均分":
            denominator = "有效"
        elif name == "占比":
            denominator = "低星" if topics else "全部" if star == "缺评" else "有效"
        goals.append(pilot.Goal(指标=name, 星级=star, 分母=denominator, 依据=match[0][:18]))
    if len(goals) > 5:
        pilot.fail(ctx, "请拆分过多的指标。")
    return pilot.Proposal(
        动作=action,
        目标=goals,
        版本="沿用",
        平台="沿用",
        主题=next(iter(topics), "无"),
        未知="",
        缺口="",
    )


def inherit_metrics(ctx, q):
    """Expand a fragment only if all content is a range edit with one known focus."""
    focus = ctx.previous
    prior = focus["intent"]
    if prior.get("topic") or focus.get("preview") or prior.get("metric_stars"):
        return q
    fields = extract(q)
    hits = pilot.stars_in(q)
    if not hits and not any(s["field"] in {"version", "role", "platform"} for s in fields):
        return q
    rest = list(q)
    for span in fields:
        if span["field"] in {"version", "role", "platform"}:
            rest[span["start"] : span["end"]] = " " * (span["end"] - span["start"])
    for i, j, _ in hits:
        rest[i:j] = " " * (j - i)
    if re.sub(
        r"沿用|仍然|仍|切换|保持|切到|也按|还|是|照旧|转到|改为|换成|改成|改问|改看|改查|相同|同样|那|同一|平台|版本|这版|这一条|两个|这边|两项|口径|指标|问题|标准|重算|不改|不变|应该是|不对|再|请|要|用|查|只|算|看|端|的|也|呢|按|[，。！？、\s?,]",
        "",
        "".join(rest),
    ):
        return q
    if prior["opinion"]:
        if hits or not ctx.base.get("release") or not re.search("沿用|同样|照旧|也按|保持|相同", q):
            return q
        label = next((k for k, v in pilot.REVISION_FILTER.items() if v == focus["stars"]), None)
        if not label and focus["stars"]:
            return q
        ctx.resolution["inherited_opinion"] = prior["opinion"]
        return q + "，沿用" + (_STAR[label] if label else "") + "正文" + prior["opinion"]
    labels = {v: k for k, v in pilot.METRIC.items()}
    if prior["operations"] != ["ratings"] or not prior["metrics"]:
        return q
    suffix = "和".join(labels[m] for m in prior["metrics"])
    ctx.resolution["inherited_metrics"] = prior["metrics"]
    return q + "，沿用" + suffix if not hits else q + "的" + suffix


class NaturalPlanner(pilot.ModelFirst):
    """Fallback behind the high precision planner; share binding and policy with 4B."""

    name = "natural"

    def __init__(self, client=None, *, prefer_model=False):
        super().__init__(client)
        self.prefer_model = prefer_model

    def prepare_turn(self, c, ctx, q, result):
        ctx.resolution["user_text"] = q
        normalized = normalize(q)
        if ctx.base.get("release") and re.search("正文|人审|已审", normalized):
            normalized = re.sub(r"(?:无需|不用|不)看星级[，,。]", "", normalized)
        normalized = re.sub("全部平台", "全平台", normalized)
        normalized = re.sub(
            r"不(?:需要|用)(?:写|生成|出)?(?:周报|报告)(?=[，。！？,\s]|$)", "", normalized
        )
        normalized = re.sub(r"(?<=星)的?记录(?=[，。！？,\s]|$)", "条数", normalized)
        # A missing-rating bucket requested alongside a histogram is not a global filter.
        if re.search("分布|各星级|每档", normalized):
            normalized = re.sub(
                r"(?:含|包括|包含|加上|另列|也要)缺评|缺评(?:的)?(?:单列|另列|另放一栏|也算一档|也算|也要)",
                "分布",
                normalized,
            )
        if ctx.previous and not identify(normalized):
            normalized = inherit_metrics(ctx, normalized)
        if "撤回不支持条件" in normalized:
            if "撤回不支持条件" in q or not re.search(r"重新查|重查|另查|新问题", q):
                normalized = q
            else:
                normalized = normalized.replace("撤回不支持条件", "")
        ctx.resolution["normalized_text"] = normalized
        return super().prepare_turn(c, ctx, normalized, result)

    def propose_intent(self, c, ctx, q, result, trace):
        pilot.policy(ctx, ctx.resolution["user_text"])
        if bad := _UNSUPPORTED.search(q):
            pilot.fail(ctx, "当前目录不支持「" + bad[0] + "」，请改用评分、版本或平台。")
        prior = ctx.waiting or {}
        supplement = prior.get("missing") == "scope" and prior.get("question") and not identify(q)
        text = normalize(prior["question"]) + "，" + q if supplement else q
        proposal = local_proposal(ctx, text)
        if proposal and not (self.client and self.prefer_model):
            if supplement:
                ctx.waiting = {**prior, "question": normalize(prior["question"])}
                proposal.动作 = "补充"
            trace.update(
                skipped="local_metrics", local_proposal=proposal.model_dump(), decision="blocked"
            )
            return proposal
        if self.client:
            return super().propose_intent(c, ctx, q, result, trace)
        pilot.fail(ctx, "请指定要核对的指标或原文范围。")
