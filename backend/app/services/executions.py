"""Command execution inside workspaces."""

import time
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import audit
from app.config import get_settings
from app.db import session_scope
from app.errors import AppError, Conflict
from app.models import Execution, Job, Workspace, utcnow
from app.runtime.base import ExecRequest, ExecResult, RuntimeBackendError
from app.runtime.paths import safe_relative_path
from app.runtime.registry import get_runtime, spec_for
from app.security.redaction import contains_secret, redact, redact_value
from app.services import workspaces
from app.services.jobs import check_lease, enqueue
from app.services.logs import LogWriter
from app.states import ErrorCategory, ExecutionStatus

E = ExecutionStatus


def cancel_probe(execution_id: uuid.UUID, interval: float = 1.0):
    """A cheap ``should_cancel`` callback that asks the database at most once per interval."""
    state = {"next": 0.0, "value": False}

    def probe() -> bool:
        now = time.monotonic()
        if not state["value"] and now >= state["next"]:
            state["next"] = now + interval
            with session_scope() as db:
                state["value"] = bool(db.scalar(select(Execution.cancel_requested).where(Execution.id == execution_id)))
        return bool(state["value"])

    return probe


def submit_command(
    db: Session,
    ws: Workspace,
    actor_id: uuid.UUID,
    argv: list[str],
    cwd: str = ".",
    timeout: int | None = None,
) -> Execution:
    settings = get_settings()
    if ws.status not in workspaces.USABLE:
        raise Conflict(f"The workspace is {ws.status}", code="workspace_not_ready")
    if timeout and timeout > settings.max_command_timeout:
        raise AppError(f"The timeout cannot exceed {settings.max_command_timeout} seconds", code="timeout_too_long")
    if contains_secret(" ".join(argv)):
        raise AppError("Commands are recorded and must not contain secrets", code="secret_rejected")
    execution = Execution(
        organization_id=ws.organization_id,
        kind="command",
        project_id=ws.project_id,
        workspace_id=ws.id,
        actor_id=actor_id,
        label=redact(" ".join(argv))[:300],
        argv=argv,
        cwd=safe_relative_path(cwd, allow_root=True),
        timeout_seconds=timeout or settings.default_command_timeout,
    )
    db.add(execution)
    db.flush()
    audit(db, "execution.command", org_id=ws.organization_id, actor_id=actor_id, target=execution, argv=argv)
    enqueue(db, "command.run", {"execution_id": execution.id}, priority=1)
    return execution


def run_command(job: Job) -> None:
    """Worker entry point for a command a person submitted."""
    execution_id = uuid.UUID(job.payload["execution_id"])
    with session_scope() as db:
        execution = db.get_one(Execution, execution_id, with_for_update=True)
        workspace_id = execution.workspace_id
        assert workspace_id
        if execution.status == E.RUNNING:
            # A previous worker died. The command may have had effects, so it is not run twice.
            finish(db, execution, E.UNKNOWN, message="The worker stopped before the result was known")
            workspaces.release_dead(db, workspace_id)
            return
        if execution.status != E.QUEUED:
            return
        if execution.cancel_requested:
            finish(db, execution, E.CANCELLED)
            return
        try:
            workspaces.acquire(db, workspace_id, job.lease_token)
        except RuntimeBackendError as exc:
            finish(db, execution, E.FAILED, ErrorCategory.INFRASTRUCTURE, str(exc))
            return
        execution.status = E.RUNNING
        execution.started_at = utcnow()
    result, _ = perform(execution_id)
    with session_scope() as db:
        check_lease(db, job)
        workspaces.release(db, workspace_id, job.lease_token, seconds=result.duration_ms / 1000)


def perform(execution_id: uuid.UUID) -> tuple[ExecResult, str]:
    """Run a RUNNING command execution and record its outcome. The caller holds the workspace."""
    with session_scope() as db:
        execution = db.get_one(Execution, execution_id)
        ws = db.get_one(Workspace, execution.workspace_id)
        runtime, spec = get_runtime(ws.runtime), spec_for(ws)
    writer = LogWriter(execution_id)
    try:
        result = runtime.execute(
            spec,
            ExecRequest(
                execution_id=execution_id,
                argv=execution.argv,
                cwd=execution.cwd,
                timeout_seconds=execution.timeout_seconds,
                on_output=writer.write,
                should_cancel=cancel_probe(execution_id),
            ),
        )
        category = {
            E.FAILED: ErrorCategory.TASK_FAILED,
            E.TIMED_OUT: ErrorCategory.TIMEOUT,
            E.CANCELLED: ErrorCategory.CANCELLED,
        }.get(result.status)
    except (RuntimeBackendError, AppError) as exc:
        result = ExecResult(E.FAILED, None, 0, message=str(exc))
        category = ErrorCategory.INFRASTRUCTURE
        writer.system(str(exc))
    writer.close()
    with session_scope() as db:
        execution = db.get_one(Execution, execution_id, with_for_update=True)
        execution.exit_code = result.exit_code
        execution.cpu_seconds = result.cpu_seconds
        execution.peak_memory_bytes = result.peak_memory_bytes
        finish(db, execution, result.status, category, result.message, duration_ms=result.duration_ms)
    return result, writer.tail


def finish(
    db: Session,
    execution: Execution,
    status: ExecutionStatus,
    category: ErrorCategory | None = None,
    message: str = "",
    duration_ms: int | None = None,
) -> None:
    execution.status = str(status)
    execution.error_category = str(category) if category else None
    execution.error_message = redact(message)[:1000]
    execution.finished_at = utcnow()
    execution.argv = redact_value(execution.argv)  # weaker patterns than the ones refused at submission
    if duration_ms is None and execution.started_at:
        duration_ms = int((execution.finished_at - execution.started_at).total_seconds() * 1000)
    execution.duration_ms = duration_ms
