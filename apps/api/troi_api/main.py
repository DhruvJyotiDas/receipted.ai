"""FastAPI application factory."""

from __future__ import annotations

import math
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from troi_core.config import Settings, get_settings
from troi_core.ids import new_id
from troi_core.logging import configure_logging, log, request_id
from troi_core.services.common import ServiceError

SCHEMA_VERSION = "2026-12-01"
API_VERSION = "1.0.0"


def _error(status: int, code: str, message: str, detail=None) -> JSONResponse:  # noqa: ANN001
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message, "detail": detail,
                                                              "request_id": request_id.get()}})


class RateLimiter:
    """In-process sliding-window limiter per credential/IP (single-node; use a shared store when scaling out)."""

    def __init__(self, per_minute: int):
        self.per_minute = per_minute
        self.hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        q = self.hits[key]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= self.per_minute:
            return False
        q.append(now)
        return True

    def retry_after(self, key: str) -> int:
        """Whole seconds until the oldest hit in the window expires (at least 1)."""
        q = self.hits.get(key)
        if not q:
            return 1
        return max(1, math.ceil(60 - (time.monotonic() - q[0])))


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging()
    app = FastAPI(
        title="Transaction ROI API", version=API_VERSION,
        description=("Evidence-traced outcomes and unit economics for human, AI and mixed workflows. Amounts are decimal "
                     "strings. Every response carries `X-Request-ID` and `X-Schema-Version`."),
        openapi_url="/v1/openapi.json", docs_url="/v1/docs", redoc_url=None,
    )
    app.state.settings = settings
    limiter = RateLimiter(settings.rate_limit_per_minute)

    app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_origins, allow_credentials=True,
                       allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                       allow_headers=["content-type", "x-csrf-token", "x-workspace", "authorization", "idempotency-key",
                                      "if-match"], expose_headers=["x-request-id", "x-schema-version", "retry-after"])

    @app.middleware("http")
    async def envelope(request: Request, call_next):  # noqa: ANN001, ANN202
        rid = request.headers.get("x-request-id") or new_id("req")
        token = request_id.set(rid[:60])
        started = time.perf_counter()
        try:
            length = int(request.headers.get("content-length") or 0)
            if length > settings.max_upload_bytes:
                return _error(413, "payload_too_large", f"request body exceeds {settings.max_upload_bytes} bytes")
            if request.url.path.startswith("/v1/"):
                ident = request.headers.get("authorization", "")[:20] or request.cookies.get("troi_session", "")[:12] \
                    or (request.client.host if request.client else "anon")
                if not limiter.allow(ident):
                    limited = _error(429, "rate_limited", "too many requests; retry later")
                    limited.headers["Retry-After"] = str(limiter.retry_after(ident))
                    return limited
            response: Response = await call_next(request)
        finally:
            request_id.reset(token)
        response.headers["X-Request-ID"] = rid[:60]
        response.headers["X-Schema-Version"] = SCHEMA_VERSION
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data:; style-src 'self' "
                                                       "'unsafe-inline'; script-src 'self'; connect-src 'self'; "
                                                       "frame-ancestors 'none'")
        if request.url.path.startswith("/v1/"):
            response.headers["Cache-Control"] = "no-store"
            log("http", method=request.method, path=request.url.path, status=response.status_code,
                ms=round((time.perf_counter() - started) * 1000, 1), request_id=rid[:60])
        return response

    @app.exception_handler(ServiceError)
    async def service_error(_: Request, exc: ServiceError) -> JSONResponse:
        return _error(exc.status, exc.code, exc.message, exc.detail)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        detail = [{"loc": list(e.get("loc", [])), "message": e.get("msg"), "type": e.get("type")} for e in exc.errors()]
        return _error(422, "validation_error", "request failed validation", detail)

    from .routers import ROUTERS

    for router in ROUTERS:
        app.include_router(router)

    dist = Path(settings.web_dist)
    if dist.exists():
        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str) -> Response:
            if path.startswith("v1/"):
                return _error(404, "not_found", "unknown API route")
            target = (dist / path).resolve()
            if path and target.is_file() and dist.resolve() in target.parents:
                return FileResponse(target)
            # index.html names the hashed bundle, so it must never be served stale after a rebuild.
            return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})
    return app


def app_factory() -> FastAPI:
    return create_app()
