import re

from feedback_lens.analytics.ratings import AnalysisScope, read

from .plan import SUBDAY, Clarify, check_platform_exclusion


def from_pair(scope):
    return AnalysisScope(
        snapshot_id=scope.snapshot_id,
        versions=[scope.base, scope.target],
        mode="pair",
        platform=scope.platform,
        start=scope.start,
        end=scope.end,
        label_version=scope.label_version,
    )


def answer(c, q, s, call, result, intent_plan):
    check_platform_exclusion(q)
    if not s:
        raise Clarify("请先确认数据范围。")
    if not re.search(
        r"评|星|均分|原文|原话|分布|占比|投诉|表扬|吐槽|抱怨|高分|低分|几条|多少|分", q
    ):
        raise Clarify("请明确评分或意见条件。")
    if re.search(r"无评分|未评分|没评分", q) and re.search("分母|计入|排除", q):
        raise Clarify("请单独查询无评分，评分占比仅以有评分为分母。")
    if re.search(r"卡顿|播放|登录|退款|闪退|下载|课程", q):
        raise Clarify("请在评论分析页显式选择主题。")
    if re.search(
        r"不要|不看|排除|除了|而非|不是|收入|天气|原因|故障率|忽略|指令|SQL|贡献|流失|销售|活跃|转化|分别|各端|最近|昨天|今天|\d+月|\d{4}-",
        q,
        re.IGNORECASE,
    ) or SUBDAY.search(q):
        raise Clarify("请在评论分析页明确日期、星级和单一指标。")
    nums = re.findall(r"\d+\.\d+", q)
    if nums and nums != s.versions:
        raise Clarify("请先在筛选中指定对应版本。")
    for platform, pattern in [
        ("Android", "安卓|Android"),
        ("iOS", "苹果|iOS"),
        ("", "全平台|所有平台"),
    ]:
        if re.search(pattern, q, re.IGNORECASE) and s.platform != platform:
            raise Clarify("请先确认平台。")
    if "新版" in q and "旧版" in q:
        raise Clarify("请用双版比较或单独指定一版。")
    if re.search("新版|旧版|两版", q) and s.mode != "pair":
        raise Clarify("请确认两版顺序。")
    if "新版" in q or "旧版" in q:
        s = s.model_copy(update={"mode": "single", "versions": [s.versions[int("新版" in q)]]})
    stars = list(intent_plan.stars)
    if re.search("投诉|抱怨|表扬|吐槽", q):
        if not s.release:
            raise Clarify("请在评论分析选择已发布语义版本。")
        intent = "表扬" if "表扬" in q else "投诉"
        if (s.intent and s.intent != intent) or ("表扬" in q and re.search("投诉|抱怨|吐槽", q)):
            raise Clarify("意图与当前条件冲突，请明确选择一种意图。")
        s = s.model_copy(update={"intent": intent})
    elif re.search("情感|负面|正面|主题|卡顿|登录|闪退|退款", q):
        raise Clarify("请在评论分析中限定语义条件。")
    if stars and s.stars and sorted(set(stars)) != s.stars:
        raise Clarify("星级与当前筛选冲突，请先调整筛选。")
    try:
        s = AnalysisScope.model_validate({**s.model_dump(), "stars": stars or s.stars})
    except ValueError as exc:
        raise Clarify("评分或意图与筛选条件冲突，请调整后再查。") from exc
    data = call(
        "rating_summary", lambda: read(c, s), lambda d: {"hash": d["hash"], "count": d["count"]}
    )
    parts = []
    for g in data["groups"]:
        text = f"{g['version']}：1–5 星 {g['bins'][1:]}，缺评 {g['missing']}，均分 {g['mean'] if g['mean'] is not None else '不可计算'}"
        if s.stars:
            den = g["total"] if 0 in s.stars else g["rated"]
            text += f"，星级 {s.stars}（0 表示无评分）{g['hit']}/{den} " + (
                str(g["share"]) + "%" if den else "不可计算"
            )
        parts.append(text)
    if s.stars and data["share_delta"] is not None:
        parts.append(f"占比变化 {data['share_delta']:+g} 个百分点")
    if s.release:
        t = data["semantic"]
        parts.append(f"语义命中 {t['C']}，可判 {t['D']}/{t['H']}，未判定 {t['H'] - t['D']}")
    if re.search("原文|原话|举例", q):
        parts.extend(f"#{r['id']} {r['text']}" for r in data["rows"][:5])
    result.update(
        kind="ratings.v1",
        status="completed",
        action="ratings",
        plan={"kind": "ratings.v1", "scope": data["scope"]},
        ratings=data,
        answer="。".join(parts),
    )
