"""仅把经过核对的字段绑定到模板。"""

import re
from html import escape


def safe(value):
    text = escape(str(value), quote=False)
    return re.sub(r"[\\\x60*_{}\[\]()|!#~\r\n]", lambda m: f"&#{ord(m[0])};", text)


def delta(value):
    return "不可计算" if value is None else f"{value:+.2f} 个百分点"


def render(r):
    s = r["scope"]
    m = r["metrics"]
    week = "完整自然周" if m["complete_week"] else "非单个完整自然周"
    lines = [
        f"# {safe(r['app'])} · {safe(s['base'])} 与 {safe(s['target'])} 版本评审",
        "",
        f"报告 {r['id']} · 模板 {r['template']} · 生成于 {r['created_at']}",
        "",
        f"- 渠道 {safe(r['channel'])} · 平台 {safe(s['platform'] or '全部')} · 快照 {s['snapshot_id']} · 标签 {safe(s['label_version'])}",
        f"- 上海时间 Asia/Shanghai · {s['start']} 至 {s['end']}（含首尾，{week}）· 数据截止 {r['cutoff']}",
        f"- 任务 {r['task_id']} · 统计查询 {m['query_id']} · 来源运行 {r['run_id'] or '发现页'}",
        "",
        "## 统计事实",
        "",
        "低分率为 1–2 星评论数除以 1–5 星有评分评论数。按实际版本分组。",
        "",
        "| 版本 | 低分 / 有评分 | 低分率 | 缺评分排除 |",
        "| --- | ---: | ---: | ---: |",
    ]
    for g in m["groups"]:
        rate = "不可计算" if g["rate"] is None else f"{g['rate']:.2f}%"
        lines.append(
            f"| {safe(g['version'])} | {g['low']}/{g['rated']} | {rate} | {g['missing']} |"
        )
    lines.extend(
        [
            "",
            f"未知版本排除 {m['unknown']} 条。低分率变化 {delta(m['delta'])}。",
            "",
            "## 主问题贡献",
            "",
            "以各版全部有评分评论为分母。先用精确分数核对，再逐项舍入，显示值之和可能有尾差。"
            if m["checked"]
            else "分母不足，贡献不可计算。",
            "",
            f"| 主问题 | {safe(s['base'])} | {safe(s['target'])} | 贡献 |",
            "| --- | ---: | ---: | ---: |",
        ]
    )
    for issue in m["issues"]:
        counts = [f"{n}/{g['rated']}" for n, g in zip(issue["counts"], m["groups"])]
        lines.append(
            f"| {safe(issue['issue'])} | {counts[0]} | {counts[1]} | {delta(issue['delta'])} |"
        )
    if m["summary"]:
        top = m["summary"]
        lines.extend(
            [
                "",
                f"{safe(top['issue'])}贡献 {delta(top['change'])}，其余合计 {delta(top['rest'])}。",
            ]
        )
    lines.extend(["", "## 样本限制与待验证假设", ""])
    if (r["app"], r["channel"]) == ("learn", "lab"):
        lines.append("- 演示批次仅含低分样例，不能据此估算产品低分率。")
    lines.extend("- " + safe(w) for w in m["warnings"])
    lines.extend(
        [
            "- 评论仅反映样本关联，不能确认因果。可结合设备分布、操作日志和版本变更核查。",
            "- 检索可能误召回或漏检，样例需人工核实，返回条数不代表问题总数。",
            "",
            "## 原文证据",
            "",
        ]
    )
    if not r["sources"]:
        lines.append("本报告未检索或未选入原文，仅提供统计。")
    for src in r["sources"]:
        key = src["search_id"]
        lines.extend(
            [
                "",
                f"### {safe(src['mode'])} · {safe(src['version'] or '两版')} · {safe(src['issue'] or '全部主题')}",
                "",
                f"- 来源 {key} · 筛选 {src['filter_id']} · 原话轮 {src['run_id'] or '无'}",
                f"- 查询词 {safe(src['query'] or '无')} · 页 {src['page'] or '无'} · 上限 {src['limit']} · 候选 {src['eligible']} · 返回 {len(src['returned'])} 条",
                "- 返回修订顺序 " + ("、".join(map(str, src["returned"])) or "无"),
                "",
            ]
        )
        if not src["returned"]:
            lines.append("本次筛选或检索没有可引用样例，不能据此排除该问题。")
        for q in r["citations"]:
            if q["search_id"] == key:
                lines.extend(
                    [
                        f"修订 {q['id']} · {safe(q['external_id'])} · {safe(q['version'])} · {safe(q['platform'] or '未知平台')} · {safe(q['main_issue'])} · {q['posted_at']} · 片段 [{q['start']}, {q['end']})",
                        "",
                        "> " + safe(q["text"]),
                        "",
                    ]
                )
    return "\n".join(lines).rstrip() + "\n"
