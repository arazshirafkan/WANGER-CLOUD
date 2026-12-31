"""Background worker: ``python -m app.worker``. Run as many as needed; PostgreSQL coordinates them."""

import logging
import signal
import threading
import time
import uuid
from collections.abc import Callable
from datetime import timedelta

from prometheus_client import start_http_server
from sqlalchemy import delete, func, select

from app.config import get_settings
from app.db import session_scope
from app.models import (
    Artifact,
    AuthSession,
    Execution,
    ExecutionLog,
    Job,
    RuntimeHealth,
    WebhookDelivery,
    utcnow,
)
from app.observability import JOBS, QUEUE_DEPTH, bind, configure_logging, log_context
from app.runtime.base import RuntimeBackendError
from app.runtime.registry import runtimes
from app.security.redaction import redact
from app.services import executions, jobs, orchestrator, workspaces
from app.services.executions import finish
from app.services.jobs import MAX_JOB_ATTEMPTS, Defer, LeaseLost
from app.states import ErrorCategory, ExecutionStatus

log = logging.getLogger("wanger.worker")

HANDLERS: dict[str, Callable[[Job], None]] = {
    "workspace.create": workspaces.run_create,
    "workspace.stop": workspaces.run_stop,
    "workspace.delete": workspaces.run_delete,
    "command.run": executions.run_command,
    "step.run": orchestrator.run_step,
}


class Worker:
    def __init__(self) -> None:
        self.stopping = threading.Event()
        self._active: dict[uuid.UUID, uuid.UUID] = {}
        self._guard = threading.Lock()

    def run_one(self, *, ignore_schedule: bool = False) -> bool:
        """Claim and process a single job. Returns False when the queue has nothing due."""
        with session_scope() as db:
            job = jobs.claim(db, ignore_schedule=ignore_schedule)
        if not job:
            return False
        assert job.lease_token
        token = log_context.set({})
        bind(job_id=job.id, job_kind=job.kind, correlation_id=job.correlation_id or job.id, **job.payload)
        with self._guard:
            self._active[job.id] = job.lease_token
        outcome = "ok"
        try:
            HANDLERS[job.kind](job)
            self._settle(job, status="DONE")
        except Defer as exc:
            outcome = "deferred"
            self._settle(job, status="QUEUED", delay=exc.seconds, count=False)
        except LeaseLost:
            outcome = "lease_lost"
            log.warning("lease lost, result discarded")
        except Exception as exc:
            outcome = "error"
            log.exception("job failed")
            self._crashed(job, exc)
        finally:
            with self._guard:
                self._active.pop(job.id, None)
            JOBS.labels(job.kind, outcome).inc()
            log_context.reset(token)
        return True

    def _settle(self, job: Job, *, status: str, delay: float = 0, count: bool = True, error: str = "") -> None:
        with session_scope() as db:
            row = db.get(Job, job.id, with_for_update=True)
            if not row or row.lease_token != job.lease_token:
                return
            row.status = status
            row.lease_until = row.lease_token = None
            row.last_error = redact(error)[:1000]
            if not count:
                row.attempts -= 1
            if status == "QUEUED":
                row.run_at = utcnow() + timedelta(seconds=delay)
            else:
                row.finished_at = utcnow()

    def _crashed(self, job: Job, exc: Exception) -> None:
        if job.attempts < MAX_JOB_ATTEMPTS:
            return self._settle(job, status="QUEUED", delay=orchestrator.backoff(job.attempts - 1), error=str(exc))
        try:
            if job.kind == "step.run":
                orchestrator.abandon_step(job)
            elif job.kind == "command.run":
                with session_scope() as db:
                    execution = db.get_one(Execution, uuid.UUID(job.payload["execution_id"]))
                    finish(db, execution, ExecutionStatus.UNKNOWN, ErrorCategory.INFRASTRUCTURE, "Internal error")
            else:
                workspaces._fail(job, uuid.UUID(job.payload["workspace_id"]), "An internal error occurred")
        except Exception:
            log.exception("could not record the final failure of a job")
        self._settle(job, status="FAILED", error=str(exc))

    def maintain(self) -> None:
        """Periodic housekeeping. Each part is independent, so one failure does not stop the others."""
        for part in (report_health, self._idle, orchestrator_wake, self._orphans, purge):
            try:
                part()
            except RuntimeBackendError as exc:
                log.warning("maintenance skipped: %s", exc)
            except Exception:
                log.exception("maintenance failed")

    @staticmethod
    def _idle() -> None:
        with session_scope() as db:
            workspaces.maintain(db)
            QUEUE_DEPTH.set(db.scalar(select(func.count()).where(Job.status.in_(["QUEUED", "RUNNING"]))) or 0)

    @staticmethod
    def _orphans() -> None:
        for runtime in runtimes().values():
            if runtime.capabilities().status == "available" and (removed := runtime.cleanup_orphans()):
                log.warning("removed orphaned executions", extra={"count": removed})

    def _heartbeat(self) -> None:
        interval = get_settings().job_lease_seconds / 3
        while not self.stopping.wait(interval) or self._active:
            with self._guard:
                tokens = list(self._active.values())
            try:
                with session_scope() as db:
                    jobs.renew(db, tokens)
            except Exception:
                log.exception("heartbeat failed")
            if self.stopping.is_set():
                time.sleep(1)

    def _loop(self) -> None:
        while not self.stopping.is_set():
            try:
                if not self.run_one():
                    self.stopping.wait(0.5)
            except Exception:
                log.exception("worker loop error")
                self.stopping.wait(5)

    def run_forever(self) -> None:
        threads = [threading.Thread(target=self._loop) for _ in range(get_settings().worker_concurrency)]
        heartbeat = threading.Thread(target=self._heartbeat)
        for thread in (*threads, heartbeat):
            thread.start()
        log.info("worker started", extra={"concurrency": len(threads)})
        while True:
            self.maintain()
            if self.stopping.wait(15):
                break
        for thread in (*threads, heartbeat):
            thread.join()
        log.info("worker stopped")


def report_health() -> None:
    results = [(name, *r.health()) for name, r in runtimes().items() if r.capabilities().status == "available"]
    with session_scope() as db:
        for name, healthy, message in results:
            db.merge(RuntimeHealth(runtime=name, healthy=healthy, message=redact(message)[:500], checked_at=utcnow()))


def orchestrator_wake() -> None:
    with session_scope() as db:
        orchestrator.wake_waiting(db)


def purge() -> None:
    """Apply retention. Task history and audit records are kept; logs, patches and jobs are not."""
    cutoff = utcnow() - timedelta(days=get_settings().log_retention_days)
    with session_scope() as db:
        db.execute(delete(ExecutionLog).where(ExecutionLog.created_at < cutoff))
        db.execute(delete(Artifact).where(Artifact.created_at < cutoff))
        db.execute(delete(Job).where(Job.finished_at < cutoff))
        db.execute(delete(WebhookDelivery).where(WebhookDelivery.created_at < cutoff))
        db.execute(delete(AuthSession).where(AuthSession.expires_at < utcnow()))


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    if settings.worker_metrics_port:
        start_http_server(settings.worker_metrics_port)
    worker = Worker()
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: worker.stopping.set())
    worker.run_forever()


if __name__ == "__main__":
    main()
