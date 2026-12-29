"""A7.1 scoped retrieval. Ranking scores never establish an evidence role."""

import re
import unicodedata
from collections import Counter
from time import perf_counter
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator
from sqlalchemy import func, or_, select

from feedback_lens.analytics.ratings import AnalysisScope, base
from feedback_lens.ingest.parse import digest
from feedback_lens.language import TOPICS, Opinion

from .evidence_roles import classify, facets
from .search import Mode, rank

TOPIC = Opinion.model_fields["topic"].annotation
MAX_MEMBERS = 5000
DISPLAY = 5
INITIAL = 30
EXPANDED = 100


class EvidenceQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: AnalysisScope
    query: Annotated[str, StringConstraints(min_length=1, max_length=200, strip_whitespace=True)]
    topic: TOPIC | None = None
    intent: Literal["投诉", "表扬"] | None = None
    mode: Mode = "tfidf"

    @model_validator(mode="after")
    def valid(self):
        if self.scope.release or self.scope.topic or self.scope.intent or self.scope.flag:
            raise ValueError("原文检索不接受语义发布筛选")
        if self.scope.view != "merged":
            raise ValueError("原文检索不接受语义视图")
        if bool(self.intent) != bool(self.topic) or self.topic == "未知":
            raise ValueError("请同时指定已知证据主题和意见意图")
        return self


def expression_key(text):
    """Normalize layout without erasing questions, numbers or negation."""
    text = unicodedata.normalize("NFC", text).strip()
    text = re.sub(r"[^\S\r\n]+", " ", text)
    text = re.sub(r"[。！!]+$", "", text)
    return re.sub(r"(?<![\d.])\.$", "", text).rstrip()


def members(conn, scope, *, excluded=(), main_issue=None):
    query, snapshot, label = base(conn, scope, excluded)
    r = query.subquery().c
    query = select(r.id, r.version, r.platform, r.rating, r.text, r.posted_at)
    if scope.versions:
        query = query.where(r.version.in_(scope.versions))
    if scope.stars:
        valid = [r.rating.in_([star for star in scope.stars if star])]
        if 0 in scope.stars:
            valid.append(r.rating.is_(None))
        query = query.where(or_(*valid))
    if main_issue:
        query = query.where(func.coalesce(r.main_issue, "未分类") == main_issue)
    source = query.distinct().subquery()
    count = conn.scalar(select(func.count()).select_from(source))
    if count > MAX_MEMBERS:
        raise ValueError("范围超过 5000 条修订，请缩小时间或平台")
    rows = conn.execute(select(source).order_by(source.c.id)).mappings().all()
    groups = {}
    for row in rows:
        groups.setdefault(expression_key(row["text"]), []).append(row["id"])
    resolved = scope.model_dump(mode="json", exclude={"release", "view", "topic", "intent", "flag"})
    resolved.update(label_version=label, app=snapshot["app"], channel=snapshot["channel"])
    if excluded:
        resolved["excluded"] = sorted(set(excluded))
    if main_issue:
        resolved["main_issue"] = main_issue
    return resolved, count, rows, groups


def fold(entries, limit=DISPLAY):
    picked = {}
    for entry in entries:
        picked.setdefault(entry["expression_key"], entry)
    return list(picked.values())[:limit]


def retrieve(conn, request: EvidenceQuery, *, audit=False, excluded=(), main_issue=None):
    started = perf_counter()
    scope, count, rows, groups = members(
        conn, request.scope, excluded=excluded, main_issue=main_issue
    )
    scope_key = digest(scope)
    mode = request.mode
    roles = {}
    methods = {}
    begin = perf_counter()
    matches = rank(
        request.query, [row["text"] for row in rows], mode, len(rows), independent_vector=True
    )
    ranked_ms = (perf_counter() - begin) * 1000
    begin = perf_counter()
    axes = facets(request.query, request.topic)
    exact = Counter(row["text"] for row in rows)

    def describe(row, score, role, span, source):
        key = expression_key(row["text"])
        ids = groups[key]
        return {
            **dict(row),
            "score": score,
            "role": role,
            "span": span,
            "frequency": len(ids),
            "verbatim_frequency": exact[row["text"]],
            "member_ids": ids,
            "expression_key": key,
            "retrieval": source,
            "scope_key": scope_key,
            "text_digest": digest(row["text"]),
        }

    def role_for(text, selected_axes):
        key = (text, frozenset(selected_axes))
        if key not in roles:
            roles[key] = classify(text, request.topic, request.intent, selected_axes)
        return roles[key]

    entries = []
    ranked_scores = {}
    for index, score in matches:
        row = rows[index]
        role, span = role_for(row["text"], axes)
        entries.append(describe(row, score, role, span, "query"))
        ranked_scores[row["id"]] = score

    # Experiment stages use only the original query ordering.
    expanded = entries[:EXPANDED]
    evidence = {
        role: fold(entry for entry in entries if entry["role"] == role)
        for role in ("support", "related", "uncertain")
    }

    # Counterexamples need an identifiable property. Resolve vague topic
    # queries through the verified supporting snippets, never unrelated text.
    counter_axes = axes.copy()
    if request.topic and not counter_axes and re.search(TOPICS[request.topic], request.query):
        for entry in evidence["support"]:
            counter_axes.update(facets(entry["span"]["quote"], request.topic))
    counter_started = perf_counter()
    counters = []
    if counter_axes:
        for row in rows:
            role, span = role_for(row["text"], counter_axes)
            if role == "counter":
                score = ranked_scores.get(row["id"])
                counters.append(describe(row, score, role, span, "counter_scope"))
        counters.sort(
            key=lambda entry: (
                entry["score"] is None,
                -(entry["score"] or 0),
                entry["id"],
            )
        )
    evidence["counter"] = fold(counters)
    counter_ms = (perf_counter() - counter_started) * 1000
    counter_stats = {
        "axes": sorted(counter_axes),
        "scanned": count if counter_axes else 0,
        "eligible": len(counters),
        "beyond_query_threshold": sum(entry["score"] is None for entry in counters),
        "elapsed_ms": counter_ms,
    }
    if audit:
        rerank_began = perf_counter()
        priority = {"support": 0, "counter": 1, "related": 2, "uncertain": 3}
        reranked = fold(sorted(expanded, key=lambda entry: priority[entry["role"]]))
        rerank_ms = (perf_counter() - rerank_began) * 1000
        methods[mode] = {
            "raw": entries[:DISPLAY],
            "folded": fold(entries[:INITIAL]),
            "expanded": fold(expanded),
            "reranked": reranked,
            "initial_ids": [entry["id"] for entry in entries[:INITIAL]],
            "expanded_ids": [entry["id"] for entry in expanded],
            "scanned": count,
            "qualified": len(entries),
            "initial_pool": min(INITIAL, len(entries)),
            "expanded_pool": len(expanded),
            "rank_ms": ranked_ms,
            "verify_ms": (perf_counter() - begin) * 1000 - rerank_ms - counter_ms,
            "counter_scan": counter_stats,
            "rerank_ms": rerank_ms,
            "evidence": evidence,
        }
    return {
        "scope": scope,
        "scope_key": scope_key,
        "count": count,
        "qualified": len(entries),
        "ranked_ids": [r["id"] for r in entries],
        "counter_ids": [r["id"] for r in counters],
        "counter_scan": counter_stats,
        "evidence": evidence,
        "mode": request.mode,
        "topic": request.topic,
        "intent": request.intent,
        "elapsed_ms": (perf_counter() - started) * 1000,
        **({"audit": methods} if audit else {}),
    }
