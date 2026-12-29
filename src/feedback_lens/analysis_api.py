"""分析操作。只有本机显式确认的请求可写，查询与导出不触发推理。"""

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from . import quality, records, semantics
from .analytics.ratings import AnalysisScope
from .ingest.parse import require_no_contact
from .storage.schema import artifacts, batches, items, reviews, tasks
from .topics.evidence import EvidenceQuery, retrieve


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: AnalysisScope
    owner: str = ""
    seq: int = 0
    key: str = ""
    ids: list[int] = []
    decision: str | list[dict] = ""
    reason: str = ""
    model: str = "rules"
    partial: bool = False
    candidates: bool = False


def routes(db):
    router = APIRouter(prefix="/analysis")

    @router.post("/evidence/search")
    def search(p: EvidenceQuery):
        with db.connect() as c:
            return retrieve(c, p)

    @router.get("/history/{sid}")
    def history(sid: int):
        if sid <= 0:
            raise ValueError("快照编号必须为正整数")
        with db.connect() as c:
            rows = c.execute(
                select(artifacts.c.id, artifacts.c.kind, artifacts.c.created)
                .where(artifacts.c.snapshot_id == sid)
                .order_by(artifacts.c.created.desc())
            )
            return [dict(r) for r in rows.mappings()]

    @router.get("/record/{owner}")
    def record(owner: str, sid: int):
        with db.connect() as c:
            r = records.load(c, owner, None, sid)
            log = records.history(c, owner)
            result = {"kind": r.kind, "history": log, "seq": len(log), "body": r.body}
            if r.kind == "semantic":
                result["progress"] = semantics.progress(c, owner)
                result["errors"] = [
                    dict(x)
                    for x in c.execute(
                        select(tasks.c.revision_id, tasks.c.errors).where(
                            tasks.c.run_id == owner, tasks.c.state == "failed"
                        )
                    ).mappings()
                ]
            if r.kind == "release":
                result["body"] = {k: v for k, v in r.body.items() if k != "data"}
            if r.kind == "comparison":
                legacy = "projection_version" not in r.body
                saved = r.body["scope"]
                if legacy:
                    # 历史快照可含当时允许、现在互斥的条件。仍验证其他字段。
                    frozen = AnalysisScope.model_validate({**saved, "intent": ""}).model_copy(
                        update={"intent": saved.get("intent", "")}
                    )
                    result["warning"] = (
                        "旧版口径复算，仅作历史核验。特殊标记可能跨意见，请按当前口径重查。"
                    )
                else:
                    frozen = AnalysisScope.model_validate(saved)
                if r.body.get("projection_version") == 2:
                    raw = quality.raw_compare(c, frozen, r.body["owner"], cutoff=r.body["cutoff"])
                    rerun = quality.project_result(c, frozen, raw)
                else:
                    rerun = quality.calculate(
                        c, frozen, r.body["owner"], 1, r.body["cutoff"], r.body["sets"], legacy=True
                    )
                from fastapi.encoders import jsonable_encoder

                result["verified"] = all(jsonable_encoder(v) == r.body[k] for k, v in rerun.items())
                if legacy:
                    quality.project_result(c, frozen, result["body"], legacy=True)
            return result

    @router.get("/revision/{sid}/{rid}")
    def revision(sid: int, rid: int):
        with db.connect() as c:
            row = c.execute(
                select(items.c.external_id, batches.c.app, batches.c.channel)
                .select_from(items.join(reviews).join(batches))
                .where(items.c.snapshot_id == sid, items.c.revision_id == rid)
            ).first()
            if not row:
                raise ValueError("修订不属于此快照")
            return [
                dict(r)
                for r in c.execute(
                    select(
                        reviews.c.id,
                        reviews.c.batch_id,
                        reviews.c.text,
                        reviews.c.rating,
                        reviews.c.posted_at,
                    )
                    .join(batches)
                    .where(
                        batches.c.app == row.app,
                        batches.c.channel == row.channel,
                        reviews.c.external_id == row.external_id,
                        reviews.c.id <= rid,
                    )
                    .order_by(reviews.c.id)
                ).mappings()
            ]

    @router.get("/export/{key}")
    def export(key: str, sid: int):
        from fastapi.responses import JSONResponse

        r = record(key, sid)
        if not r.get("verified"):
            raise ValueError("请先复算冻结对照")
        data = r["body"]
        if "warning" in r:
            data["warning"] = r["warning"]
        for col in data["columns"].values():
            for field in ("rows", "excluded"):
                col.pop(field, None)
        data.pop("sets")
        return JSONResponse(
            data, headers={"Content-Disposition": f'attachment; filename="comparison-{key}.json"'}
        )

    @router.post("/compare/{key}")
    def compare(key: str, scope: AnalysisScope, page: int = Query(1, ge=1)):
        with db.connect() as c:
            result = quality.compare(c, scope, key, page)
            groups = records.load(c, key).body["groups"]
            matches = quality.visible_members(c, scope)
            result["history"] = []
            for entry in records.history(c, key)[: result["cutoff"]]:
                ids = sorted(matches.intersection(entry["body"]["ids"]))
                if ids:
                    result["history"].append(dict(entry, body=dict(entry["body"], ids=ids)))
            result["groups"] = []
            for g in groups:
                ids = sorted(matches.intersection(g["members"]))
                if not ids:
                    continue
                result["groups"].append(
                    dict(g, matching=ids, members=ids, group_size=len(g["members"]))
                )
            return result

    @router.post("/command/{action}")
    def command(action: str, p: Command, request: Request):
        if request.headers.get("X-Lens-Confirm") != "1":
            raise HTTPException(403, "需要明确确认")
        sid = p.scope.snapshot_id
        with db.begin() as c:
            if c.dialect.name == "sqlite":
                c.exec_driver_sql("BEGIN IMMEDIATE")
            if p.owner:
                records.load(c, p.owner, None, sid)
            if action == "start":
                return semantics.start(c, sid, p.model)
            if action in ("cancel", "retry"):
                return semantics.control(c, p.owner, action)
            if action == "publish":
                return semantics.publish(c, p.owner, p.partial, p.candidates)
            if action == "detect":
                return quality.run(c, sid)
            if action == "decide":
                require_no_contact(p.reason)
                return records.decide(c, p.owner, sid, p.seq, p.key, p.ids, p.decision, p.reason)
            if action == "freeze":
                return quality.freeze(c, p.scope, p.owner)
            raise ValueError("未知操作")

    return router
