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
    from .analysis_api import routes as analysis_routes
    from .insights.routes import routes as research_routes

    app.include_router(research_routes(db))

    app.include_router(analysis_routes(db))
    app.include_router(routes(db, planner))
    app.include_router(topic_routes(db))
    app.include_router(report_routes(db, templates))
    app.include_router(ticket_routes(db, templates))
    app.mount("/static", StaticFiles(directory=WEB / "static"), name="static")

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        if any("特殊评论与所选意图冲突" in e["msg"] for e in exc.errors()):
            return JSONResponse(
                {"detail": "特殊评论与所选意图冲突，请选择相同意图或全部。"}, status_code=422
            )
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

    from .analytics.ratings import AnalysisScope, read

    @app.get("/analysis")
    def analysis(request: Request):
        with db.connect() as c:
            return templates.TemplateResponse(
                request=request,
                name="analysis.html",
                context={"catalog": jsonable_encoder(catalog(c))},
            )

    @app.post("/ratings")
    def ratings(scope: AnalysisScope, page: int = Query(1, ge=1)):
        with db.connect() as c:
            return read(c, scope, page)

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

    def provenance(value):
        from feedback_lens.ingest.source import Source

        if not value:
            return None
        try:
            return Source.model_validate_json(value).model_dump(mode="json")
        except ValueError:
            raise ValueError(
                "来源声明无效：完整数据需可信时区、精确时间、连续覆盖且未经抽稀或清洗"
            ) from None

    @app.post("/imports/preview")
    def preview(file: bytes = File(), mapping: str = Form("{}"), source: str = Form("")):
        with db.connect() as conn:
            return prepare(conn, file, columns(mapping), provenance(source)).public()

    @app.post("/imports/{token}/confirm")
    def commit(
        request: Request,
        token: str,
        file: bytes = File(),
        mapping: str = Form("{}"),
        source: str = Form(""),
    ):
        if request.headers.get("X-Lens-Confirm") != "1":
            return JSONResponse({"detail": "请在本地工作台确认"}, status_code=403)
        return {
            "snapshot_id": confirm(db, file, columns(mapping), token, source=provenance(source))
        }

    return app
