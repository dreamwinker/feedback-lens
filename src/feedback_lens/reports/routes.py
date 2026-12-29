from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select

from feedback_lens.storage.schema import report_requests, reports

from . import jobs, requests
from .service import freeze, generate, read, verify
from .sources import DiscoveryInput, RunInput


def routes(db, templates):
    router = APIRouter(prefix="/reports")

    @router.post("")
    def create(request: requests.RequestInput | RunInput | DiscoveryInput):
        if isinstance(request, requests.RequestInput):
            return requests.submit(db, request, "sync")
        with db.begin() as conn:
            return generate(conn, freeze(conn, request))

    @router.post("/tasks", status_code=202)
    def enqueue(request: requests.RequestInput | RunInput | DiscoveryInput):
        if isinstance(request, requests.RequestInput):
            return requests.submit(db, request, "async")
        with db.begin() as conn:
            return jobs.enqueue(conn, request)

    @router.get("/requests/{key}")
    def receipt(key: str, session_id: str):
        with db.connect() as c:
            row = requests.lookup(c, key, session_id)
            if not row:
                raise HTTPException(404, "请求不存在")
            return requests.describe(c, row)

    @router.post("/tasks/{tid}/retry")
    def retry(tid: str, request: requests.RequestInput, x_lens_confirm: Literal["1"] = Header()):
        return requests.retry(db, tid, request)

    @router.get("/tasks/{tid}")
    def status(tid: str):
        with db.connect() as conn:
            return jobs.status(conn, tid)

    @router.post("/tasks/{tid}/cancel")
    def cancel(tid: str, x_lens_confirm: Literal["1"] = Header()):
        with db.begin() as conn:
            return jobs.cancel(conn, tid)

    @router.get("")
    def history(request: Request):
        with db.connect() as conn:
            rows = conn.scalars(select(reports.c.data)).all()
            tasks = conn.execute(jobs.listing()).mappings().all()
            recoverable = (
                conn.execute(
                    select(report_requests).where(
                        (report_requests.c.state == "failed")
                        | (
                            (report_requests.c.mode == "sync")
                            & (report_requests.c.state == "queued")
                        )
                    )
                )
                .mappings()
                .all()
            )
        return templates.TemplateResponse(
            request=request,
            name="reports.html",
            context={
                "tasks": tasks,
                "recoverable": recoverable,
                "history": sorted(rows, key=lambda r: r["created_at"], reverse=True),
            },
        )

    @router.get("/{rid}")
    def detail(rid: str):
        with db.connect() as conn:
            return read(conn, rid)

    @router.get("/{rid}/view")
    def view(request: Request, rid: str):
        return templates.TemplateResponse(
            request=request, name="reports.html", context={"r": detail(rid)}
        )

    @router.get("/{rid}/evidence")
    def quotes(rid: str):
        return detail(rid)["citations"]

    @router.get("/{rid}/verify")
    def check(rid: str):
        with db.connect() as conn:
            return verify(conn, rid)

    @router.get("/{rid}/markdown")
    def download(rid: str):
        data = detail(rid)
        return Response(
            data["markdown"],
            media_type="text/markdown",
            headers={"Content-Disposition": f'attachment; filename="report-{data["id"]}.md"'},
        )

    return router
