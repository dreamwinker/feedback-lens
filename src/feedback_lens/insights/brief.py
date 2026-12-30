"""Read-only research workflow. Scope first, rank, ground, then render."""

import re
from itertools import zip_longest
from time import perf_counter

from .judgment import judge
from .local import GenerationLimit
from .planning import STOP, plan
from .retrieval import rank


def _versions(rows):
    def key(v):
        return [x.zfill(12) if x.isdigit() else x for x in re.split(r"(\d+)", v)]

    return sorted({r["version"] for r in rows if r["version"]}, key=key)


def _stats(rows):
    ratings = [r["rating"] for r in rows if r["rating"] is not None]
    return {
        "total": len(rows),
        "rated": len(ratings),
        "mean": round(sum(ratings) / len(ratings), 2) if ratings else None,
    }


def _lookup(rows, selected, query, hybrid, split):
    def search(indices, k):
        order = rank([rows[i]["text"] for i in indices], query, hybrid=hybrid, k=k)
        return [indices[j] for j in order]

    if not split:
        return search(selected, 6)
    sides = [search([i for i in selected if rows[i]["version"] == v], 3) for v in split]
    return [i for pair in zip_longest(*sides) for i in pair if i is not None]


def _summarize(rows, hits, p, model, hybrid, split):
    eligible = [i for i in hits if not STOP.search(rows[i]["text"])]
    if not eligible:
        return []
    if not model:
        # An extractive baseline: keep two top distinct examples, interleaved for comparisons.
        return [
            {"indices": [i], "text": rows[i]["text"], "source": "extract"} for i in eligible[:2]
        ]
    return judge(rows, eligible, p, model, split, hybrid)


def _render(out, rows):
    lines = []
    if out["intent"] == "brief":
        lines.append("待审核 · 产品问题草稿")
    lines.append("检索主题 · " + out["query"])
    for version, stats in out["breakdown"].items():
        score = f"{stats['mean']:.2f}" if stats["rated"] else "暂无"
        lines.append(
            f"{version} · 筛选范围 {stats['total']} 条，{stats['rated']} 条有效评分，均分 {score}"
        )
    lines.append("以上是范围统计，不能当作主题频次。")
    if not out["claims"]:
        lines.append("未找到足以回答的原文，请调整主题或扩大筛选范围。")
        return "\n".join(lines)
    if not out.get("judgments"):
        lines.append("以下是排序候选，尚未核对主题相关性。")
    if out.get("judgments"):
        if any(len(e["text"]) > 200 for e in out["evidence"]):
            lines.append("长评仅以前 200 字初判，后文可能有转折。请查看完整引文。")
        roles = {c["role"] for c in out["claims"]}
        if {"正面", "负面"} <= roles:
            lines.append("模型标出正反两种体验，请核对是否涉及同一功能与场景。")
    sides = set()
    for claim in out["claims"]:
        i = claim["indices"][0]
        sides.add(rows[i]["version"])
        role = claim.get("role")
        tag = f"（模型初判{role}）" if role else ""
        lines.append(f"〔{rows[i]['version']} · {i + 1}〕{tag}{claim['text']}")
    if out["paired"] and len(sides) < 2:
        lines.append("仅找到单侧证据，无法判断版本差异。")
    elif out["paired"]:
        lines.append("两个版本都检索到候选原文，无法仅据此断定首次出现的时间。")
    lines.append("个例不代表整体，不能据此判断因果或发帖者身份。")
    if out["intent"] == "brief":
        lines.append(
            "建议验证 · "
            + out.get(
                "check", "按所引平台和版本复现上述体验，记录预期与实际表现，并用相反案例复查。"
            )
        )
        lines.append("待确认 · 复现条件、影响面和负责人。尚未建单。")
    return "\n".join(lines)


def ask(
    rows: list[dict], question: str, *, previous=None, model=None, hybrid=True, version_order=None
):
    """Use only already authorized rows. Local indices map to immutable revisions in the API."""
    if not rows or len(rows) > 2000:
        raise ValueError("请选择含 1 至 2000 条评论的范围")
    versions = version_order or _versions(rows)
    if not versions or len(versions) > 2 or any(r["version"] not in versions for r in rows):
        raise ValueError("请选择一至两个已知版本")
    platforms = sorted({r["platform"] for r in rows if r["platform"]})
    started = perf_counter()
    trace = []

    def call(*args):
        then = perf_counter()
        try:
            return model(*args)
        finally:
            trace.append(round(perf_counter() - then, 3))

    def timed(system, user, fmt, budget):
        try:
            return call(system, user, fmt, budget)
        except GenerationLimit:
            # One fresh, more concise attempt. Never concatenate partial JSON.
            reminder = "仅返回紧凑 JSON，每个字段只写一个最短答案，不要解释或换行。"
            return call(reminder + "\n" + system, user, fmt, budget)

    llm = timed if model else None
    p = plan(question, previous, versions, platforms, llm)
    if not p or p["paired"] and len(versions) < 2:
        return {
            "intent": "clarify",
            "answer": "请明确要检索的产品体验和所选版本。这里只能查阅评论或拟草稿。",
            "hits": [],
            "claims": [],
            "query": "",
            "version": None,
            "platform": None,
            "stars": None,
            "total": 0,
            "mean": None,
            "model_seconds": trace,
            "evidence": [],
        }
    selected = [
        i
        for i, r in enumerate(rows)
        if (not p["version"] or p["version"] == r["version"])
        and (not p["platform"] or p["platform"] == r["platform"])
        and (not p["stars"] or r["rating"] in p["stars"])
    ]
    scope = [rows[i] for i in selected]
    split = versions if p["paired"] else []
    hits = _lookup(rows, selected, p["query"], hybrid, split)
    claims = _summarize(rows, hits, p, llm, hybrid, split)
    cited = list(dict.fromkeys(i for c in claims for i in c["indices"]))
    if not set(cited) <= set(hits) <= set(selected):
        raise ValueError("引用范围核验失败")
    breakdown = {v: _stats([r for r in scope if r["version"] == v]) for v in split}
    out = (
        p
        | _stats(scope)
        | {
            "breakdown": breakdown or {p["version"] or "全部所选版本": _stats(scope)},
            "hits": hits,
            "claims": claims,
            "evidence": [dict(rows[i], index=i) for i in cited],
            "retrieval": "hybrid" if hybrid else "bm25",
            "model_seconds": trace,
            "seconds": round(perf_counter() - started, 3),
            "needs_review": True,
        }
    )
    out["answer"] = _render(out, rows)
    return out
