"""Read-only research on the user's current pair. No report/ticket write path."""

import os
from collections import OrderedDict
from secrets import token_urlsafe
from threading import Lock
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from feedback_lens.analytics.compare import Scope, label_for, selected
from feedback_lens.ingest.parse import digest

from .brief import ask
from .discovery import discover
from .export import draft
from .local import generate
from .meaning import inspect_reviews


class Research(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: Scope
    task: Literal["ask", "inspect", "discover"] = "ask"
    question: str = Field(default="", max_length=240)
    cursor: str = Field(default="", max_length=64)
    page: int = Field(default=1, ge=1, le=167)
    mode: Literal["rules", "lexical-model", "vectors", "full"] = "full"


def routes(db):
    router = APIRouter()
    contexts = OrderedDict()
    lock = Lock()

    @router.post("/analysis/research")
    def research(p: Research, request: Request):
        if request.headers.get("X-Lens-Confirm") != "1":
            raise HTTPException(403, "需要明确确认")
        model = generate if p.mode in {"full", "lexical-model"} else None
        hybrid = p.mode in {"full", "vectors"}
        if model and os.getenv("LENS_MODEL") != "qwen4b":
            raise ValueError(
                "未启用本机模型，请设置 LENS_MODEL=qwen4b 并启动 18766 服务，或选择无模型对照。"
            )
        s = p.scope
        with db.connect() as conn:
            pool = selected(conn, s)

            label = label_for(conn, s)
            source = select(pool).where(pool.c.version.in_(s.versions)).order_by(pool.c.id)
            data = conn.execute(source.limit(2001)).mappings().all()
        if not data or len(data) > 2000:
            raise ValueError("本次范围需要 1 至 2000 条有版本评论，请调整日期、平台或版本。")
        rows = [
            {k: r[k] for k in ("id", "text", "version", "rating", "platform", "main_issue")}
            for r in data
        ]
        envelope = {
            "scope": s.model_dump(mode="json"),
            "label": label,
            "mode": p.mode,
            "pool": len(rows),
        }
        if p.task == "inspect":
            start = (p.page - 1) * 12
            batch = rows[start : start + 12]
            if not batch:
                raise ValueError("没有这一页")
            annotations = inspect_reviews(
                [r["text"] for r in batch], [r["rating"] for r in batch], model
            )
            return envelope | {
                "page": p.page,
                "reviews": [r | a for r, a in zip(batch, annotations, strict=True)],
            }
        if p.task == "discover":
            if not hybrid:
                raise ValueError("未知主题发现需要本地 E5，请选择混合检索。")
            unknown = [r for r in rows if r["main_issue"] in (None, "", "未分类", "未知")]
            groups = discover([r["text"] for r in unknown], model)
            for group in groups:
                ids = group.pop("indices")
                group["revision_ids"] = [unknown[i]["id"] for i in ids]
                group["examples"] = [
                    next(unknown[i] for i in ids if unknown[i]["text"] == e)
                    for e in group["evidence"]
                ]
            return envelope | {"unknown": len(unknown), "groups": groups}
        key = digest(envelope)
        previous = None
        if p.cursor:
            with lock:
                context = contexts.get(p.cursor)
            if not context or context[0] != key:
                raise ValueError("筛选或模式已变化，或上文已过期，请重新提问。")
            previous = context[1]
        result = ask(
            rows,
            p.question,
            previous=previous,
            model=model,
            hybrid=hybrid,
            version_order=list(s.versions),
        )
        # An empty search cannot silently draft an older result.
        cursor = ""
        if result["intent"] != "clarify" and result["claims"]:
            cursor = token_urlsafe(24)
            focus = {
                k: result[k] for k in ("query", "version", "platform", "stars", "intent", "paired")
            }
            refs = [e["id"] for e in result["evidence"]]
            if result["intent"] == "brief" and previous:
                result["source_changed"] = context[2] != refs
                if result["source_changed"]:
                    result["answer"] = "本次引用与上轮不同，请重新核对原文。\n" + result["answer"]
            with lock:
                contexts[cursor] = (key, focus, refs)
                if len(contexts) > 128:
                    contexts.popitem(last=False)
        result.update(envelope)
        if result["intent"] == "brief" and result["claims"]:
            result["draft"] = draft(result)
        return result | {"cursor": cursor}

    return router
