import csv
from pathlib import Path

from fastapi import FastAPI, File, Form, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import TypeAdapter
from starlette.middleware.trustedhost import TrustedHostMiddleware

from feedback_lens.agent.model import configured_planner
from feedback_lens.agent.routes import routes
from feedback_lens.analytics.compare import Scope, catalog, compare, evidence
from feedback_lens.ingest.parse import FIELDS
from feedback_lens.ingest.service import StalePreview, confirm, prepare
from feedback_lens.reports.routes import routes as report_routes
from feedback_lens.reports.sources import remember
from feedback_lens.storage.db import database
from feedback_lens.tickets.routes import routes as ticket_routes
from feedback_lens.topics.routes import routes as topic_routes

WEB = Path(__file__).parent / "web"
templates = Jinja2Templates(directory=WEB)


def create_app(engine=None, planner=None):
    db = engine or database()
    app = FastAPI(docs_url=None, redoc_url=None)
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"]
    )
    planner = planner or configured_planner()
    app.include_router(routes(db, planner))
    app.include_router(topic_routes(db))
    app.include_router(report_routes(db, templates))
    app.include_router(ticket_routes(db, templates))
    app.mount("/static", StaticFiles(directory=WEB / "static"), name="static")

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        return JSONResponse({"detail": "请检查两个不同版本、快照和起止日期"}, status_code=422)

    @app.exception_handler(csv.Error)
    @app.exception_handler(ValueError)
    async def bad_input(request, exc):
        message = (
            "请使用格式正确的 UTF-8 CSV" if isinstance(exc, (UnicodeError, csv.Error)) else str(exc)
        )
        return JSONResponse(
            {"detail": message}, status_code=409 if isinstance(exc, StalePreview) else 400
        )

    @app.get("/")
    def home(request: Request):
        with db.connect() as conn:
            data = catalog(conn)
        return templates.TemplateResponse(
            request=request,
            name="index.html",
            context={
                "catalog": jsonable_encoder(data),
                "fields": FIELDS,
                "model_name": "离线规则" if planner.name == "offline-rules" else planner.name,
            },
        )

    @app.get("/discovery")
    def discovery(request: Request):
        with db.connect() as conn:
            data = catalog(conn)
        return templates.TemplateResponse(
            request=request, name="discovery.html", context={"catalog": jsonable_encoder(data)}
        )

    @app.post("/compare")
    def metrics(scope: Scope):
        with db.connect() as conn:
            return compare(conn, scope)

    @app.post("/evidence")
    def quotes(
        scope: Scope,
        version: str = "",
        issue: str = "",
        page: int = Query(1, ge=1, le=100000),
        save: bool = False,
    ):
        with db.begin() as conn:
            result = evidence(conn, scope, version, issue, page)
            if save:
                return remember(conn, scope, result, version.strip(), issue, mode="筛选取样")
            return result

    def columns(value):
        try:
            mapping = TypeAdapter(dict[str, str]).validate_json(value)
        except ValueError:
            raise ValueError("映射必须是字段名与源列名组成的 JSON 对象") from None
        if set(mapping) - set(FIELDS):
            raise ValueError("字段映射含未知目标列")
        return mapping

    @app.post("/imports/preview")
    def preview(file: bytes = File(), mapping: str = Form("{}")):
        with db.connect() as conn:
            return prepare(conn, file, columns(mapping)).public()

    @app.post("/imports/{token}/confirm")
    def commit(request: Request, token: str, file: bytes = File(), mapping: str = Form("{}")):
        if request.headers.get("X-Lens-Confirm") != "1":
            return JSONResponse({"detail": "请在本地工作台确认"}, status_code=403)
        return {"snapshot_id": confirm(db, file, columns(mapping), token)}

    return app
