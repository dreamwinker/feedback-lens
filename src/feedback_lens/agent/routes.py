from uuid import uuid4

from fastapi import APIRouter, HTTPException
from sqlalchemy import insert, update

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

    @router.get("/runs/{rid}")
    def read_run(rid: str):
        with db.connect() as conn:
            return get_run(conn, rid)

    @router.get("/runs/{rid}/events")
    def events(rid: str):
        return read_run(rid)["tools"]

    @router.post("/runs/{rid}/cancel")
    def cancel(rid: str):
        with db.begin() as conn:
            changed = conn.execute(
                update(runs)
                .where(runs.c.id == rid, runs.c.status == "running")
                .values(status="cancelled")
            )
            if not changed.rowcount:
                raise HTTPException(409, "没有正在执行的该轮查询")
            return get_run(conn, rid)

    return router
