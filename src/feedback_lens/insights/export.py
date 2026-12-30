"""Export untrusted text in indented code blocks. Never an approved report."""


def _literal(value):
    return "\n".join("    " + line for line in str(value).splitlines())


def draft(result):
    s = result["scope"]
    scope = (
        f"快照 #{s['snapshot_id']} · {s['start']} 至 {s['end']} · {s['base']} → {s['target']}\n"
        f"标签 {result['label']} · 研究模式 {result['mode']}\n"
        f"平台 {result['platform'] or s['platform'] or '全部'} · "
        f"星级 {result['stars'] or '全部'} · 版本 {result['version'] or '两版'}"
    )
    blocks = [
        "# 产品反馈研究草稿",
        "待人工核验。未审批、未创建工单。",
        _literal(scope),
        "## 观察与验证计划",
        _literal(result["answer"]),
        "## 原始评价",
    ]
    for row in result["evidence"]:
        meta = (
            f"〔{row['version']} · {row['index'] + 1}〕修订 #{row['id']} · "
            f"{row['platform'] or '平台未知'} · {row['rating'] or '无'} 星"
        )
        blocks.append(_literal(meta + "\n" + row["text"]))
    return "\n\n".join(blocks) + "\n"
