"""Workspace lifecycle. State is persisted before any runtime call, so a crash never hides work."""

import time
import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit import audit
from app.config import get_settings
from app.db import session_scope
from app.errors import AppError, Conflict, LimitExceeded, NotFound
from app.github import gitops
from app.github.base import GitHubError, validate_branch
from app.models import Execution, Job, Project, Task, Workspace, WorkspaceEvent, WorkspaceTemplate, utcnow
from app.observability import WORKSPACE_FAILURES, WORKSPACE_START
from app.runtime.base import RuntimeBackendError
from app.runtime.registry import get_runtime, spec_for
from app.security.redaction import contains_secret, redact
from app.services.jobs import Defer, check_lease, enqueue
from app.services.repositories import client_for
from app.states import ACTIVE_TASK, ExecutionStatus, WorkspaceStatus, transition

W = WorkspaceStatus
USABLE = (W.READY, W.IDLE, W.RUNNING)


def event(db: Session, ws: Workspace, kind: str, message: str = "", actor_id: uuid.UUID | None = None) -> None:
    db.add(
        WorkspaceEvent(
            organization_id=ws.organization_id,
            workspace_id=ws.id,
            kind=kind,
            message=redact(message),
            actor_id=actor_id,
        )
    )


def lock(db: Session, workspace_id: uuid.UUID) -> Workspace:
    ws = db.scalars(
        select(Workspace)
        .where(Workspace.id == workspace_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    if not ws or ws.deleted_at:
        raise NotFound("Workspace not found")
    return ws


def create(
    db: Session,
    project: Project,
    actor_id: uuid.UUID,
    *,
    name: str,
    template_slug: str,
    runtime: str,
    branch: str | None = None,
    cpu_limit: float | None = None,
    memory_limit_mb: int | None = None,
    network_enabled: bool = False,
    environment: dict[str, str] | None = None,
) -> Workspace:
    settings = get_settings()
    get_runtime(runtime)
    if not project.repository_id:
        raise AppError("Connect a repository to the project first", code="repository_required")
    if network_enabled and not settings.allow_workspace_egress:
        raise AppError("Outbound network is turned off for this deployment", code="egress_disabled")
    environment = environment or {}
    if any(contains_secret(v) for v in environment.values()):
        raise AppError("Workspace variables are not encrypted and cannot hold secrets", code="secret_rejected")
    template = db.scalar(
        select(WorkspaceTemplate).where(WorkspaceTemplate.slug == template_slug, WorkspaceTemplate.active)
    )
    if not template:
        raise NotFound("Template not found")
    # Serialise creation per organization so two requests cannot both pass the limit check.
    db.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"ws:{project.organization_id}"))))
    count = db.scalar(
        select(func.count()).where(Workspace.organization_id == project.organization_id, Workspace.deleted_at.is_(None))
    )
    if (count or 0) >= settings.max_workspaces_per_org:
        raise LimitExceeded(f"The limit of {settings.max_workspaces_per_org} workspaces is reached")
    resources = template.spec["resources"]
    ws = Workspace(
        organization_id=project.organization_id,
        project_id=project.id,
        owner_id=actor_id,
        template=template,
        repository_id=project.repository_id,
        name=name,
        branch=validate_branch(branch or project.branch),
        runtime=runtime,
        cpu_limit=cpu_limit or resources["cpu"],
        memory_limit_mb=memory_limit_mb or resources["memory_mb"],
        pids_limit=resources["pids"],
        network_enabled=network_enabled,
        environment=environment,
    )
    db.add(ws)
    db.flush()
    event(db, ws, "created", actor_id=actor_id)
    audit(db, "workspace.create", org_id=ws.organization_id, actor_id=actor_id, target=ws, runtime=runtime)
    enqueue(db, "workspace.create", {"workspace_id": ws.id}, priority=1)
    return ws


def _refuse_if_in_use(db: Session, ws: Workspace) -> None:
    active = db.scalar(select(Task.id).where(Task.workspace_id == ws.id, Task.status.in_(ACTIVE_TASK)).limit(1))
    if active:
        raise Conflict("A task is using this workspace. Cancel it first.", code="workspace_in_use")


def request_stop(db: Session, ws: Workspace, actor_id: uuid.UUID | None, *, restart: bool = False) -> None:
    ws = lock(db, ws.id)
    _refuse_if_in_use(db, ws)
    transition(ws, W.STOPPING)
    event(db, ws, "restarting" if restart else "stopping", actor_id=actor_id)
    audit(
        db,
        "workspace.restart" if restart else "workspace.stop",
        org_id=ws.organization_id,
        actor_id=actor_id,
        target=ws,
    )
    enqueue(db, "workspace.stop", {"workspace_id": ws.id, "restart": restart}, priority=1)


def start(db: Session, ws: Workspace, actor_id: uuid.UUID) -> None:
    ws = lock(db, ws.id)
    get_runtime(ws.runtime)
    if ws.status != W.STOPPED:
        raise Conflict(f"Cannot start a workspace that is {ws.status}", code="invalid_transition")
    transition(ws, W.READY)
    ws.status_message = ""
    ws.last_activity_at = utcnow()
    event(db, ws, "started", actor_id=actor_id)
    audit(db, "workspace.start", org_id=ws.organization_id, actor_id=actor_id, target=ws)


def request_delete(db: Session, ws: Workspace, actor_id: uuid.UUID) -> None:
    ws = lock(db, ws.id)
    _refuse_if_in_use(db, ws)
    transition(ws, W.DELETING)
    event(db, ws, "deleting", actor_id=actor_id)
    audit(db, "workspace.delete", org_id=ws.organization_id, actor_id=actor_id, target=ws)
    enqueue(db, "workspace.delete", {"workspace_id": ws.id}, priority=1)


# --- Worker side ----------------------------------------------------------------------------------


def _fail(job: Job, workspace_id: uuid.UUID, message: str) -> None:
    with session_scope() as db:
        check_lease(db, job)
        ws = lock(db, workspace_id)
        transition(ws, W.FAILED)
        ws.status_message = redact(message)[:500]
        event(db, ws, "failed", message)
        WORKSPACE_FAILURES.labels(ws.runtime).inc()


def run_create(job: Job) -> None:
    workspace_id = uuid.UUID(job.payload["workspace_id"])
    started = time.monotonic()
    with session_scope() as db:
        ws = lock(db, workspace_id)
        if ws.status != W.CREATING:
            return
        runtime, spec, branch = get_runtime(ws.runtime), spec_for(ws), ws.branch
        assert ws.repository
        url, token = client_for(db, ws.repository.connection).remote(ws.repository.full_name)
    try:
        commit, tree = gitops.snapshot(url, branch, token)
        if len(tree) > get_settings().max_archive_bytes:
            raise RuntimeBackendError("The repository is larger than the workspace limit")
        runtime.create(spec, tree)
    except (RuntimeBackendError, GitHubError) as exc:
        return _fail(job, workspace_id, str(exc))
    with session_scope() as db:
        check_lease(db, job)
        ws = lock(db, workspace_id)
        transition(ws, W.READY)
        ws.base_commit = commit
        ws.disk_bytes = len(tree)
        ws.last_activity_at = utcnow()
        event(db, ws, "ready", f"Checked out {branch} at {commit[:12]}")
        WORKSPACE_START.labels(ws.runtime).observe(time.monotonic() - started)


def run_stop(job: Job) -> None:
    workspace_id = uuid.UUID(job.payload["workspace_id"])
    with session_scope() as db:
        ws = lock(db, workspace_id)
        if ws.status != W.STOPPING:
            return
        runtime, spec = get_runtime(ws.runtime), spec_for(ws)
    try:
        runtime.halt(spec)
    except RuntimeBackendError as exc:
        return _fail(job, workspace_id, str(exc))
    with session_scope() as db:
        check_lease(db, job)
        ws = lock(db, workspace_id)
        transition(ws, W.STOPPED)
        event(db, ws, "stopped")
        if job.payload.get("restart") == "True":
            transition(ws, W.READY)
            ws.last_activity_at = utcnow()
            event(db, ws, "started")


def run_delete(job: Job) -> None:
    workspace_id = uuid.UUID(job.payload["workspace_id"])
    with session_scope() as db:
        ws = lock(db, workspace_id)
        if ws.status != W.DELETING:
            return
        runtime, spec = get_runtime(ws.runtime), spec_for(ws)
    try:
        runtime.delete(spec)
    except RuntimeBackendError as exc:
        return _fail(job, workspace_id, str(exc))
    with session_scope() as db:
        check_lease(db, job)
        ws = lock(db, workspace_id)
        transition(ws, W.DELETED)
        ws.deleted_at = utcnow()
        ws.environment = {}
        ws.disk_bytes = 0
        event(db, ws, "deleted")


def acquire(db: Session, workspace_id: uuid.UUID, owner: uuid.UUID | None) -> Workspace:
    """Exclusive use of a workspace by one job lease. Raises ``Defer`` when it is busy."""
    assert owner, "a claimed job always has a lease token"
    ws = lock(db, workspace_id)
    if ws.locked_by == owner:
        return ws
    if ws.locked_by and not _holder_alive(db, ws):
        release(db, ws.id, ws.locked_by)
    if ws.locked_by or ws.status == W.CREATING:
        raise Defer(1)
    if ws.status not in USABLE:
        raise RuntimeBackendError(f"The workspace is {ws.status}. Start it, then resume the task.")
    transition(ws, W.RUNNING)
    ws.locked_by = owner
    return ws


def _holder_alive(db: Session, ws: Workspace) -> bool:
    return bool(db.scalar(select(Job.id).where(Job.lease_token == ws.locked_by, Job.status == "RUNNING").limit(1)))


def release_dead(db: Session, workspace_id: uuid.UUID) -> None:
    ws = lock(db, workspace_id)
    if ws.locked_by and not _holder_alive(db, ws):
        release(db, ws.id, ws.locked_by)


def release(db: Session, workspace_id: uuid.UUID, owner: uuid.UUID | None, *, seconds: float = 0) -> None:
    ws = lock(db, workspace_id)
    if ws.locked_by != owner:
        return
    ws.locked_by = None
    ws.active_seconds += seconds
    ws.last_activity_at = utcnow()
    if ws.status == W.RUNNING:
        transition(ws, W.READY)


def maintain(db: Session) -> None:
    """Free locks held by dead jobs, mark idle workspaces and stop the ones idle for long."""
    settings, now = get_settings(), utcnow()
    held = select(Workspace).where(Workspace.locked_by.is_not(None)).with_for_update(skip_locked=True)
    for ws in db.scalars(held):
        if not _holder_alive(db, ws):
            event(db, ws, "lock_released", "The job holding this workspace ended unexpectedly")
            release(db, ws.id, ws.locked_by)
    in_use = select(Task.workspace_id).where(Task.status.in_(ACTIVE_TASK), Task.workspace_id.is_not(None))
    candidates = (
        select(Workspace)
        .where(
            Workspace.status.in_([W.READY, W.IDLE]),
            Workspace.last_activity_at < now - timedelta(minutes=settings.idle_after_minutes),
            Workspace.id.not_in(in_use),
        )
        .with_for_update(skip_locked=True)
    )
    for ws in db.scalars(candidates).all():
        if ws.last_activity_at < now - timedelta(minutes=settings.idle_stop_after_minutes):
            request_stop(db, ws, None)
        elif ws.status == W.READY:
            transition(ws, W.IDLE)
            event(db, ws, "idle")


def disk_usage(db: Session, org_id: uuid.UUID) -> int:
    return (
        db.scalar(select(func.coalesce(func.sum(Workspace.disk_bytes), 0)).where(Workspace.organization_id == org_id))
        or 0
    )


def running_executions(db: Session, org_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.count()).where(Execution.organization_id == org_id, Execution.status == ExecutionStatus.RUNNING)
        )
        or 0
    )
