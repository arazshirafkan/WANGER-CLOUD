"""Structured JSON logs with correlation IDs, and Prometheus metrics."""

import json
import logging
import sys
from contextvars import ContextVar
from datetime import UTC, datetime

from prometheus_client import Counter, Gauge, Histogram

from app.security.redaction import redact, redact_value

log_context: ContextVar[dict] = ContextVar("log_context", default={})  # noqa: B039 - never mutated

HTTP_REQUESTS = Counter("wanger_http_requests_total", "HTTP requests", ["method", "route", "status"])
HTTP_LATENCY = Histogram("wanger_http_request_seconds", "HTTP latency", ["method", "route"])
AGENT_EXECUTIONS = Counter("wanger_agent_executions_total", "Agent executions", ["provider", "outcome"])
AGENT_LATENCY = Histogram("wanger_agent_execution_seconds", "Agent response time", ["provider"])
QUOTA_FAILURES = Counter("wanger_agent_quota_failures_total", "Quota failures", ["provider"])
FAILOVERS = Counter("wanger_agent_failovers_total", "Agent handoffs", ["reason"])
RUNS = Counter("wanger_orchestration_runs_total", "Finished runs", ["status"])
RUN_SECONDS = Histogram("wanger_run_seconds", "Run duration", buckets=(1, 5, 15, 60, 300, 900, 3600, 14400, 86400))
WORKSPACE_START = Histogram("wanger_workspace_create_seconds", "Workspace creation time", ["runtime"])
WORKSPACE_FAILURES = Counter("wanger_workspace_failures_total", "Workspace failures", ["runtime"])
JOBS = Counter("wanger_jobs_total", "Background jobs", ["kind", "outcome"])
QUEUE_DEPTH = Gauge("wanger_job_queue_depth", "Jobs waiting or running")

_STANDARD = set(vars(logging.makeLogRecord({}))) | {"message", "asctime", "taskName"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        extra = {k: v for k, v in vars(record).items() if k not in _STANDARD}
        entry = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact(record.getMessage()),
            **log_context.get(),
            **redact_value(extra),
        }
        if record.exc_info:
            entry["exception"] = redact(self.formatException(record.exc_info))
        return json.dumps(entry, default=str)


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    # Uvicorn's access log would repeat every request without a correlation ID; httpx logs full URLs.
    logging.getLogger("uvicorn.access").disabled = True
    logging.getLogger("httpx").setLevel(logging.WARNING)


def bind(**values) -> None:
    log_context.set({**log_context.get(), **{k: str(v) for k, v in values.items() if v is not None}})
