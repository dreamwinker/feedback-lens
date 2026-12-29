from uuid import uuid4

from fastapi import APIRouter, HTTPException
from sqlalchemy import insert, select, update

from feedback_lens.storage.schema import runs, sessions

from .plan import Turn
from .runner import execute, get_run


def routes(db, planner):
    router = APIRouter()

    @router.post("/sessions")
    def new_session():
        sid = uuid4().hex
        with db.begin() as conn:
            conn.execute(insert(sessions).values(id=sid))
        return {"session_id": sid, "model": planner.name}

    @router.post("/sessions/{sid}/runs")
    def ask(sid: str, turn: Turn):
        return execute(db, sid, turn, planner)

    @router.get("/sessions/{sid}/latest")
    def latest(sid: str):
        with db.connect() as conn:
            rid = conn.scalar(select(sessions.c.last_run_id).where(sessions.c.id == sid))
            if not rid:
                raise HTTPException(404, "会话暂无查询")
            return get_run(conn, rid)

    @router.get("/runs/{rid}")
    def read_run(rid: str):
        with db.connect() as conn:
            return get_run(conn, rid)

    @router.get("/runs/{rid}/events")
    def events(rid: str):
        return read_run(rid)["tools"]

    @router.get("/sessions/{sid}/context")
    def context(sid: str):
        from .conversation import checked_state

        with db.connect() as c:
            return checked_state(c, sid)

    @router.get("/sessions/{sid}/runs/{rid}/members")
    def members(sid: str, rid: str, key: str, scope_key: str, page: int = 1):
        from feedback_lens.storage.schema import items, reviews

        from .conversation import checked_state, result_key

        with db.connect() as c:
            current = checked_state(c, sid)
            focus = current["focus"]
            if not focus or current["completed_id"] != rid or focus["scope_key"] != scope_key:
                raise HTTPException(409, "分析范围已变化，请刷新")
            run = get_run(c, rid)
            if (
                run["session_id"] != sid
                or run["status"] != "completed"
                or result_key(run) != focus["result_key"]
            ):
                raise HTTPException(409, "该轮已失效")
            ids = run["tool_results"]["context_details"]["members"].get(key)
            if ids is None or page < 1 or page > max(1, (len(ids) + 19) // 20):
                raise HTTPException(400, "无效的集合或页码")
            visible = ids[20 * (page - 1) : 20 * page]
            snapshot = run["tool_plan"]["scope"]["snapshot_id"]
            rows = (
                c.execute(
                    select(
                        reviews.c.id,
                        reviews.c.version,
                        reviews.c.rating,
                        reviews.c.text,
                        reviews.c.platform,
                        reviews.c.posted_at,
                    )
                    .join(items, items.c.revision_id == reviews.c.id)
                    .where(items.c.snapshot_id == snapshot, reviews.c.id.in_(visible))
                    .order_by(reviews.c.posted_at.desc(), reviews.c.id)
                )
                .mappings()
                .all()
            )
            if [x["id"] for x in rows] != visible:
                raise HTTPException(409, "成员已变化")
            return {
                "run_id": rid,
                "scope_key": scope_key,
                "key": key,
                "page": page,
                "count": len(ids),
                "rows": rows,
            }

    @router.post("/sessions/{sid}/edit")
    def editing(sid: str):
        from .conversation import invalidate, save, state
        from .dialogue import Dialogue

        with db.begin() as c:
            old = state(c, sid, lock=True)
            data = invalidate(c, sid, "reset")
            pending = old["pending"] or Dialogue.subject_from_focus(old["focus"])
            data.update(status="editing", pending=pending, base=old["base"])
            if old.get("constraint"):
                data["constraint"] = old["constraint"]
            save(c, sid, data)
            return data

    @router.post("/sessions/{sid}/reset")
    def reset(sid: str, generation: int | None = None):
        from .conversation import invalidate

        with db.begin() as c:
            return invalidate(c, sid, "reset", generation=generation)

    @router.post("/runs/{rid}/disconnect")
    def disconnect(rid: str):
        from .conversation import invalidate

        with db.begin() as c:
            run = get_run(c, rid)
            return invalidate(c, run["session_id"], "disconnect", rid)

    @router.post("/runs/{rid}/cancel")
    def cancel(rid: str):
        with db.begin() as conn:
            from .conversation import invalidate

            row = conn.execute(
                select(sessions)
                .join(runs, runs.c.session_id == sessions.c.id)
                .where(runs.c.id == rid)
            ).first()
            if row and (row.plan or {}).get("kind") == "a7.3":
                return invalidate(conn, row.id, "cancel", rid)
            changed = conn.execute(
                update(runs)
                .where(runs.c.id == rid, runs.c.status == "running")
                .values(status="cancelled")
            )
            if not changed.rowcount:
                raise HTTPException(409, "没有正在执行的该轮查询")
            return get_run(conn, rid)

    return router
