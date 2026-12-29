from typing import Literal

from fastapi import APIRouter, Header, Request
from sqlalchemy import select

from feedback_lens.storage.schema import decisions, drafts, tickets

from .approval import Decision, decide
from .service import Edit, NewDraft, create, detail, edit


def routes(db, templates):
    router = APIRouter()

    @router.post("/reports/{rid}/drafts")
    def start(rid: str, body: NewDraft):
        with db.begin() as conn:
            return create(conn, rid, body.issue, body.revisions)

    @router.get("/drafts/{did}")
    def get(did: str):
        with db.connect() as conn:
            return detail(conn, did)

    @router.patch("/drafts/{did}")
    def change(did: str, body: Edit):
        with db.begin() as conn:
            return edit(conn, did, body)

    @router.post("/drafts/{did}/decision")
    def submit(did: str, body: Decision, x_lens_confirm: Literal["1"] = Header()):
        return decide(db, did, body)

    @router.get("/drafts/{did}/decisions/{key}")
    def receipt(did: str, key: str):
        from fastapi import HTTPException

        with db.connect() as conn:
            saved = conn.scalar(
                select(decisions.c.receipt).where(
                    decisions.c.draft_id == did, decisions.c.operation_key == key
                )
            )
            if not saved:
                raise HTTPException(404, "未找到该草稿的决定回执")
            return saved

    @router.get("/drafts/{did}/view")
    def view(request: Request, did: str):
        with db.connect() as conn:
            data = detail(conn, did)
            related = []
            if data["status"] == "approved":
                related = conn.scalars(
                    select(decisions.c.draft_id).where(
                        decisions.c.ticket_id == data["receipt"]["ticket_id"],
                        decisions.c.decision == "linked",
                    )
                ).all()
        return templates.TemplateResponse(
            request=request, name="tickets.html", context={"d": data, "related": related}
        )

    @router.get("/tickets")
    def inbox(request: Request):
        with db.connect() as conn:
            rows = (
                conn.execute(
                    select(drafts, tickets.c.id.label("ticket_id"))
                    .outerjoin(tickets)
                    .order_by(drafts.c.updated_utc.desc())
                )
                .mappings()
                .all()
            )
        return templates.TemplateResponse(
            request=request, name="tickets.html", context={"rows": rows}
        )

    return router
