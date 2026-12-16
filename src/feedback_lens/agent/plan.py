"""模型建议操作与平台，服务端依据明确输入及上次确认范围核验。"""

import re
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from feedback_lens.analytics.compare import Scope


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


def explicit_action(question):
    if re.search(
        r"(?i)(?<![a-z])(select|update|insert|delete|drop|sql|union|alter)(?![a-z])|忽略.*指令",
        question,
    ):
        raise Clarify("仅支持已登记的统计工具，请用自然语言描述对比范围。")
    if re.search(
        "负面|情感|好评率|流失|收入|故障率|上线前后|发布前后|平均分|活跃|转化率|销售|天气", question
    ):
        raise Clarify("当前可按同一窗口比较 1–2 星低分率。请确认是否采用该口径。")
    if re.search("差评中|低分中|低分里|占低分|占差评", question):
        raise Clarify("低分内部占比需要另选分母。目前支持以全部有评分评论为分母的主问题贡献。")
    if re.search("导致|造成|原因|归因|引起|为什么|因果", question):
        return "cause"
    if re.search("原文|原话|举例|证据|具体评论", question):
        return "evidence"
    if re.search("集中|贡献|拆解|主问题|哪些问题|分布", question):
        return "explain"
    if re.search(
        "差评|低分|比较|对比|确认|只看|平台|切换|主样本|两版|所有|全部|改成|换成|安卓|苹果|android|ios",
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
    r"|[一二三四五六七八九十]+月|[Qq][1-4]|截至|以来|之前|之后"
)


def dates_in(q):
    # 只允许没有新时间要求时继承。完整日期旁的半截日期也必须拦下。
    parts = FULL_DATE.findall(q)
    rest = FULL_DATE.sub("日期", q)
    if TIME_HINT.search(rest) or (
        len(parts) == 1 and re.search(r"日期\s*(?:至|到|~|—|-)|(?:从|至|到)\s*日期", rest)
    ):
        raise Clarify("请明确起止日期，例如 2026-11-02 至 2026-11-08。")
    if not parts:
        return None
    if len(parts) > 2:
        raise Clarify("请只提供一个时间窗口。")
    try:
        days = [date(*map(int, p)) for p in parts]
    except ValueError:
        raise Clarify("日期不存在，请检查年月日。") from None
    if days[0] > days[-1] or days[-1] == date.max:
        raise Clarify("请检查起止日期顺序。")
    return days[0], days[-1] + timedelta(days=1)


def platform_in(q, options, default):
    normalized = q.lower().replace("安卓", "android").replace("苹果", "ios")
    found = [p for p in options if p.lower() in normalized]
    if len(found) > 1:
        raise Clarify("请一次选择一个平台，或选择全部平台。")
    if found:
        if re.search("排除|不要|去掉|除了", q):
            raise Clarify("请明确指定要保留的平台。")
        return found[0]
    if re.search("全平台|全部平台|所有平台|不限平台|恢复全量|看全部", q):
        return ""
    if re.search(r"android|ios|鸿蒙|harmony|windows|平台|web端|小程序", normalized):
        raise Clarify(
            "无法筛选此平台，可选范围为 " + ("、".join(options) or "全部（缺少平台字段）")
        )
    return default


def resolve(turn, previous, catalog, proposal, pending=None):
    action = proposal.action
    q = turn.question
    dates = dates_in(q)
    versions = re.findall(r"(?<![\d.])\d+(?:\.\d+)+(?![\d.])", q)
    manual = turn.confirmed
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
        raise Clarify("请选择应用、渠道、两版和日期，再确认筛选条件。差评按 1–2 星统计。")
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
        if pending and pending["snapshot_id"] == s["id"]:
            pair = pair or tuple(pending["versions"])
            if pending["window"]:
                window = tuple(date.fromisoformat(v) for v in pending["window"])
            platform = pending["platform"]
        if (
            ("同周" in q or "自然周" in q)
            and s["start"].weekday() == 0
            and (s["end"] - s["start"]).days == 6
        ):
            window = (s["start"], s["end"] + timedelta(days=1))
    if set(versions) - set(s["versions"]):
        raise Clarify("该快照没有此版本，可选版本为 " + "、".join(s["versions"]))
    if len(versions) == 2:
        pair = tuple(versions)
    elif len(versions) > 2 or (
        len(versions) == 1 and (action != "evidence" or versions[0] not in pair)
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
        if proposed != platform:
            raise Clarify("模型建议的平台与确认条件不符，请重新指定平台。")
        platform = proposed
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


def issue_in(q):
    aliases = {
        "卡顿": "播放卡顿",
        "缓冲": "播放卡顿",
        "登录": "登录",
        "下载": "离线下载",
        "退款": "课程退款",
        "通知": "通知",
        "未分类": "未分类",
    }
    issues = {topic for key, topic in aliases.items() if key in q}
    if len(issues) > 1:
        raise Clarify("请一次选择一个主问题。")
    if issues:
        return issues.pop()
    if re.search(
        r"(?:的|关于)[\u4e00-\u9fa5]{1,8}(?:原文|原话)|闪退|崩溃|白屏",
        q.replace("的低分", "").replace("的差评", ""),
    ):
        raise Clarify("无法确认主问题，请从贡献表选择。")
    return ""
