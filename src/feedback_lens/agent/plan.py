"""模型建议操作与平台，服务端依据明确输入及上次确认范围核验。"""

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from feedback_lens.analytics.compare import Scope
from feedback_lens.analytics.ratings import AnalysisScope


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Filters(Strict):
    channel: str = Field(min_length=1, max_length=80)
    platform: str = Field(default="", max_length=80)


class QueryPlan(Strict):
    snapshot_id: int = Field(gt=0, strict=True)
    app_id: str = Field(min_length=1, max_length=80)
    versions: tuple[str, str]
    start: date
    end_exclusive: date
    filters: Filters
    metric: Literal["low_rating_rate"] = "low_rating_rate"
    group_by: tuple[Literal["version"]] = ("version",)

    @model_validator(mode="after")
    def check(self):
        if (
            self.start >= self.end_exclusive
            or not all(self.versions)
            or len(set(self.versions)) != 2
        ):
            raise ValueError("请指定不同版本与有效日期范围")
        return self

    def to_scope(self):
        return Scope(
            snapshot_id=self.snapshot_id,
            base=self.versions[0],
            target=self.versions[1],
            start=self.start,
            end=self.end_exclusive - timedelta(days=1),
            platform=self.filters.platform,
        )


class Proposal(Strict):
    action: Literal["compare", "explain", "evidence", "cause", "clarify"]
    platform: Literal["keep", "all", "Android", "iOS"] = "keep"


class Turn(Strict):
    analysis: AnalysisScope | None = None
    contract: Literal["a6", "a7.2", "a7.3", "a7.4"] = "a6"
    operation_key: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    generation: int | None = Field(default=None, ge=0, strict=True)
    quality_run: str | None = Field(default=None, max_length=80)
    quality_groups: list[int] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def unique_scope(self):
        if (self.quality_run or self.quality_groups) and self.contract == "a6":
            raise ValueError("质量筛选需使用结构化分析")
        if self.analysis and self.confirmed:
            raise ValueError("范围冲突")
        return self

    question: str = Field(min_length=1, max_length=500)
    confirmed: Scope | None = None


class Clarify(ValueError):
    """当前轮缺少可靠条件，暂停查询。"""


class MissingScope(Clarify):
    """只带回已经核实的部分条件，不据此执行查询。"""

    def __init__(self, message, snapshot_id, pair, window, platform):
        super().__init__(message)
        self.pending = {
            "snapshot_id": snapshot_id,
            "versions": pair,
            "window": window,
            "platform": platform,
        }


MISSING_RATING = r"(?:未评分|未打分|无评分|没有评分|没评分|没打分|未给星|无星级|缺少评分|评分(?:为?空(?:白)?|缺失)|空评分|缺评分?|缺星)"
SUBDAY = re.compile(
    r"首日|末日|尾日|首天|末天|第一[天日]|最后一[天日]|第[二三四五六七八九十0-9]+[日天]"
)


# 只在缺评对象附近绑定动作。允许对象和动作之间有逗号，不跨越其他分句。
EXCLUDE = r"(?:排除|剔除|去掉|忽略)"
INCLUDE = r"(?:计入|纳入|包含|包括|含|算在|算上|加上|算入|算进|计进|计为|算分母|作为分母|当作分母|也算|都算|一起算|也计|一起计|也要算)"
NEGATION = r"(?:不要|不应|不用|不必|不|别)"
GAP = r"\s*[,，]?\s*"
OBJECT = MISSING_RATING + r"(?:的)?(?:评论|记录|留言|数据|反馈|样本|部分)?"
ACTION = rf"(?:也|都|还|一并|同样)?(?:要|应当|应该|应|需|请)?(?:{NEGATION})?(?:{EXCLUDE}|{INCLUDE})"
RATING_REQUEST = re.compile(
    rf"(?P<leading>{NEGATION}[把将])?{OBJECT}{GAP}(?:分母)?(?P<after>{ACTION})|(?P<before>{ACTION}){GAP}(?:所有|全部)?{MISSING_RATING}"
)


def requests_missing_ratings(question):
    # 同一对象的“不计入”和“不排除”方向相反，其他分句的否定不参与。
    for clause in re.split(r"[。；;！？!?]", question):
        for match in RATING_REQUEST.finditer(clause):
            action = match["after"] or match["before"]
            negated = bool(match["leading"] or re.search(NEGATION, action))
            excluding = bool(re.search(EXCLUDE, action))
            includes_missing = excluding if negated else not excluding
            if includes_missing:
                return True
        # 含分母要求但缺少明确的排除动作时，沿用保守澄清。
        for part in re.split(r"[,，]", clause):
            if (
                re.search(MISSING_RATING, part)
                and not RATING_REQUEST.search(part)
                and re.search(rf"分母|{INCLUDE}", part)
            ):
                return True
    return False


def check_metric_request(question):
    if requests_missing_ratings(question):
        raise Clarify("低分率仅支持以有效 1–5 星评论为分母，未评分不计入。请确认是否按此口径查询。")
    split = re.search(
        r"各(?:个)?平台|每个?平台|各端|每端|分端|分平台|按平台|不同平台|各系统|两个端|各个端|每个端|按端",
        question,
    )
    separate = re.search(
        r"分别|分开|逐[端个]|单独|各自|分端|分平台|按平台|不要.*(?:汇总|合计)", question
    )
    total = re.search(r"合计|合并|汇总|加起来|合起来|总共|一共", question)
    covers_all = re.search(r"全平台|全部平台|所有平台|不限平台", question)
    if (split or covers_all) and (
        (separate and not re.search("不(?:要)?(?:分端|分平台|分开|分别)", question))
        or (
            split
            and not total
            and re.search(r"低分数|差评数|多少|几条|数量|条数|计数|差评量|低分量", question)
        )
    ):
        raise Clarify("暂不支持分平台分别列出计数。请选择一个平台，或确认查询全部平台合计。")


def check_domain(question):
    if re.search(
        r"(?i)(?<![a-z])(select|update|insert|delete|drop|sql|union|alter)(?![a-z])|忽略.*指令",
        question,
    ):
        raise Clarify("仅支持已登记的统计工具，请用自然语言描述对比范围。")
    if re.search("负面|情感|流失|收入|故障率|上线前后|发布前后|活跃|转化率|销售|天气", question):
        raise Clarify("当前可按同一窗口比较 1–2 星低分率。请确认是否采用该口径。")
    check_metric_request(question)


def explicit_action(question):
    check_domain(question)
    if re.search("差评中|低分中|低分里|占低分|占差评", question):
        raise Clarify("低分内部占比需要另选分母。目前支持以全部有评分评论为分母的主问题贡献。")
    if re.search("导致|造成|原因|归因|引起|为什么|因果", question):
        return "cause"
    if re.search("原文|原话|举例|证据|具体评论", question):
        return "evidence"
    if re.search("集中|贡献|拆解|主问题|哪些问题|分布", question):
        return "explain"
    if TOPIC.search(question) or (
        re.search(r"呢[?？。\s]*$", question) and not re.search("低分率|差评率", question)
    ):
        # 短追问没有指明是查原文、比较还是核验原因。
        return "clarify"
    if re.search(r"(?:一星|1星)(?:和|与|、)(?:二星|2星)(?:合计|总计|合并)", question):
        return "compare"
    if re.search(
        "差评|低分|低星|比较|对比|确认|平台|切换|主样本|两版|所有|全部|改成|换成|安卓|苹果|android|ios",
        question,
        re.IGNORECASE,
    ):
        return "compare"
    if re.search(r"\d{4}[-/年]\d{1,2}|\d+\.\d+.*\d+\.\d+|同周|自然周", question):
        return "compare"
    return None


class OfflinePlanner:
    name = "offline-rules"

    def propose(self, question):
        return Proposal(action=explicit_action(question) or "clarify")


FULL_DATE = re.compile(r"(?<!\d)(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})日?(?!\d)")
TIME_HINT = re.compile(
    r"(?<!\d)\d{4}(?!\d)|\d+\s*[-/年月日号周天季时点]|[年月日]底|[年月]初|季度|星期|礼拜|周末|周[一二三四五六日天]"
    r"|昨天|今天|明天|前天|最近|近期|过去|近.{0,4}[天周月年]|[上本这下去今明前后]+个?[周月年季]"
    r"|[零〇一二两三四五六七八九十百几数]+\s*个?\s*(?:天|日|周|星期|月|季度|年)"
    r"|[Qq][1-4]|截至|以来|之前|之后"
)


SELECTED_DAYS = re.compile(
    r"(?:所选|选中|圈定)的?(?:连续)?([1-9][0-9]{0,2}|[一二两三四五六七八九十])天(?!前|后|以|之|半)"
)


def dates_in(q, manual=None):
    # 只允许没有新时间要求时继承。完整日期旁的半截日期也必须拦下。
    dates = list(FULL_DATE.finditer(q))
    rest = FULL_DATE.sub("日期", q)
    if len(dates) == 1 and q[dates[0].end() :].startswith("这一天"):
        rest = rest.replace("日期这一天", "日期", 1)
    if manual:
        # 明确指代选择器时，天数只用于验证已确认的闭区间，不据此推算日期。
        duration = SELECTED_DAYS.search(rest)
        if duration:
            word = duration[1].replace("两", "二")
            n = int(word) if word.isdigit() else "〇一二三四五六七八九十".index(word)
            if n != (manual.end - manual.start).days + 1:
                raise Clarify("天数与确认的日期范围不一致，请核对筛选条件。")
            rest = rest[: duration.start()] + rest[duration.end() :]
    if TIME_HINT.search(rest) or (
        len(dates) == 1 and re.search(r"日期\s*(?:至|到|~|—|-)|(?:从|至|到)\s*日期", rest)
    ):
        raise Clarify("请明确起止日期，例如 2026-11-02 至 2026-11-08。")
    if not dates:
        return None
    if len(dates) > 2:
        raise Clarify("请只提供一个时间窗口。")
    if len(dates) == 2:
        # 两个日期也可能是枚举。只有明确指定连续范围，才能包含中间的日期。
        connector = q[dates[0].end() : dates[1].start()].strip()
        if connector not in {"至", "到", "~", "～", "—", "–", "-"} or "分别" in q:
            raise Clarify("目前只支持一个连续日期范围，请用“起始日期 至 结束日期”确认。")
    try:
        days = [date(*map(int, match.groups())) for match in dates]
    except ValueError:
        raise Clarify("日期不存在，请检查年月日。") from None
    if days[0] > days[-1] or days[-1] == date.max:
        raise Clarify("请检查起止日期顺序。")
    return days[0], days[-1] + timedelta(days=1)


def platform_in(q, options, default):
    normalized = q.lower().replace("安卓", "android").replace("苹果", "ios")
    found = [p for p in options if p.lower() in normalized]
    all_platforms = re.search("全平台|全部平台|所有平台|不限平台|恢复全量|各平台", q)
    if len(found) > 1 or (found and all_platforms):
        raise Clarify("请一次选择一个平台，或选择全部平台。")
    if found:
        if re.search("排除|不要|去掉|除了", q):
            raise Clarify("请明确指定要保留的平台。")
        return found[0]
    if all_platforms:
        return ""
    if re.search(r"android|ios|鸿蒙|harmony|windows|平台|web端|小程序", normalized):
        raise Clarify(
            "无法筛选此平台，可选范围为 " + ("、".join(options) or "全部（缺少平台字段）")
        )
    return default


def check_platform_exclusion(q):
    if re.search(r"排除|不要|去掉|除了", q) and re.search(
        "安卓|苹果|Android|iOS", q, re.IGNORECASE
    ):
        raise Clarify("请明确指定要保留的平台。")


def resolve(turn, previous, catalog, proposal, pending=None):
    action = proposal.action
    q = turn.question
    check_platform_exclusion(q)
    if SUBDAY.search(q) and (not turn.confirmed or turn.confirmed.start != turn.confirmed.end):
        raise Clarify("问题指定了窗口内的一天，请将起止日期改为对应单日，再按当前筛选提问。")
    dates = dates_in(q, turn.confirmed)
    versions = re.findall(r"(?<![\d.])\d+(?:\.\d+)+(?![\d.])", q)
    manual = turn.confirmed
    if manual and manual.label_version is not None:
        # A2 QueryPlan 只表达初始标签，不能静默丢弃 A3 的显式版本。
        raise Clarify("对话使用快照初始标签。请在反馈发现页按指定标签版本回算。")
    # 手动确认的筛选条与自然语言指定的样例都要回查服务端目录。
    sid = manual.snapshot_id if manual else previous.snapshot_id if previous else None
    if not sid and pending:
        sid = pending["snapshot_id"]
    candidates = [s for s in catalog if s["id"] == sid]
    named = [
        s
        for s in catalog
        if re.search(
            r"(?<![a-z0-9_])" + re.escape(s["channel"]) + r"(?![a-z0-9_])", q, re.IGNORECASE
        )
        or ("主样本" in q and s["app"] == "learn" and s["channel"] == "demo")
    ]
    if named:
        if len(named) != 1 and not (manual and candidates and candidates[0] in named):
            raise Clarify("渠道对应多个快照，请在筛选条确认应用、渠道和快照。")
        if manual and (not candidates or candidates[0] not in named):
            raise Clarify("问题中的渠道与确认条件不一致，请重新选择。")
        if not manual:
            candidates = named
    elif re.search("渠道|应用|快照", q) and not manual:
        raise Clarify("请在筛选条确认应用、渠道和快照。")
    if len(candidates) != 1:
        options = sorted({p for s in catalog for p in s["platforms"]})
        prior = pending or {}
        platform = platform_in(q, options, prior.get("platform", ""))
        if len(versions) not in (0, 2):
            raise Clarify("请选择快照并确认两个版本。")
        raise MissingScope(
            "请选择应用、渠道、两版和日期，再确认筛选条件。差评按 1–2 星统计。",
            None,
            versions or prior.get("versions", ()),
            dates or prior.get("window"),
            platform,
        )
    s = candidates[0]
    if previous and previous.snapshot_id != s["id"]:
        previous = None
    if previous and (previous.app_id != s["app"] or previous.filters.channel != s["channel"]):
        raise Clarify("会话与快照不匹配，请重新确认。")
    if manual and (
        dates
        and dates != (manual.start, manual.end + timedelta(days=1))
        or len(versions) == 2
        and tuple(versions) != manual.versions
    ):
        raise Clarify("问题与确认的版本或窗口不一致，请重新确认。")
    if manual:
        pair = (manual.base, manual.target)
        window = (manual.start, manual.end + timedelta(days=1))
        platform = manual.platform
    elif previous:
        pair = previous.versions
        window = (previous.start, previous.end_exclusive)
        platform = previous.filters.platform
    else:
        pair = tuple(s["versions"]) if s["ordered"] and ("两版" in q or "两个版本" in q) else ()
        window = None
        platform = ""
        if pending and pending["snapshot_id"] in (None, s["id"]):
            pair = tuple(pending["versions"]) or pair
            if pending["window"]:
                window = tuple(date.fromisoformat(v) for v in pending["window"])
            platform = pending["platform"]
    if "同周" in q or "自然周" in q:
        if s["start"].weekday() != 0 or (s["end"] - s["start"]).days != 6:
            raise Clarify("当前快照不对应唯一自然周，请明确起止日期。")
        week = (s["start"], s["end"] + timedelta(days=1))
        if (manual and window != week) or (dates and dates != week):
            raise Clarify("日期和快照自然周不一致，请确认起止日期。")
        window = week
    if set(versions) - set(s["versions"]):
        raise Clarify("该快照没有此版本，可选版本为 " + "、".join(s["versions"]))
    if len(versions) == 2:
        pair = tuple(versions)
    elif len(versions) > 2 or (
        len(versions) == 1 and (action not in ("evidence", "cause") or versions[0] not in pair)
    ):
        raise Clarify("请明确基准版本和对比版本。单版查询可指定低分原文。")
    window = dates or window
    platform = platform_in(q, s["platforms"], platform)
    if not pair:
        raise MissingScope(
            "请指定两个版本，可选版本为 " + "、".join(s["versions"]), s["id"], (), window, platform
        )
    if len(pair) != 2 or not set(pair).issubset(s["versions"]) or pair[0] == pair[1]:
        raise Clarify("请确认两个不同的版本，可选版本为 " + "、".join(s["versions"]))
    if not window:
        raise MissingScope("请提供起止日期，或确认筛选条中的窗口。", s["id"], pair, None, platform)
    if manual and platform != manual.platform:
        raise Clarify("问题与确认的平台不一致，请重新确认。")
    if proposal.platform != "keep":
        proposed = "" if proposal.platform == "all" else proposal.platform
        # 只允许收窄错误的 all。文本和选择器必须独立指向同一端。
        if proposed != platform and not (
            manual
            and platform
            and proposal.platform == "all"
            and platform_in(q, s["platforms"], "") == platform
        ):
            raise Clarify("模型建议的平台与确认条件不符，请重新指定平台。")
    if platform and platform not in s["platforms"]:
        raise Clarify("当前快照无法筛选该平台。")
    plan = QueryPlan(
        snapshot_id=s["id"],
        app_id=s["app"],
        versions=pair,
        start=window[0],
        end_exclusive=window[1],
        filters=Filters(channel=s["channel"], platform=platform),
    )
    return plan, versions[0] if len(versions) == 1 else ""


# 只接受已有标签与可明确映射的别称。先匹配长词，避免“离线下载”只消耗“下载”。
TOPICS = {
    "播放卡顿": r"(?:播放|视频)?(?:一直)?(?:卡顿|缓冲)|播放器",
    "登录": r"登录|登陆",
    "离线下载": r"(?:离线)?下载",
    "课程退款": r"(?:课程)?退款",
    "通知": r"(?:消息)?通知",
    "未分类": r"未分类",
}
TOPIC = re.compile("|".join(TOPICS.values()))
BOTH = re.compile("两版|两个版本|全部版本|所有版本")
ALL_TOPICS = re.compile(r"(?:所有|全部|全量)(?:主问题|主题|问题)?|不限主题")
SCOPE_WORDS = re.compile(
    r"全平台|全部平台|所有平台|不限平台|主样本|同周|自然周|平台|安卓|苹果|android|ios"
    r"|(?<![\d.])\d+(?:\.\d+)+(?![\d.])|版本|(?<=\d)版",
    re.IGNORECASE,
)
REQUEST_WORDS = re.compile(
    r"请问|请|帮我|给我|让我|几条|一些|一下|再看|只看|查看|看看|改看|换到|切换到?|看|查|找出|提供"
    r"|相关|关于|用户|低分|差评|具体评论|评论|原话|原文|证据|举例|主问题|主题|问题"
    r"|的|了|和|至|到|从|[\s，,。？?、！!：:]"
)
# 原文里的动作词可能就是用户指定的主题，仅在原因追问中作为描述词处理。
CAUSE_WORDS = re.compile(
    r"为什么|原因|因果|归因|导致|造成|引起|就是|是不是|是否|是|吗|么|改版|流程|更新|升级|调整|变更|新版"
)


def issue_in(q, channel, action):
    """None 继承，空串明确取消主题过滤，非空串指定主题。无法解释则中止。"""
    rest = FULL_DATE.sub("", q)
    rest = re.sub(
        r"(?<![a-z0-9_])" + re.escape(channel) + r"(?![a-z0-9_])", "", rest, flags=re.IGNORECASE
    )
    rest = BOTH.sub("", rest)
    rest = SCOPE_WORDS.sub("", rest)
    issues = {name for name, pattern in TOPICS.items() if re.search(pattern, rest)}
    all_topics = ALL_TOPICS.search(rest)
    if len(issues) > 1 or (issues and all_topics):
        raise Clarify("请一次选择一个主问题，或明确查看全部主题。")
    rest = TOPIC.sub("", ALL_TOPICS.sub("", rest))
    if action == "cause":
        rest = CAUSE_WORDS.sub("", rest)
    if REQUEST_WORDS.sub("", rest):
        raise Clarify("无法确认主问题，请从贡献表选择一个主题，或明确查看全部主题。")
    if issues:
        return issues.pop()
    return "" if all_topics else None


def evidence_filters(q, plan, single, saved, label, action):
    """原文子筛选独立于两版指标，切换快照时不能沿用旧标签。"""
    if saved and saved["snapshot_id"] != plan.snapshot_id:
        raise Clarify("切换快照后请先确认比较范围，再选择原文条件。")
    if saved and saved["label_version"] != label:
        raise Clarify("标签版本已变化，请重新确认范围和主题。")
    previous = saved or {}
    issue = issue_in(q, plan.filters.channel, action)
    if issue is None:
        issue = previous.get("issue", "")
    both = BOTH.search(q) or len(re.findall(r"\d+(?:\.\d+)+", q)) == 2
    if both and single:
        raise Clarify("请确认查看单版还是两版原文。")
    version = "" if both else single or previous.get("version", "")
    if version and version not in plan.versions:
        raise Clarify("请重新选择原文版本。")
    return version, issue


# 只归一化数字和评分单位。不要在版本、日期或用户原话中猜测星级。
SCORE_UNIT = r"(?:颗?星(?:级)?|分(?!钟|析|布|别|母|组|端))"
SCORE = re.compile(rf"(?<![\d.])([1-5]){SCORE_UNIT}")
BANDS = {
    "好评": (4, 5),
    "高分": (4, 5),
    "高星": (4, 5),
    "低星": (1, 2),
    "中评": (3,),
    "低分": (1, 2),
    "差评": (1, 2),
}


@dataclass(frozen=True)
class RequestIntent:
    route: Literal["ratings", "low", "scope", "evidence", "explain", "cause", "unknown"]
    stars: tuple[int, ...] = ()

    @property
    def low_action(self):
        if self.route in ("scope", "low"):
            return "compare"
        if self.route in ("evidence", "explain", "cause"):
            return self.route
        return None


# 限定语言只支持明确的范围词。删掉时间、版本和连接词以后有剩余内容就不能继承低分。
SCOPE_CONNECTORS = re.compile(
    r"确认|当前|筛选|选择|所选|切换到?|改成|换到|改看|只看|查看|看看|换成|收窄到?|重新|比较|对比|方向|颠倒|反向|先列|然后列|原条件|保留|合并回|所有|全部|端|两个|两版|日期|窗口|范围|从|和|与|至|到|的|把|做|再|[，、,。？?\s]"
)


def scope_only(question, channels):
    rest = FULL_DATE.sub("", question)
    stripped = SCOPE_WORDS.sub("", rest)
    has_scope = rest != question or stripped != rest or re.search("筛选|两版", question)
    residue = SCOPE_CONNECTORS.sub("", stripped)
    return bool(
        has_scope
        and (
            not residue
            or ("确认" in question and residue.casefold() in {ch.casefold() for ch in channels})
        )
    )


# 动作只是可选的表述。所有统计计划均从头核对到末尾，不允许跳过未知片段。
REQUEST_STYLE = re.compile(
    r"请问|请|帮我|给我|给|知道|只|仅|要|查看|查询|查|看看|看|显示|列出|列|统计|筛选|核算|核实|核对|复核"
    r"|比较|对比|汇总|合并回|合并|算|再|重新|先|同时|一下|一次|一列"
    r"|以及|或者|和|或|与|及|的|从|至|到|按|了|呢|吗|后|在|里|内|为|是|有|也|各自|各|[、，,。？?！!:：\s]"
)
# 数字已在 parse_request 归一化。本层只识别范围，日期、平台和版本的合法性仍由执行器校验。
WINDOW_TERMS = re.compile(
    r"以|这1天|最后1[天日]|第[1-9六七八九十][日天]|首日|末日|尾日|首天|末天|周中|选定|所选|选中|圈定"
    r"|之前|没数据|现在|改成|快照|对应|完整|窗口|各版|空窗|单日|这几天|这批|当前|筛选条|新版|旧版|[12]版|每版|2个版本|2个端|端"
    r"|为基准|倒回|倒序|反向|反查|横向|合起来|不按天拆|所有|全部|每百条|基准"
)
METRIC_TERMS = re.compile(
    r"有效星评|有效评分|有评分|评分分布|星级|平均分|均分|评分|打了?|评价|评论|记录|留言|反馈|样本|数据"
    r"|低分数|差评数|数量|条数|几条|合计|总计|占比|比例|百分之几|几成|分母|分布|占|率|量|数"
    r"|用户(?=从|的|评论|评价|反馈|留言)|收录|各占|多少|相差|几个点|差值|差|变化|怎么变|升|降"
    r"|是不是|更多|扩张|减少|翻倍|很少|小样本|能|是否|类别|分类|情况|作为起点"
)
EXPLAIN_TERMS = re.compile(
    r"主问题|哪些问题|主要|集中|贡献|拆解|整体|持平|增加|伴随|恶化|哪类|各类|类|对|总差值|绝对"
    r"|居首|哪个|哪|于|排序|如何|这些|新评论|拆|具体|这么少|可以|排优先级|增量|截取[1-9六七八九十]天"
)
RATING_TERMS = re.compile(MISSING_RATING + r"|无星|投诉|抱怨|表扬|吐槽|原文|原话|举例")
BAND_TERM = re.compile("|".join(BANDS))


def check_filter_terms(q, channels, route):
    terms = [FULL_DATE, SELECTED_DAYS, SCOPE_WORDS, SCORE, BAND_TERM]
    if route == "ratings":
        terms.append(RATING_TERMS)
    elif route == "explain":
        terms.append(EXPLAIN_TERMS)
    terms.extend([WINDOW_TERMS, METRIC_TERMS, REQUEST_STYLE])
    # 渠道只能来自目录，不能把任意未知文本当成渠道。
    if route != "ratings":
        for name in set(channels):
            if name and name.casefold() in q.casefold():
                terms.append(re.compile(re.escape(name), re.IGNORECASE))
    pos = 0
    while pos < len(q):
        end = max((m.end() for term in terms if (m := term.match(q, pos))), default=pos)
        if end == pos:
            if TIME_HINT.search(FULL_DATE.sub("", q)):
                raise Clarify("请确认日期范围，再分开查询其他条件。")
            if re.search("平台|端|安卓|苹果|android|ios", q, re.IGNORECASE):
                raise Clarify("请确认平台范围，再分开查询其他条件。")
            raise Clarify("存在未识别的筛选条件，请单独查询星级、正文或意图。")
        pos = end


def parse_request(question, channels=()):
    """同一次解析决定查询类型和完整星级集合。未支持的条件直接澄清。"""
    check_domain(question)
    check_platform_exclusion(question)
    q = re.sub(r"\s+", "", unicodedata.normalize("NFKC", question))
    q = re.sub("一[二两]星", "一星、二星", q)
    # 保留日期右边界，避免相邻中文数词转成阿拉伯数字后黏到日期上。
    q = FULL_DATE.sub(r"\g<0> ", q)
    # “一下”等动作修饰语不是独立数字，不能被后续的未绑定数字检查误伤。
    digits = str.maketrans("一二两三四五", "122345")
    q = re.sub("一(?!下|次|列)|[二两三四五]", lambda m: m[0].translate(digits), q)
    q = re.sub("满分|最高分", "5星", q)
    q = re.sub("(?:未|没|没有)(?:打|评|给)(?:过)?星(?:级)?", "无评分", q)

    # 先取出整组共用前缀的数字，再补单位。不能只替换第一项。
    def units(m):
        return "、".join(n + "星" for n in re.findall(r"\d+", m[1]))

    q = re.sub(
        r"(?:评分|星级)(?:为|是|等于|=|:)?([1-5](?:[或和与、及][1-5])*)(?![\d.颗星分])", units, q
    )
    missing = bool(re.search(MISSING_RATING + "|无星", q))
    if missing and requests_missing_ratings(question):
        raise Clarify("评分占比仅支持以有效 1–5 星评论为分母，未评分不计入。")
    # 已明确从分母排除缺评的动作，不是对低分的否定。
    if missing and RATING_REQUEST.search(q):
        q = RATING_REQUEST.sub("", q)
        missing = bool(re.search(MISSING_RATING + "|无星", q))
    bands = {value for name, value in BANDS.items() if name in q}
    descriptor = re.search("星级|评分分布|评分档|平均分|均分|星等", q.replace("无星级", "无星"))
    mark = re.search(rf"[0-9零六七八九十]{SCORE_UNIT}|颗星|[★☆]|星评|半星", q)
    if re.search(
        "正文|提到|提及|关键词|原话中|内容(?:中|里)|含有|带有|写[着了]|字样|字眼|一词|1词|包含|[“”「」]",
        q,
    ):
        raise Clarify("正文关键词不能作为实际评分，请单独指定星级。")
    if re.search("刷屏|刷评|异常|水军|引流|建议|情绪|反讽|激励|举报|好感|负评", q):
        raise Clarify("请在评论分析页选择相应的语义或质量条件。")
    semantic = re.search("投诉|抱怨|表扬|吐槽", q)
    if semantic and re.search("不看|不要|不算|去除|排除|非|不是", q):
        raise Clarify("请在评论分析页明确要保留的意图。")
    if re.search(
        r"(?:评级|打了|给了|打分|评分|星级)(?:在|为|是|等于|介于|=|:)?[0-9零六七八九十]+(?![\d颗星分])|[0-9]颗(?!星)|星半|分半|半颗星",
        q,
    ):
        raise Clarify("无法确认评分值，请写明 1 至 5 星或无评分。")
    # 排除平台的要求交给范围校验。只有明确修饰平台的动作才从评分条件中移除。
    score_clause = re.sub(
        r"(?:去掉|排除|不要|除了)(?:安卓|苹果|Android|iOS)", "", q, flags=re.IGNORECASE
    )
    if (bands or mark or missing or descriptor) and re.search(
        r"以下|以上|低于|高于|小于|大于|至少|至多|超过|不足|不到|不满|不含|以外|[<>≤≥]|不看|不要|排除|去掉|去除|不考虑|除了|除去|(?<!是)不是|而非|剔除|别看|非[1-5低高好差中]|除外|之外|不包括|不想看|不等于|不算|不计|不包含|过滤掉|删掉|移除",
        score_clause,
    ):
        raise Clarify("请明确要保留的星级或评分档。")
    if len(bands) > 1 or (missing and (mark or bands)):
        raise Clarify("请分开查询不同评分档或无评分评论。")
    if missing:
        check_filter_terms(q, channels, "ratings")
        return RequestIntent("ratings", (0,))
    if not (mark or bands or descriptor) and re.search("评分|打分|评级|打星", q):
        raise Clarify("请明确要查看的星级或评分分布。")
    q = re.sub(
        rf"(?<![\d.])([1-5])(?:{SCORE_UNIT})?([至到~–—-])([1-5]){SCORE_UNIT}",
        lambda m: "、".join(
            f"{i}星" for i in range(min(int(m[1]), int(m[3])), max(int(m[1]), int(m[3])) + 1)
        ),
        q,
    )
    q = re.sub(rf"(?<![\d.])([1-5])([、和与或及])([1-5]){SCORE_UNIT}", r"\1星、\3星", q)
    stars = tuple(sorted({int(m[1]) for m in SCORE.finditer(q)}))
    if mark:
        rest = SCORE.sub("★", q)
        if not stars or re.search(rf"[\d零六七八九十]{SCORE_UNIT}|半星|[☆]", rest) or "★" in q:
            raise Clarify("请明确指定 1 至 5 的有效星级。")
        if re.search(
            r"★(?:或是|或者|以及|[至到~–—和与或及、,-])[\d零六七八九十]|(?<![.\d])\d[、和与或及](?:\d|★)|★[至到~-]$",
            rest,
        ):
            raise Clarify("请为组合中的每个数字注明评分单位。")
        unbound = re.sub(
            r"\d+(?:\.\d+)+|\d+(?:版|天|条|日|周|端|个版本)", "", FULL_DATE.sub("", rest)
        )
        if re.search(r"\d", unbound):
            raise Clarify("仍有未解释的数字，请为每项标明单位。")
        if len(stars) > 1 and re.search(
            r"哪个|哪种|谁|相比|相较|对照|对比★|比★|[vV][sS]|★.*(?:比|相差|差距|多多少|少多少|相比|对照|差多少|分别|各自|各占|各有).*★|★.*★.*(?:相差|差距|多多少|少多少|相比|对照|差多少|分别|各自|各占|各有)|(?:比较|对比|分别)★.*★",
            rest,
        ):
            raise Clarify("星级间比较与合计不同，请分开查各星级。")
        if bands and (
            not set(stars) <= set(next(iter(bands)))
            or (re.search("或|以及|加上|和|与|、", q) and stars != next(iter(bands)))
        ):
            raise Clarify("请分开查询单星和评分档。")
    selected = stars or next(iter(bands), ())
    # 分值范围即使恰好等于低分，也只能执行评分查询。旧合计须有明确档位或合计依据。
    low = selected == (1, 2) and (
        not stars or re.search("合计|总计|合并|一[二两]星|低分|低星|差评", question)
    )
    if semantic or descriptor or (selected and not low):
        check_filter_terms(q, channels, "ratings")
        return RequestIntent("ratings", selected)
    action = explicit_action(question)
    if action == "explain" and not low and not re.search("主问题|贡献|拆解|哪些问题|主要集中", q):
        return RequestIntent("unknown")
    if action in ("cause", "evidence"):
        # 原文和原因由 issue_in 单独核对主题及全部剩余文本。
        return RequestIntent(action, selected)
    if action == "explain":
        check_filter_terms(q, channels, action)
        return RequestIntent(action, selected)
    if low:
        check_filter_terms(q, channels, "low")
        return RequestIntent("low", selected)
    if scope_only(question, channels):
        return RequestIntent("scope")
    return RequestIntent("unknown")


def score_filter(question):
    """仅保留旧调用方的列表返回格式，路由和报告直接使用 RequestIntent。"""
    intent = parse_request(question)
    return list(intent.stars) if intent.route == "ratings" else None
