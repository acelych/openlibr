"""FastAPI application, static frontend hosting and the ``libview`` entry point."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__
from .monitor import ApiError, MonitorService


def _defaultFrontendDist() -> Path:
    return Path(__file__).resolve().parents[2] / "frontend" / "dist"


def _page(offset: int, limit: int, default: int = 30) -> tuple[int, int]:
    if offset < 0:
        raise ApiError(400, "offset must be zero or greater")
    if limit < 1:
        limit = default
    return offset, min(limit, 100)


def _errorResponse(statusCode: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=statusCode, content={"error": message})


def create_app(config_path: str | Path | None = None, frontend_dist: str | Path | None = None) -> FastAPI:
    app = FastAPI(title="LibView", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    monitor = MonitorService(config_path)
    app.state.monitor = monitor
    app.state.frontendDist = Path(frontend_dist).expanduser().resolve() if frontend_dist is not None else _defaultFrontendDist()

    @app.exception_handler(ApiError)
    def handleApiError(request: Request, error: ApiError):
        return _errorResponse(error.statusCode, error.message)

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
        if candidate.is_file():
            return FileResponse(candidate)
        if Path(path).suffix:
            raise ApiError(404, "Static file not found")
        index = (dist / "index.html").resolve()
        if index.is_file():
            return FileResponse(index)
        raise ApiError(404, "Frontend build is not installed")

    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="libview")
    parser.add_argument("--config", default=None, help="Path to an existing OpenLibr config.json")
    parser.add_argument("--host", default="0.0.0.0", help="Bind address (default: all IPv4 interfaces)")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--frontend-dist", default=None, help="Path to the built frontend directory")
    options = parser.parse_args(argv)
    try:
        import uvicorn
    except ImportError:
        logging.basicConfig(level=logging.ERROR)
        logging.error("uvicorn is not installed")
        return 1
    application = create_app(options.config, options.frontend_dist)
    uvicorn.run(application, host=options.host, port=options.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
