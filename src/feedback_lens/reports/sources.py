from datetime import UTC, datetime
from uuid import uuid4

from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, PositiveInt
from sqlalchemy import insert, select

from feedback_lens.agent.plan import QueryPlan, check_platform_exclusion, parse_request
from feedback_lens.agent.runner import check_lineage, get_run
from feedback_lens.analytics.compare import Scope, evidence, label_for
from feedback_lens.ingest.parse import digest, redact, require_no_contact
from feedback_lens.storage.schema import search_results
from feedback_lens.topics.service import records


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    search_id: str = Field(pattern="^[a-f0-9]{32}$")
    revisions: list[PositiveInt] = Field(max_length=10)


class DiscoveryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: Scope
    sources: list[Selection] = Field(default_factory=list, max_length=20)


class RunInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str = Field(pattern="^[a-f0-9]{32}$")


def canonical(conn, scope):
    return dict(scope.model_dump(mode="json"), label_version=label_for(conn, scope))


def remember(conn, scope, result, version, issue, *, mode, query="", run_id=None):
    """在返回给浏览器的同一次事务中保存有序命中。取样和 A2 使用页码。"""
    key = uuid4().hex
    hits = [dict(row, start=0, end=len(row["text"])) for row in result["rows"]]
    payload = {
        "scope": canonical(conn, scope),
        "mode": mode,
        "query": redact(query),
        "run_id": run_id,
        "version": version,
        "issue": issue,
        "page": result.get("page"),
        "limit": 10 if "page" in result else 5,
        "eligible": result.get("total", result.get("eligible")),
        "filter_id": result["evidence_filter_id"],
        "hits": hits,
    }
    conn.execute(
        insert(search_results).values(
            id=key,
            snapshot_id=scope.snapshot_id,
            created_utc=datetime.now(UTC).replace(tzinfo=None),
            payload=jsonable_encoder(payload),
        )
    )
    return dict(result, search_id=key)


def from_run(conn, rid):
    turn = get_run(conn, rid)
    channel = (turn.get("plan") or {}).get("filters", {}).get("channel", "")
    check_platform_exclusion(turn["question"])
    intent = parse_request(turn["question"], [channel])
    if (
        not intent.low_action
        or intent.low_action != turn.get("action")
        or turn.get("kind", "low.v1") != "low.v1"
        or (turn.get("plan") or {}).get("metric") != "low_rating_rate"
    ):
        raise ValueError("只有已完成的低分计划可生成报告")
    if turn["status"] not in ("completed", "insufficient_data"):
        raise ValueError("请先完成统计查询")
    if intent.route in ("scope", "cause"):
        check_lineage(conn, turn["parent_id"], turn["session_id"])
    ref = turn.get("reference")
    if turn.get("action") == "cause" and not ref:
        raise ValueError("追问来源缺失")
    if ref:
        if ref["run_id"] != turn["parent_id"]:
            raise ValueError("引用轮不匹配")
        original = get_run(conn, ref["run_id"])
        if (
            parse_request(original["question"]).route != "evidence"
            or original["status"] != "completed"
            or original["session_id"] != turn["session_id"]
            or original["scope"] != turn["scope"]
            or original["plan"] != turn["plan"]
            or not original.get("evidence")
        ):
            raise ValueError("原话轮范围不一致")
        turn = original
    scope = Scope.model_validate(turn["scope"])
    if scope != QueryPlan.model_validate(turn["plan"]).to_scope() or not turn.get("metrics"):
        raise ValueError("运行计划与统计范围不一致")
    selections = []
    page = turn.get("evidence")
    # A2 分母不足时在统计步骤就停止，尚未执行原文工具。
    if turn["status"] == "insufficient_data":
        if page or turn["metrics"]["delta"] is not None:
            raise ValueError("分母不足状态与原始结果冲突")
    elif turn.get("action") == "evidence" and not page:
        raise ValueError("原话来源缺失")
    if page:
        f = page["filter"]
        current = evidence(conn, scope, f["version"], f["issue"], page["page"])
        if page != jsonable_encoder(current):
            raise ValueError("保存的原话页与快照不符")
        ids = [r["id"] for r in page["rows"]]
        if ref:
            if (
                ref["evidence_filter_id"] != page["evidence_filter_id"]
                or ref["revision_ids"] != ids[:3]
            ):
                raise ValueError("追问修订与原话不符")
            ids = ref["revision_ids"]
        saved = remember(
            conn, scope, page, f["version"], f["issue"], mode="A2", run_id=turn["run_id"]
        )
        selections.append(Selection(search_id=saved["search_id"], revisions=ids))
    return scope, selections, turn["metrics"]


def lookup(conn, key):
    payload = conn.scalar(select(search_results.c.payload).where(search_results.c.id == key))
    if payload is None:
        raise ValueError("找不到原检索结果")
    return payload


def freeze_sources(conn, scope, selections):
    frozen = []
    seen = set()
    for pick in selections:
        key = pick.search_id
        data = lookup(conn, key)
        require_no_contact(data["issue"])
        if key in seen or data["scope"] != scope:
            raise ValueError("来源重复或与报告范围不符")
        seen.add(key)
        ids = [r["id"] for r in data["hits"] if r["id"] in pick.revisions]
        if len(ids) != len(pick.revisions) or (data["hits"] and not ids):
            raise ValueError("请选择该次实际返回的修订，不得重复或替换")
        frozen.append({"search_id": key, "revisions": ids, "checksum": digest([key, ids, data])})
    return frozen


def resolve_sources(conn, inputs):
    sources = []
    citations = []
    scope = Scope.model_validate(inputs["scope"])
    for frozen in inputs["sources"]:
        key = frozen["search_id"]
        data = lookup(conn, key)
        if (
            digest([key, frozen["revisions"], data]) != frozen["checksum"]
            or data["scope"] != inputs["scope"]
        ):
            raise ValueError("冻结来源已变化")
        hits = data.pop("hits")
        sources.append(dict(data, search_id=key, returned=[h["id"] for h in hits]))
        selected = [h for h in hits if h["id"] in frozen["revisions"]]
        if [h["id"] for h in selected] != frozen["revisions"]:
            raise ValueError("引用不在原结果集内")
        for hit in selected:
            rows = records(
                conn, scope, version=data["version"], issue=data["issue"], revision=hit["id"]
            )
            if not rows:
                raise ValueError("修订不属于指定范围、版本或主题")
            row = jsonable_encoder(rows[0])
            if any(hit[k] != v for k, v in row.items() if k != "text"):
                raise ValueError("原话归属不一致")
            start, end = hit["start"], hit["end"]
            if not 0 <= start < end <= len(row["text"]) or row["text"][start:end] != hit["text"]:
                raise ValueError("原文片段不一致")
            citations.append(dict(row, search_id=key, start=start, end=end, text=hit["text"]))
    return sources, citations
