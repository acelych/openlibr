"""FastAPI application, static frontend hosting and the ``libview`` entry point."""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping
import logging
import os
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__
from .admin import (
    AgentChecksService,
    AgentSettingsService,
    OpenLibrAdminService,
)
from .layout import LayoutService
from .monitor import ApiError, MonitorService
from .runs import defaultConfigPath


_WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_MAX_BODY_BYTES = 1_000_000
_MAX_LAYOUT_TAGS = 2000
_MAX_LAYOUT_GROUPS = 20000
_MAX_LAYOUT_GROUP_TAGS = 2000
_MAX_LAYOUT_GROUP_COUNT = 1_000_000


def _defaultFrontendDist() -> Path:
    return Path(__file__).resolve().parents[2] / "frontend" / "dist"


def _page(offset: int, limit: int, default: int = 30) -> tuple[int, int]:
    if offset < 0:
        raise ApiError(400, "offset must be zero or greater")
    if limit < 1:
        limit = default
    return offset, min(limit, 100)


def _errorResponse(status_code: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"error": message})


def _originProblem(request: Request) -> str | None:
    fetchSite = request.headers.get("sec-fetch-site")
    if fetchSite is not None and fetchSite.lower() not in {"same-origin", "none"}:
        return "Cross-origin write request rejected"
    origin = request.headers.get("origin")
    if origin is None:
        return None
    try:
        parts = urlsplit(origin)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            return "Write request origin is not allowed"
        host = request.headers.get("host", "")
        target = urlsplit(f"//{host}")
        if not target.hostname or parts.hostname.lower() != target.hostname.lower():
            return "Cross-origin write request rejected"
        if parts.scheme != request.url.scheme:
            return "Cross-origin write request rejected"
        requestDefaultPort = 443 if request.url.scheme == "https" else 80
        originPort = parts.port if parts.port is not None else requestDefaultPort
        requestPort = target.port if target.port is not None else requestDefaultPort
    except ValueError:
        return "Write request origin is not allowed"
    if originPort != requestPort:
        return "Cross-origin write request rejected"
    return None


async def _jsonBody(request: Request) -> dict:
    contentType = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if contentType != "application/json":
        raise ApiError(415, "Write requests require application/json")
    payload = await request.body()
    if len(payload) > _MAX_BODY_BYTES:
        raise ApiError(413, "Request body is too large")
    try:
        value = json.loads(payload, parse_constant=_invalidConstant)
    except (ValueError, TypeError, UnicodeError):
        raise ApiError(400, "Request body is not valid JSON") from None
    if not isinstance(value, dict):
        raise ApiError(400, "Request body must be a JSON object")
    return value


def _invalidConstant(token: str):
    raise ValueError(f"non-JSON numeric constant: {token}")


def create_app(
    config_path: str | Path | None = None,
    frontend_dist: str | Path | None = None,
    *, implementations: Mapping[str, type] | None = None,
    environment: Mapping[str, str] | None = None,
) -> FastAPI:
    environment = dict(os.environ) if environment is None else environment
    app = FastAPI(title="LibView", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    monitor = MonitorService(config_path, implementations=implementations)
    openLibrConfigPath = (
        defaultConfigPath() if config_path is None
        else Path(config_path).expanduser().resolve()
    )
    agentAdmin = AgentSettingsService(
        openLibrConfigPath=openLibrConfigPath,
        implementations=implementations,
        environment=environment,
    )
    agentChecks = AgentChecksService(agentAdmin)
    admin = OpenLibrAdminService(monitor, agentAdmin)
    app.state.monitor = monitor
    app.state.admin = admin
    app.state.agentAdmin = agentAdmin
    app.state.agentChecks = agentChecks
    app.state.frontendDist = Path(frontend_dist).expanduser().resolve() if frontend_dist is not None else _defaultFrontendDist()
    app.state.layout = LayoutService()

    @app.middleware("http")
    async def guardWrites(request: Request, callNext):
        if request.method in _WRITE_METHODS:
            problem = _originProblem(request)
            if problem is not None:
                return _errorResponse(403, problem)
        return await callNext(request)

    @app.exception_handler(ApiError)
    def handleApiError(request: Request, error: ApiError):
        return _errorResponse(error.status_code, error.message)

    @app.exception_handler(RequestValidationError)
    def handleValidationError(request: Request, error: RequestValidationError):
        return _errorResponse(422, "Invalid request parameters")

    @app.exception_handler(StarletteHTTPException)
    def handleHttpError(request: Request, error: StarletteHTTPException):
        return _errorResponse(error.status_code, str(error.detail))

    @app.exception_handler(Exception)
    def handleUnexpectedError(request: Request, error: Exception):
        logging.getLogger("libview").exception("Unhandled LibView request failure")
        return _errorResponse(500, "Internal error while reading local resources")

    @app.get("/api/overview")
    def overview():
        return monitor.observe()

    @app.get("/api/runs")
    def runs(offset: int = 0, limit: int = 30):
        offset, limit = _page(offset, limit)
        return monitor.listRuns(offset, limit)

    @app.get("/api/runs/{runId}")
    def runDetail(runId: str):
        return monitor.readRun(runId)

    @app.get("/api/changes")
    def changes(
        snapshot: str,
        basis: str = "iteration",
        kind: str | None = None,
        offset: int = 0,
        limit: int = 30,
    ):
        offset, limit = _page(offset, limit)
        return monitor.readChanges(snapshot, basis, kind, offset, limit)

    @app.get("/api/graph")
    def graph(
        snapshot: str | None = None,
        version: str | None = None,
        focus: str | None = None,
        offset: int = 0,
        limit: int = 100,
    ):
        offset, limit = _page(offset, limit, default=100)
        return monitor.readGraph(snapshot, version, focus, offset, limit)

    @app.get("/api/resources/{resourceId}")
    def resource(
        resourceId: str,
        snapshot: str | None = None,
        version: str | None = None,
    ):
        return monitor.readResource(resourceId, snapshot, version)

    @app.get("/api/history")
    def history(offset: int = 0, limit: int = 30):
        offset, limit = _page(offset, limit)
        return monitor.readHistory(offset, limit)

    @app.get("/api/commits/{hash}")
    def commit(hash: str):
        return monitor.readCommit(hash)

    @app.get("/api/network")
    def network():
        return monitor.readNetwork()

    @app.get("/api/admin/settings")
    def adminSettings():
        return admin.settings()

    @app.put("/api/admin/settings")
    async def adminUpdateSettings(request: Request):
        body = await _jsonBody(request)
        return await run_in_threadpool(admin.updateSettings, body)

    @app.post("/api/admin/config")
    async def adminCreateConfig(request: Request):
        body = await _jsonBody(request)
        return await run_in_threadpool(admin.createConfig, body)

    @app.get("/api/admin/checks")
    def adminChecks():
        return admin.checks()

    @app.get("/api/admin/agent/checks")
    def adminAgentChecks():
        return agentChecks.view()

    @app.get("/api/admin/models")
    def adminModels(refresh: bool = False):
        return agentAdmin.models(refresh=refresh)

    @app.post("/api/admin/agent/models/refresh")
    async def adminAgentRefreshModels():
        return await run_in_threadpool(agentAdmin.refreshModels)

    @app.get("/api/admin/agent")
    def adminAgentSettings():
        return agentAdmin.view()

    @app.post("/api/admin/agent")
    async def adminCreateAgentSettings(request: Request):
        body = await _jsonBody(request)
        return await run_in_threadpool(agentAdmin.create, body)

    @app.put("/api/admin/agent")
    async def adminUpdateAgentSettings(request: Request):
        body = await _jsonBody(request)
        return await run_in_threadpool(agentAdmin.update, body)

    @app.get("/api/admin/agent/contexts")
    def adminAgentContexts():
        return {"contexts": agentAdmin.contexts()}

    @app.post("/api/layout")
    async def graphLayout(request: Request):
        body = await _jsonBody(request)
        tags = body.get("tags")
        groups = body.get("groups")
        if not isinstance(tags, list) or not isinstance(groups, list):
            raise ApiError(400, "Layout requires tags and groups arrays")
        if len(tags) > _MAX_LAYOUT_TAGS or len(groups) > _MAX_LAYOUT_GROUPS:
            raise ApiError(413, "Layout graph is too large")
        tagIds: set[str] = set()
        for tag in tags:
            if (
                not isinstance(tag, dict)
                or not isinstance(tag.get("id"), str)
                or not isinstance(tag.get("title"), str)
            ):
                raise ApiError(400, "Layout tag is invalid")
            tagId = tag["id"]
            if tagId in tagIds:
                raise ApiError(400, "Layout tag ids must be unique")
            tagIds.add(tagId)
        for group in groups:
            if not isinstance(group, dict):
                raise ApiError(400, "Layout group is invalid")
            groupTagIds = group.get("tagIds")
            count = group.get("count")
            if (
                not isinstance(groupTagIds, list)
                or not groupTagIds
                or not isinstance(count, int)
                or isinstance(count, bool)
                or count < 1
            ):
                raise ApiError(400, "Layout group is invalid")
            if len(groupTagIds) > _MAX_LAYOUT_GROUP_TAGS:
                raise ApiError(413, "Layout group is too large")
            seen: set[str] = set()
            for tagId in groupTagIds:
                if not isinstance(tagId, str):
                    raise ApiError(400, "Layout group tag id is invalid")
                if tagId in seen:
                    raise ApiError(400, "Layout group tag ids must be unique")
                if tagId not in tagIds:
                    raise ApiError(400, "Layout group references an unknown tag")
                seen.add(tagId)
            if count > _MAX_LAYOUT_GROUP_COUNT:
                raise ApiError(413, "Layout group count is too large")
        return {
            "positions": await run_in_threadpool(
                app.state.layout.positions, tags, groups
            )
        }

    @app.post("/api/admin/library/initialize")
    async def adminInitializeLibrary(request: Request):
        body = await _jsonBody(request)
        return await run_in_threadpool(admin.initializeLibrary, body)

    @app.post("/api/admin/library/reset")
    async def adminResetLibrary(request: Request):
        body = await _jsonBody(request)
        return await run_in_threadpool(admin.resetLibrary, body)

    @app.get("/{path:path}")
    def staticFiles(path: str):
        if path == "api" or path.startswith("api/"):
            raise ApiError(404, "API route not found")
        dist: Path = app.state.frontendDist
        if not dist.is_dir():
            raise ApiError(404, "Frontend build is not installed")
        candidate = (dist / path).resolve() if path else (dist / "index.html").resolve()
        if not candidate.is_relative_to(dist):
            raise ApiError(404, "Static path is invalid")
        noStore = {"Cache-Control": "no-store"}
        immutable = {"Cache-Control": "public, max-age=31536000, immutable"}
        if candidate.is_file():
            if candidate.name == "index.html":
                return FileResponse(candidate, headers=noStore)
            if path.startswith("assets/"):
                return FileResponse(candidate, headers=immutable)
            return FileResponse(candidate)
        if Path(path).suffix:
            raise ApiError(404, "Static file not found")
        index = (dist / "index.html").resolve()
        if index.is_file():
            return FileResponse(index, headers=noStore)
        raise ApiError(404, "Frontend build is not installed")

    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="libview")
    parser.add_argument("--config", default=None, help="Path to an existing OpenLibr config.json")
    parser.add_argument(
        "--host", default="127.0.0.1",
        help="Bind address (default: 127.0.0.1, loopback only)",
    )
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--frontend-dist", default=None, help="Path to the built frontend directory")
    options = parser.parse_args(argv)
    try:
        import uvicorn
    except ImportError:
        logging.basicConfig(level=logging.ERROR)
        logging.error("uvicorn is not installed")
        return 1
    application = create_app(
        options.config, options.frontend_dist,
        environment=dict(os.environ),
    )
    uvicorn.run(application, host=options.host, port=options.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
