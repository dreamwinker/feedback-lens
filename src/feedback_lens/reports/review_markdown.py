"""Deterministic rendering. No generated prose or model calls during export."""

import re

ROLES = {
    "support": "支持",
    "counter": "反例",
    "related": "仅相关",
    "uncertain": "待核",
    "examples": "评分样例",
    "published_match": "发布意见",
}


def escape(value):
    return (
        re.sub(r"([\\\\`*_{}\[\]<>|])", r"\\\1", str(value)).replace("\n", " ").replace("\r", " ")
    )


def render_review(data):
    s = data["scope"]
    versions = " → ".join(s["versions"]) or "全部版本"
    claims = data["claims"]
    title = "暂排假设预览" if data["hypothetical"] else "反馈分析报告"
    lines = [
        f"# {title} · {escape(data['app'])} / {escape(data['channel'])}",
        "",
        "## 结论与依据",
        "",
        "提问　" + escape(data["question"]),
        "",
        *[f"- **{k}**　{escape(v)}" for k, v in claims.items() if not k.startswith("evidence")],
        "",
        "## 统计范围与分母",
        "",
        f"{escape(versions)} · {escape(s['platform'] or '全部平台')} · {s['start'] or '不限'} 至 {s['end'] or '不限'}（上海时间）",
        "",
        f"快照 #{s['snapshot_id']} · 标签 {escape(s['label_version'])} · 星级 {s['stars'] or '按指标分别计算'} · 语义发布 {data['release'] or '未使用'}",
        "",
        "低分为一、二星，高星为四、五星。均分仅使用有效评分，缺评占比以全部评论为分母。以下为基础范围。",
        "",
        "|版本|全部|有效评分|低分|高星|缺评|总分|",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for g in data["metrics"]["groups"]:
        lines.append(
            "|"
            + "|".join(
                escape(g[k])
                for k in ("version", "total", "rated", "low", "high", "missing", "score")
            )
            + "|"
        )
    if data["basis"]:
        lines.extend(["", f"审核记录截止第 {data['basis'][0]} 条。"])
    lines.extend(["", "## 证据与相反体验", ""])
    lines.extend(f"- **{k}**　{escape(v)}" for k, v in claims.items() if k.startswith("evidence"))
    for pos, ref in enumerate(data["citations"], 1):
        lines.extend(
            [
                "",
                f"**E{pos} · {ROLES[ref['role']]}**　{escape(ref['main_issue'] or ref['topic'] or '评分')} · {escape(ref['version'])} · {escape(ref['platform'] or '未知平台')} · 修订 #{ref['id']} · 字符 [{ref['start']}, {ref['end']})",
                "",
                "> " + escape(ref["text"]),
                "",
                f"来源 {escape(ref['source'])} · 范围 `{ref['scope_key']}`",
            ]
        )
    for role, notice in [
        ("support", "没有可确认的主问题支持证据。相关原文和评分样例不能代替支持证据。"),
        ("counter", "相反体验证据不足，不能据此认定不存在反例。"),
    ]:
        if not any(ref["role"] == role for ref in data["citations"]):
            lines.extend(["", notice])
    lines.extend(
        [
            "",
            "## 限制与下一步",
            "",
            *data["metrics"]["warnings"],
            "",
            f"冻结报告 `{data['id']}` · 完成轮 `{data['run_id']}` · 模板 {data['template']}",
            "",
            f"生成时间 {data['created_at']} · 输入摘要 `{data['input_digest']}`",
            "",
        ]
    )
    return "\n".join(lines)
