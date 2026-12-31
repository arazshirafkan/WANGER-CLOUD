import hmac
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import func, select, text
from starlette.exceptions import HTTPException

from app.api import identity, platform, projects, work
from app.api.ratelimit import client_ip, limiter
from app.config import get_settings
from app.db import session_scope
from app.errors import AppError
from app.models import Job
from app.observability import HTTP_LATENCY, HTTP_REQUESTS, QUEUE_DEPTH, configure_logging, log_context
from app.services.templates import sync_templates

log = logging.getLogger("wanger.api")


def _error(status: int, code: str, message: str, details=None) -> JSONResponse:
    request_id = log_context.get().get("request_id", "")
    body = {"error": {"code": code, "message": message, "details": details or {}, "request_id": request_id}}
    return JSONResponse(body, status_code=status)


@asynccontextmanager
async def _lifespan(_: FastAPI):
    with session_scope() as db:
        sync_templates(db)
    yield


class BodyLimit:
    """Counts real bytes, because a chunked request carries no Content-Length to trust."""

    def __init__(self, app, limit: int):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        chunks, size, more = [], 0, True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunks.append(message.get("body", b""))
            size += len(chunks[-1])
            more = message.get("more_body", False)
            if size > self.limit:
                response = _error(413, "request_too_large", "The request is too large")
                return await response(scope, receive, send)
        body, sent = b"".join(chunks), False

        async def replay():
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, replay, send)


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    production = settings.environment == "production"
    app = FastAPI(
        title="Wanger Cloud API",
        version="1",
        lifespan=_lifespan,
        openapi_url=None if production else "/api/v1/openapi.json",
        docs_url=None if production else "/api/docs",
        redoc_url=None,
    )
    for module in (identity, projects, work, platform):
        app.include_router(module.router, prefix="/api/v1")

    @app.exception_handler(AppError)
    def on_app_error(_: Request, exc: AppError):
        return _error(exc.status, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    def on_validation(_: Request, exc: RequestValidationError):
        # Field names and reasons only: echoing the input could put a password into a log.
        fields = [{"field": ".".join(map(str, e["loc"][1:])), "reason": e["msg"]} for e in exc.errors()]
        return _error(422, "validation_failed", "Some fields are not valid", {"fields": fields})

    @app.exception_handler(HTTPException)
    def on_http(_: Request, exc: HTTPException):
        return _error(exc.status_code, "http_error", str(exc.detail))

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        return {"status": "ok"}

    @app.get("/readyz", include_in_schema=False)
    def readyz():
        try:
            with session_scope() as db:
                db.execute(text("SELECT 1 FROM workspace_templates LIMIT 1"))
        except Exception:
            log.exception("readiness check failed")
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return {"status": "ready"}

    @app.get("/metrics", include_in_schema=False)
    def metrics(request: Request):
        expected = settings.metrics_token.get_secret_value()
        given = request.headers.get("authorization", "")
        if not expected or not hmac.compare_digest(given.encode(), f"Bearer {expected}".encode()):
            return _error(404, "not_found", "Not found")
        with session_scope() as db:
            QUEUE_DEPTH.set(db.scalar(select(func.count()).where(Job.status.in_(["QUEUED", "RUNNING"]))) or 0)
        return PlainTextResponse(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.middleware("http")
    async def observe(request: Request, call_next):
        incoming = request.headers.get("x-correlation-id", "")
        correlation = incoming if re.fullmatch(r"[\w-]{8,64}", incoming) else uuid.uuid4().hex
        request_id = uuid.uuid4().hex
        token = log_context.set({"request_id": request_id, "correlation_id": correlation})
        started = time.monotonic()
        status = 500
        try:
            try:
                if request.url.path.startswith("/api/"):
                    limiter.hit(f"ip:{client_ip(request)}", settings.rate_limit_per_minute)
                response = await call_next(request)
            except AppError as exc:
                response = _error(exc.status, exc.code, exc.message)
            except Exception:
                log.exception("unhandled error")
                response = _error(500, "internal_error", "Something went wrong on our side")
            status = response.status_code
            response.headers["X-Request-ID"] = request_id
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["Cache-Control"] = "no-store"
            return response
        finally:
            route = getattr(request.scope.get("route"), "path", "unmatched")
            elapsed = time.monotonic() - started
            HTTP_REQUESTS.labels(request.method, route, status).inc()
            HTTP_LATENCY.labels(request.method, route).observe(elapsed)
            if route not in ("/healthz", "/readyz", "/metrics"):
                log.info(
                    "request",
                    extra={
                        "method": request.method,
                        "route": route,
                        "status": status,
                        "ms": round(elapsed * 1000),
                    },
                )
            log_context.reset(token)

    app.add_middleware(BodyLimit, limit=settings.max_request_bytes)
    if settings.allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.allowed_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["content-type", "x-wanger-client", "x-organization-id", "idempotency-key"],
        )
    return app
