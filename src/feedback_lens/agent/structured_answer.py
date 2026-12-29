"""Build auditable A7.2 answer facts from the full aggregates and checked citations."""

from fractions import Fraction

from feedback_lens.language import decision

from .structured_plan import ISSUES

LABELS = {
    "count": "条数",
    "increase": "正增量",
    "rise": "上升贡献",
    "fall": "下降贡献",
    "impact": "影响幅度",
}


def requirements(scope, plan):
    stars = scope.stars
    if plan.opinion:
        return {
            "target": "published",
            "metrics": ["count", "share"],
            "numerator": "C",
            "denominator": "D",
        }
    if plan.topic:
        return {
            "target": ISSUES[plan.topic],
            "metrics": plan.metrics or ["count"],
            "numerator": "issue_low",
            "denominator": "rated" if "cause" in plan.operations else "low",
        }
    if not {"ratings", "compare"}.intersection(plan.operations):
        return {
            "target": "low_issues" if plan.order else "examples",
            "metrics": [],
            "order": plan.order,
        }
    metrics = plan.metrics or (["share"] if stars else ["overview"])
    return {
        "target": "ratings",
        "stars": stars,
        "metrics": metrics,
        "metric_stars": plan.metric_stars,
        "basis": {
            key: {
                "count": ["selected"],
                "share": [
                    "selected",
                    "total" if 0 in plan.metric_stars.get(key, stars) else "rated",
                ],
                "mean": ["selected_score", "selected_rated"],
                "distribution": ["selected_bins"],
                "overview": ["low", "high", "rated", "mean", "missing"],
            }[key]
            for key in metrics
        },
    }


def rate(n, d):
    return f"{n}/{d}（{100 * n / d:.2f}%）" if d else "不可计算（分母为零）"


def change(value):
    return f"{value:+g} 个百分点" if value is not None else "不可计算（分母为零）"


def selected_rating(g, stars):
    indices = stars or [1, 2, 3, 4, 5, 0]
    bins = {i: g["bins"][i] for i in indices}
    n = sum(value for i, value in bins.items() if i)
    score = sum(i * value for i, value in bins.items())
    return {
        "bins": bins,
        "count": sum(bins.values()),
        "rated": n,
        "score": score,
        "mean": round(score / n, 2) if n else None,
        "share_denominator": g["total"] if 0 in stars else g["rated"],
    }


def rating_fact(g, stars, metric):
    selected = g.get("by_metric", {}).get(metric, g["selected"])
    if selected != selected_rating(g, stars):
        raise ValueError("分项统计与原始星级分布不符")
    bins = selected["bins"]
    n, score = selected["rated"], selected["score"]
    mean = f"{score}/{n} ≈ {selected['mean']:.2f} 分" if n else "不可计算（无有效评分）"
    d = selected["share_denominator"]
    prefix = g["version"] + (" 星级 " + str(stars) if stars else "")
    if not g["total"]:
        prefix += " 无记录，均分和占比不可计算"
    elif not g["rated"]:
        prefix += " 只有缺评，均分和有效评分占比不可计算"
    labels = ["缺评", "一星", "二星", "三星", "四星", "五星"]
    values = {
        "count": f"共 {selected['count']} 条",
        "share": "占比 "
        + rate(selected["count"] if stars else g["rated"], d)
        + ("（全部可见评论）" if 0 in stars else "（有效评分）"),
        "mean": "均分 " + mean,
        "distribution": "评分分布 "
        + "、".join(f"{labels[i]} {bins[i]}" for i in (stars or [1, 2, 3, 4, 5, 0])),
        "overview": f"低分率 {rate(g['low'], g['rated'])}，高星 {rate(g['high'], g['rated'])}，均分 {mean}，缺评 {g['missing']}",
    }
    return prefix + " " + values[metric]


def ranks(rank, stats):
    order = rank["order"]
    label = LABELS[order]
    if not rank["leaders"]:
        return "当前口径无可排名的" + label + "，请查看分母与各版计数"
    parts = []
    for item in rank["items"][: len(rank["leaders"])]:
        if order == "count":
            value = f"{item['count']}/{sum(g['low'] for g in stats['groups'])} 条低分"
        elif order == "increase":
            value = f"{item['increase']:+d} 条"
        else:
            value = change(item["contribution_pp"])
        parts.append(item["issue"] + " " + value)
    return label + "首位为" + "、".join(parts)


def opinion_quotes(row, scope):
    return [
        o
        for o in row["analysis"]["doc"]["opinions"]
        if decision({"opinions": [o]}, scope.topic, scope.intent)
        and o["quote"]
        and row["text"][o["start"] : o["end"]] == o["quote"]
    ]


def facts(scope, plan, outputs):
    result = {}
    stats = outputs.get("statistics")
    req = requirements(scope, plan)
    if stats:
        groups = stats["groups"]
        if plan.opinion:
            sem = stats["semantic"]
            result["opinions"] = (
                f"正文{scope.topic}{plan.opinion}命中 {sem['C']} 条，占可判 "
                + rate(sem["C"], sem["D"])
                + f"，可判 {sem['D']}/{sem['H']}，未判 {sem['H'] - sem['D']}，已人工审核 {sem['reviewed']} 条"
            )
            if scope.stars:
                for i, g in enumerate(groups):
                    result[f"coverage{i}"] = f"{g['version']} 星级 {scope.stars} 覆盖 " + rate(
                        g["hit"], g["total"] if 0 in scope.stars else g["rated"]
                    )
        elif plan.topic:
            issue = req["target"]
            counts = stats["issues"].get(issue, [0] * len(groups))
            for i, (g, n) in enumerate(zip(groups, counts, strict=True)):
                result[f"issue{i}"] = (
                    f"{g['version']} 低分主问题「{issue}」{n} 条，占"
                    + ("有效评分 " if req["denominator"] == "rated" else "低分 ")
                    + rate(n, g[req["denominator"]])
                )
            if "cause" in plan.operations:
                result["overall"] = (
                    "整体低分率 "
                    + " → ".join(rate(g["low"], g["rated"]) for g in groups)
                    + "，变化 "
                    + change(stats["delta"])
                )
        elif {"ratings", "compare"} & set(plan.operations):
            for i, g in enumerate(groups):
                for k in req["metrics"]:
                    stars = plan.metric_stars.get(k, scope.stars)
                    result[f"{k}{i}"] = rating_fact(g, stars, k)
            if len(groups) == 2 and set(req["metrics"]) & {"share", "overview"}:
                if plan.metric_stars:
                    selections = [g["by_metric"]["share"] for g in groups]
                    rates = [
                        Fraction(g["count"], g["share_denominator"])
                        for g in selections
                        if g["share_denominator"]
                    ]
                    diff = round(float(100 * (rates[1] - rates[0])), 2) if len(rates) == 2 else None
                    result["delta"] = "占比变化 " + change(diff)
                else:
                    result["delta"] = (
                        "占比变化 " + change(stats["share_delta"])
                        if scope.stars
                        else "低分率变化 " + change(stats["delta"])
                    )
    if rank := outputs.get("rank_topics"):
        result["rank"] = ranks(rank, stats)
        if active := rank.get("active_column"):
            result["after"] = "暂排后" + ranks(
                rank["columns"][active], outputs["quality_compare"]["columns"][active]
            )
    if quality := outputs.get("quality_compare"):
        for name, c in quality["columns"].items():
            result[name] = (
                f"{name} 排除 {c['removed']} 条、命中影响 {c['matched_removed']} 条，低分率差 "
                + change(c["delta"])
            )
        result["quality"] = "疑似集合只供敏感性分析"
    for i, b in enumerate(outputs.get("retrieve_evidence", [])):
        version = "、".join(b["scope"]["versions"]) or "全部版本"
        key = f"evidence{i}"
        if b["role"] == "published_match":
            texts = [
                f"#{r['id']}（{r['analysis']['source']}）「{o['quote']}」"
                for r in b["rows"]
                for o in opinion_quotes(r, scope)
            ]
            result[key] = (
                "发布意见举例 " + "、".join(texts) if texts else "未找到符合条件的发布意见"
            )
        elif b["role"] == "examples":
            result[key] = f"{version} 原文范围 {b['count']} 条，展示 {len(b['rows'])} 组"
        elif b["role"] == "checked_opinions":
            support = b["evidence"]["support"]
            result[key] = (
                f"{version} {b['scope']['main_issue']}低分候选 {b['count']} 条，过阈值 {b['qualified']} 条，展示支持 {len(support)} 组"
            )
            if support:
                result[key] += " " + "、".join(
                    f"#{r['id']}「{r['span']['quote']}」" for r in support
                )
            else:
                result[key] += "，未找到可确认的支持原文，不能据此判断没有投诉"
        if counters := b.get("evidence", {}).get("counter"):
            result[key + "counter"] = (
                f"{version} "
                + ("全星级" if b["role"] == "all_stars_counter" else "范围内")
                + "反例 "
                + "、".join(f"#{r['id']}「{r['span']['quote']}」" for r in counters)
            )
    if "cause" in plan.operations:
        result["cause"] = "可描述同窗版本关联，是否由更新导致仍待日志、上线时间与对照验证"
    return result


def summarize(parts):
    return "。".join(parts.values())


def check_answer(parts, answer, scope, plan, outputs):
    required = set()
    groups = outputs.get("statistics", {}).get("groups", [])
    if plan.opinion:
        required.add("opinions")
    elif plan.topic:
        required.update(f"issue{i}" for i in range(len(groups)))
    elif set(plan.operations) & {"ratings", "compare"}:
        required.update(
            f"{name}{i}"
            for name in requirements(scope, plan)["metrics"]
            for i in range(len(groups))
        )
    if "cause" in plan.operations:
        required.update(["cause", "overall"])
    if "rank" in plan.operations:
        required.add("rank")
    if "quality" in plan.operations:
        required.update(outputs["quality_compare"]["columns"])
    if "quotes" in plan.operations:
        required.update(
            f"evidence{i}"
            for i, b in enumerate(outputs["retrieve_evidence"])
            if b["role"] != "all_stars_counter"
        )
    for i, g in enumerate(groups):
        if plan.topic and not plan.opinion:
            n = outputs["statistics"]["target"]["counts"][i]
            if f"」{n} 条" not in parts.get(f"issue{i}", ""):
                raise ValueError("主问题回答与统计不符")
        if f"share{i}" in required:
            stars = plan.metric_stars.get("share", scope.stars)
            hit = sum(g["bins"][j] for j in (stars or range(1, 6)))
            den = g["total"] if 0 in stars else g["rated"]
            if den and f"{hit}/{den}（" not in parts.get(f"share{i}", ""):
                raise ValueError("占比分母错误")
        if f"mean{i}" in required:
            selected = g.get("by_metric", {}).get("mean", g["selected"])
            if selected["rated"] and f"{selected['score']}/{selected['rated']} " not in parts.get(
                f"mean{i}", ""
            ):
                raise ValueError("均分子集错误")
    if plan.order:
        rank = outputs["rank_topics"]
        for item in rank["items"][: len(rank["leaders"])]:
            if plan.order in ("fall", "rise", "impact") and change(
                item["contribution_pp"]
            ) not in parts.get("rank", ""):
                raise ValueError("贡献方向不符")
    for i, b in enumerate(outputs.get("retrieve_evidence", [])):
        if any(
            r["span"]["quote"] not in parts.get(f"evidence{i}", "")
            for r in b.get("evidence", {}).get("support", [])
        ):
            raise ValueError("支持证据缺失")
    if not required.issubset(parts):
        raise ValueError("缺少计划所需字段")
    if not parts or answer != "。".join(parts.values()) or "None%" in answer:
        raise ValueError("所求输出缺失或与核验事实不一致")
