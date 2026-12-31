"""Multi-agent orchestration.

Rules that keep it correct:

* Every state change for a run happens while its row is locked.
* Intent is committed before external work starts, and results are recorded only while the job lease is
  still held, so a slow worker that lost its lease cannot overwrite newer state.
* Retries are bounded per agent and per step.
* Agents propose; this module checks permissions and applies.
"""

import hashlib
import random
import time
import uuid
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents.base import AgentError, AgentOutput
from app.agents.registry import config_for, get_adapter
from app.audit import audit, notify, task_event
from app.config import get_settings
from app.db import session_scope
from app.errors import AppError, Conflict, LimitExceeded, NotFound
from app.github import gitops
from app.github.base import GitHubError
from app.models import (
    Agent,
    Approval,
    Artifact,
    Execution,
    Job,
    OrchestrationRun,
    OrchestrationStep,
    Project,
    ProjectContext,
    Task,
    TaskDependency,
    Workspace,
    utcnow,
)
from app.observability import AGENT_EXECUTIONS, AGENT_LATENCY, FAILOVERS, QUOTA_FAILURES, RUN_SECONDS, RUNS
from app.runtime.base import RuntimeBackendError
from app.runtime.paths import safe_relative_path
from app.runtime.registry import get_runtime, spec_for
from app.security.crypto import DecryptionError
from app.security.redaction import contains_secret, redact, redact_value
from app.services import credentials, workspaces
from app.services.executions import cancel_probe, finish, perform
from app.services.jobs import Defer, check_lease, enqueue
from app.services.repositories import client_for
from app.services.selection import choose, obstacle
from app.services.step_context import PRIVILEGED_PATHS, build_request, is_sensitive
from app.services.workflows import WORKFLOWS
from app.states import ACTIVE_TASK, ErrorCategory, ExecutionStatus, StepStatus, TaskStatus, transition

C, S, T, X = ErrorCategory, StepStatus, TaskStatus, ExecutionStatus

RETRY_SAME_AGENT = {C.RATE_LIMITED, C.AGENT_UNAVAILABLE, C.INFRASTRUCTURE, C.TIMEOUT, C.INVALID_OUTPUT}
FIXABLE = {C.TEST_FAILED, C.CHANGES_REQUESTED}
TERMINAL_RUN = {"SUCCEEDED", "FAILED", "CANCELLED", "BLOCKED"}


# --- Starting and stopping ------------------------------------------------------------------------


def _set_task(db: Session, task: Task, status: TaskStatus, reason: str = "", actor_id=None, run_id=None) -> None:
    if task.status == status:
        return
    old = transition(task, status)
    task.status_reason = redact(reason)[:500]
    task_event(db, task, "status", reason, run_id=run_id, actor_id=actor_id, old=old, new=str(status))


def unmet_dependencies(db: Session, task: Task) -> list[uuid.UUID]:
    return list(
        db.scalars(
            select(TaskDependency.depends_on_id)
            .join(Task, Task.id == TaskDependency.depends_on_id)
            .where(TaskDependency.task_id == task.id, Task.status != T.SUCCEEDED)
        )
    )


def submit(db: Session, task: Task, actor_id: uuid.UUID | None) -> OrchestrationRun | None:
    """Queue a task. Returns None when it is blocked by other tasks; it then starts on its own later."""
    if not task.workspace_id:
        raise AppError("Choose a workspace for this task first", code="workspace_required")
    ws = db.get_one(Workspace, task.workspace_id)
    if ws.status not in workspaces.USABLE:
        raise Conflict(f"The workspace is {ws.status}", code="workspace_not_ready")
    db.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"tasks:{task.organization_id}"))))
    active = db.scalar(
        select(func.count()).where(Task.organization_id == task.organization_id, Task.status.in_(ACTIVE_TASK))
    )
    if (active or 0) >= get_settings().max_queued_tasks_per_org:
        raise LimitExceeded("Too many tasks are already active")
    if unmet_dependencies(db, task):
        _set_task(db, task, T.BLOCKED, "Waiting for other tasks to finish", actor_id)
        return None
    _set_task(db, task, T.QUEUED, actor_id=actor_id)
    number = (db.scalar(select(func.max(OrchestrationRun.number)).where(OrchestrationRun.task_id == task.id)) or 0) + 1
    run = OrchestrationRun(
        organization_id=task.organization_id,
        task_id=task.id,
        workspace_id=task.workspace_id,
        number=number,
        workflow=task.workflow,
    )
    db.add(run)
    db.flush()
    for position, step in enumerate(WORKFLOWS[task.workflow].steps):
        db.add(
            OrchestrationStep(
                organization_id=task.organization_id,
                run_id=run.id,
                key=step.key,
                kind=step.kind,
                position=position,
                depends_on=list(step.depends_on),
                category=step.category,
                required_capabilities=list(step.capabilities),
                preferred_capabilities=list(step.preferred),
                required_permissions=list(step.permissions) if step.kind != "approval" else [],
            )
        )
    db.flush()
    db.refresh(run)
    advance(db, run)
    return run


def lock_run(db: Session, run_id: uuid.UUID) -> OrchestrationRun:
    run = db.scalars(
        select(OrchestrationRun)
        .where(OrchestrationRun.id == run_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    if not run:
        raise NotFound("Run not found")
    for item in (*run.steps, run.task):
        db.refresh(item)
    return run


def latest_run(db: Session, task_id: uuid.UUID) -> OrchestrationRun | None:
    run_id = db.scalar(
        select(OrchestrationRun.id)
        .where(OrchestrationRun.task_id == task_id)
        .order_by(OrchestrationRun.number.desc())
        .limit(1)
    )
    return lock_run(db, run_id) if run_id else None


def cancel(db: Session, task: Task, actor_id: uuid.UUID) -> None:
    run = latest_run(db, task.id)
    if run and run.status not in TERMINAL_RUN:
        _close_open_steps(db, run)
        for execution in db.scalars(
            select(Execution).where(Execution.run_id == run.id, Execution.status.in_([X.QUEUED, X.RUNNING]))
        ):
            execution.cancel_requested = True
        _finish_run(db, run, "CANCELLED", C.CANCELLED, "Cancelled by a user", actor_id)
    else:
        _set_task(db, task, T.CANCELLED, "Cancelled by a user", actor_id)


def resume(db: Session, task: Task, actor_id: uuid.UUID) -> OrchestrationRun:
    """Continue the last run from where it stopped. Finished steps are kept."""
    run = latest_run(db, task.id)
    if not run or run.status not in ("FAILED", "CANCELLED", "BLOCKED"):
        raise Conflict("There is no stopped run to resume", code="nothing_to_resume")
    if _running_execution(db, run):
        raise Conflict("The last execution is still stopping. Try again in a moment.", code="still_stopping")
    ws = db.get(Workspace, task.workspace_id) if task.workspace_id else None
    if not ws or ws.status not in workspaces.USABLE:
        raise Conflict("The workspace is not running", code="workspace_not_ready")
    for step in run.steps:
        if step.status in (S.FAILED, S.CANCELLED):
            _reopen(step)
    run.status, run.error_category, run.error_message, run.finished_at = "QUEUED", None, "", None
    _set_task(db, task, T.QUEUED, "Resumed", actor_id, run.id)
    advance(db, run)
    return run


def _running_execution(db: Session, run: OrchestrationRun) -> bool:
    return bool(
        db.scalar(select(Execution.id).where(Execution.run_id == run.id, Execution.status == X.RUNNING).limit(1))
    )


def _reopen(step: OrchestrationStep) -> None:
    if step.status != S.PENDING:
        transition(step, S.PENDING)
    step.attempts = step.agent_attempts = 0
    step.excluded_agents = []
    step.data, step.result = {}, None
    step.error_category, step.error_message = None, ""
    step.started_at = step.finished_at = None
    step.active_job_id = None


def _close_open_steps(db: Session, run: OrchestrationRun) -> None:
    for step in run.steps:
        if step.status not in (S.SUCCEEDED, S.FAILED, S.CANCELLED):
            transition(step, S.CANCELLED)
            step.finished_at = utcnow()
    for approval in db.scalars(select(Approval).where(Approval.run_id == run.id, Approval.status == "PENDING")):
        approval.status = "CANCELLED"


# --- Progress -------------------------------------------------------------------------------------


def advance(db: Session, run: OrchestrationRun) -> None:
    """Move the run forward. Call with the run locked, after any step changed state."""
    if run.status in TERMINAL_RUN:
        return
    steps = {s.key: s for s in run.steps}
    failed = [s for s in run.steps if s.status == S.FAILED]
    if failed:
        if any(s.status == S.RUNNING for s in run.steps):
            return  # let parallel steps settle; their result decides nothing more
        return _settle_failure(db, run, failed)
    for step in run.steps:
        if step.status == S.PENDING and all(steps[d].status == S.SUCCEEDED for d in step.depends_on):
            transition(step, S.READY)
            _schedule(db, run, step)
    if all(s.status == S.SUCCEEDED for s in run.steps):
        return _finish_run(db, run, "SUCCEEDED")
    states = {s.status for s in run.steps}
    if states & {S.READY, S.RUNNING}:
        status = T.RUNNING if run.status != "QUEUED" or S.RUNNING in states else T.QUEUED
    elif S.WAITING_FOR_AGENT in states:
        status = T.WAITING_FOR_AGENT
    else:
        status = T.WAITING_FOR_APPROVAL
    run.status = str(status)
    if status != T.QUEUED and run.task.status == T.QUEUED:
        _set_task(db, run.task, T.RUNNING, run_id=run.id)
    _set_task(db, run.task, status, run_id=run.id)


def _schedule(db: Session, run: OrchestrationRun, step: OrchestrationStep, delay: float = 0) -> None:
    job = enqueue(db, "step.run", {"step_id": step.id, "run_id": run.id}, priority=run.task.priority, delay=delay)
    step.active_job_id = job.id


def _settle_failure(db: Session, run: OrchestrationRun, failed: list[OrchestrationStep]) -> None:
    categories = {s.error_category for s in failed}
    worst = next((s for s in failed if s.error_category not in FIXABLE), failed[0])
    if categories <= {str(c) for c in FIXABLE} and run.fix_cycles < get_settings().max_fix_cycles:
        run.fix_cycles += 1
        feedback = "\n\n".join(f"[{s.key}] {s.error_message}" for s in failed)
        return reopen_for_changes(db, run, feedback)
    _close_open_steps(db, run)
    status = "BLOCKED" if worst.error_category == C.SECURITY_REJECTED else "FAILED"
    _finish_run(db, run, status, C(worst.error_category or C.TASK_FAILED), f"{worst.key}: {worst.error_message}")


def reopen_for_changes(db: Session, run: OrchestrationRun, feedback: str) -> None:
    """Send the work back to the step that produces changes, with the reason attached."""
    source = next(s.key for s in WORKFLOWS[run.workflow].steps if s.produces_changes)
    affected = {source}
    for step in run.steps:  # ordered, so dependents come after what they depend on
        if affected & set(step.depends_on):
            affected.add(step.key)
    _close_open_steps(db, run)
    for step in run.steps:
        if step.key in affected:
            _reopen(step)
    run.feedback = redact(feedback)[:8000]
    task_event(db, run.task, "fix_cycle", feedback[:1000], run_id=run.id, cycle=run.fix_cycles)
    advance(db, run)


def _finish_run(
    db: Session,
    run: OrchestrationRun,
    status: str,
    category: ErrorCategory | None = None,
    message: str = "",
    actor_id: uuid.UUID | None = None,
) -> None:
    run.status = status
    run.error_category = str(category) if category else None
    run.error_message = redact(message)[:2000]
    run.finished_at = utcnow()
    RUNS.labels(status).inc()
    RUN_SECONDS.observe((run.finished_at - run.created_at).total_seconds())
    task = run.task
    if task.status == T.QUEUED and status == "SUCCEEDED":
        _set_task(db, task, T.RUNNING, run_id=run.id)
    _set_task(db, task, TaskStatus(status), message, actor_id, run.id)
    _remember(db, run)
    if status != "CANCELLED":
        verb = {"SUCCEEDED": "finished", "FAILED": "failed", "BLOCKED": "was blocked"}[status]
        notify(
            db,
            task.organization_id,
            task.created_by,
            f"task.{status.lower()}",
            f"{task.title} {verb}",
            f"/runs/{run.id}",
        )
    if status == "SUCCEEDED":
        _start_dependents(db, task)


def _start_dependents(db: Session, task: Task) -> None:
    db.flush()
    waiting = select(Task).join(TaskDependency, TaskDependency.task_id == Task.id)
    for dependent in db.scalars(waiting.where(TaskDependency.depends_on_id == task.id, Task.status == T.BLOCKED)):
        # A task blocked by a security rejection already has a run and must not restart by itself.
        has_run = db.scalar(select(OrchestrationRun.id).where(OrchestrationRun.task_id == dependent.id).limit(1))
        if has_run or unmet_dependencies(db, dependent):
            continue
        try:
            with db.begin_nested():
                submit(db, dependent, None)
        except AppError as exc:
            dependent.status_reason = exc.message
            notify(
                db,
                task.organization_id,
                dependent.created_by,
                "task.blocked",
                f"{dependent.title}: {exc.message}",
            )


def _remember(db: Session, run: OrchestrationRun) -> None:
    context = db.scalar(
        select(ProjectContext).where(ProjectContext.project_id == run.task.project_id).with_for_update()
    )
    if context:
        testing = next((s for s in run.steps if s.kind == "test"), None)
        entry = {
            "at": utcnow().isoformat(),
            "task_id": str(run.task_id),
            "run_id": str(run.id),
            "title": run.task.title,
            "status": run.status,
            "completed_steps": [s.key for s in run.steps if s.status == S.SUCCEEDED],
            "pending_steps": [s.key for s in run.steps if s.status != S.SUCCEEDED],
            "tests": (testing.data.get("test") or {}).get("status") if testing else None,
            "reason": run.error_message[:300],
        }
        context.history = [*context.history, redact_value(entry)][-100:]


# --- Running a step -------------------------------------------------------------------------------


def run_step(job: Job) -> None:
    step_id, run_id = uuid.UUID(job.payload["step_id"]), uuid.UUID(job.payload["run_id"])
    try:
        prepared = _begin(job, run_id, step_id)
        if prepared is None:
            return
        kind, agent_id, ws_id = prepared
        if kind == "approval":
            _prepare_approval(job, run_id, step_id, ws_id)
        else:
            if kind == "test" and not _ensure_tested(job, run_id, step_id, ws_id):
                return
            assert agent_id
            _call_agent(job, run_id, step_id, agent_id, ws_id)
    finally:
        _release_workspace(job, run_id)


def _release_workspace(job: Job, run_id: uuid.UUID) -> None:
    with session_scope() as db:
        held = db.scalar(select(Workspace.id).where(Workspace.locked_by == job.lease_token))
        if held:
            workspaces.release(db, held, job.lease_token)


def _get_step(run: OrchestrationRun, step_id: uuid.UUID) -> OrchestrationStep:
    return next(s for s in run.steps if s.id == step_id)


def _begin(job: Job, run_id: uuid.UUID, step_id: uuid.UUID) -> tuple[str, uuid.UUID | None, uuid.UUID] | None:
    """Claim the step and choose its agent. Returns None when there is nothing to do."""
    with session_scope() as db:
        run = lock_run(db, run_id)
        step, task = _get_step(run, step_id), run.task
        if run.status in TERMINAL_RUN or step.active_job_id != job.id:
            return None
        if step.status == S.RUNNING:  # the same job again: its previous worker died
            _recover(db, run, step)
        if step.status != S.READY:
            return None
        if not run.workspace_id:
            step.error_category = str(C.INFRASTRUCTURE)
            _fail_step(db, run, step, C.INFRASTRUCTURE, "The workspace no longer exists")
            return None
        agent = None
        if step.kind != "approval":
            project = db.get_one(Project, task.project_id)
            choice = choose(db, step, task, project)
            if not choice:
                _wait_for_agent(db, run, step)
                return None
            agent = db.get_one(Agent, choice.agent.id, with_for_update=True)
            if choice.crosses_boundary and step.data.get("approved_agent") != str(agent.id):
                _ask_for_failover(db, run, step, agent)
                return None
            busy = db.scalar(select(func.count()).where(Execution.agent_id == agent.id, Execution.status == X.RUNNING))
            org_busy = workspaces.running_executions(db, run.organization_id)
            if (busy or 0) >= agent.max_concurrency or org_busy >= get_settings().max_concurrent_executions_per_org:
                raise Defer(1)
            _assign(db, run, step, agent, choice.degraded)
        transition(step, S.RUNNING)
        step.started_at = step.started_at or utcnow()
        advance(db, run)
        return step.kind, agent.id if agent else None, run.workspace_id


def _recover(db: Session, run: OrchestrationRun, step: OrchestrationStep) -> None:
    """After a worker crash the outcome of open executions is unknown, so it is recorded as such."""
    for execution in db.scalars(
        select(Execution).where(Execution.step_id == step.id, Execution.status.in_([X.RUNNING, X.QUEUED]))
    ):
        finish(db, execution, X.UNKNOWN, C.INFRASTRUCTURE, "The worker stopped before the result was known")
    db.flush()
    task_event(
        db,
        run.task,
        "recovered",
        f"{step.key} restarted after a worker stopped",
        run_id=run.id,
        step_id=step.id,
    )
    _retry_or_fail(db, run, step, None, AgentError(C.INFRASTRUCTURE, "The worker stopped"), reschedule=False)


def _assign(db: Session, run: OrchestrationRun, step: OrchestrationStep, agent: Agent, degraded: list[str]) -> None:
    if step.agent_id == agent.id:
        return
    previous = db.get(Agent, step.agent_id) if step.agent_id else None
    reason = step.data.get("handoff_reason")
    if previous and reason:
        FAILOVERS.labels(reason).inc()
        task_event(
            db,
            run.task,
            "agent_handoff",
            f"{step.key} moved from {previous.name} to {agent.name}",
            run_id=run.id,
            step_id=step.id,
            from_agent=previous.name,
            to_agent=agent.name,
            from_agent_id=str(previous.id),
            to_agent_id=str(agent.id),
            reason=reason,
            degraded=degraded,
        )
        audit(
            db,
            "agent.failover",
            org_id=run.organization_id,
            target=step,
            from_agent=str(previous.id),
            to_agent=str(agent.id),
            reason=reason,
        )
        step.data = {
            **step.data,
            "handoffs": [
                *step.data.get("handoffs", []),
                {"from": previous.name, "to": agent.name, "reason": reason, "degraded": degraded},
            ],
        }
    else:
        task_event(
            db,
            run.task,
            "agent_assigned",
            f"{step.key} assigned to {agent.name}",
            run_id=run.id,
            step_id=step.id,
            agent=agent.name,
            degraded=degraded,
        )
    if degraded:
        run.degraded = [*run.degraded, *(f"{step.key}: {note}" for note in degraded)]
    step.agent_id = agent.id
    step.agent_attempts = 0


def _wait_for_agent(db: Session, run: OrchestrationRun, step: OrchestrationStep) -> None:
    transition(step, S.WAITING_FOR_AGENT)
    message = f"No compatible agent is available for {step.key}"
    task_event(db, run.task, "waiting_for_agent", message, run_id=run.id, step_id=step.id)
    notify(
        db,
        run.organization_id,
        run.task.created_by,
        "task.waiting_for_agent",
        f"{run.task.title}: {message}",
        f"/runs/{run.id}",
    )
    advance(db, run)


def _ask_for_failover(db: Session, run: OrchestrationRun, step: OrchestrationStep, agent: Agent) -> None:
    transition(step, S.WAITING_FOR_APPROVAL)
    db.add(
        Approval(
            organization_id=run.organization_id,
            kind="agent_failover",
            project_id=run.task.project_id,
            task_id=run.task_id,
            run_id=run.id,
            step_id=step.id,
            title=f"Let {agent.name} take over {step.key}",
            details={
                "agent_id": str(agent.id),
                "agent": agent.name,
                "reason": step.data.get("handoff_reason", ""),
                "risk": "This agent sends project files outside this deployment. The previous one did not.",
            },
        )
    )
    task_event(
        db,
        run.task,
        "approval_requested",
        f"Handing {step.key} to an external agent needs approval",
        run_id=run.id,
        step_id=step.id,
    )
    advance(db, run)


def _fail_step(
    db: Session, run: OrchestrationRun, step: OrchestrationStep, category: ErrorCategory, message: str
) -> None:
    transition(step, S.FAILED)
    step.error_category = str(category)
    step.error_message = redact(message)[:4000]
    step.finished_at = utcnow()
    task_event(
        db,
        run.task,
        "step_failed",
        f"{step.key}: {message[:500]}",
        run_id=run.id,
        step_id=step.id,
        category=str(category),
    )
    advance(db, run)


def _succeed_step(db: Session, run: OrchestrationRun, step: OrchestrationStep, result: dict) -> None:
    transition(step, S.SUCCEEDED)
    step.result = redact_value(result)
    step.error_category, step.error_message = None, ""
    step.finished_at = utcnow()
    task_event(db, run.task, "step_succeeded", f"{step.key} finished", run_id=run.id, step_id=step.id)
    advance(db, run)


def backoff(attempt: int) -> float:
    """Exponential backoff with full jitter."""
    settings = get_settings()
    return random.uniform(0.5, 1) * min(settings.retry_max_seconds, settings.retry_base_seconds * 2**attempt)


def _retry_or_fail(
    db: Session,
    run: OrchestrationRun,
    step: OrchestrationStep,
    agent: Agent | None,
    error: AgentError,
    *,
    reschedule: bool = True,
) -> None:
    """Decide what an unsuccessful attempt means: same agent again, another agent, or give up."""
    settings = get_settings()
    step.attempts += 1
    step.agent_attempts += 1
    step.error_category = str(error.category)
    step.error_message = redact(error.message)
    now = utcnow()
    delay, handoff = 0.0, False

    if error.category == C.QUOTA_EXHAUSTED and agent:
        QUOTA_FAILURES.labels(agent.provider).inc()
        agent.quota_exhausted_until = error.retry_at or now + timedelta(minutes=settings.unknown_quota_cooldown_minutes)
        agent.quota_message = redact(error.message)
        handoff = True
    elif error.category == C.AUTHENTICATION and agent:
        agent.health_status, agent.health_message, agent.health_checked_at = "UNHEALTHY", error.message, now
        handoff = True
    elif error.category == C.CONTEXT_LIMIT and agent:
        handoff = True
    elif error.category in RETRY_SAME_AGENT:
        if agent and step.agent_attempts >= settings.max_attempts_per_agent:
            handoff = True
        else:
            delay = backoff(step.agent_attempts - 1)
            if error.retry_at:
                delay = max(delay, (error.retry_at - now).total_seconds())
            # A provider asking for a long pause is better served by another agent.
            if agent and delay > settings.retry_max_seconds:
                agent.quota_exhausted_until, agent.quota_message = error.retry_at, error.message
                handoff, delay = True, 0.0
    else:
        return _fail_step(db, run, step, error.category, error.message)

    if step.attempts >= settings.max_attempts_per_step:
        return _fail_step(db, run, step, error.category, f"Gave up after {step.attempts} attempts: {error.message}")
    if handoff and agent:
        if error.category != C.QUOTA_EXHAUSTED:
            step.excluded_agents = [*step.excluded_agents, str(agent.id)]
        step.data = {**step.data, "handoff_reason": str(error.category)}
    transition(step, S.READY)
    task_event(
        db,
        run.task,
        "step_retry",
        f"{step.key}: {error.message}",
        run_id=run.id,
        step_id=step.id,
        category=str(error.category),
        attempt=step.attempts,
        handoff=handoff,
        delay_seconds=round(delay, 1),
    )
    if reschedule:
        _schedule(db, run, step, delay)
        advance(db, run)


def abandon_step(job: Job) -> None:
    """The step's job crashed too often. Record the failure instead of leaving the step running."""
    with session_scope() as db:
        run = lock_run(db, uuid.UUID(job.payload["run_id"]))
        step = _get_step(run, uuid.UUID(job.payload["step_id"]))
        if run.status in TERMINAL_RUN or step.active_job_id != job.id or step.status not in (S.READY, S.RUNNING):
            return
        for execution in db.scalars(
            select(Execution).where(Execution.step_id == step.id, Execution.status == X.RUNNING)
        ):
            finish(db, execution, X.UNKNOWN, C.INFRASTRUCTURE, "The worker failed before the result was known")
        _fail_step(db, run, step, C.INFRASTRUCTURE, "An internal error stopped this step")


# --- Agent calls ----------------------------------------------------------------------------------


def _call_agent(job: Job, run_id: uuid.UUID, step_id: uuid.UUID, agent_id: uuid.UUID, ws_id: uuid.UUID) -> None:
    with session_scope() as db:
        ws = db.get_one(Workspace, ws_id)
        runtime, spec = get_runtime(ws.runtime), spec_for(ws)
    try:
        archive = runtime.export_repo(spec, get_settings().max_archive_bytes)
    except RuntimeBackendError as exc:
        with session_scope() as db:
            check_lease(db, job)
            run = lock_run(db, run_id)
            step = _get_step(run, step_id)
            if step.status == S.RUNNING:
                _retry_or_fail(db, run, step, None, AgentError(C.INFRASTRUCTURE, str(exc)))
        return

    with session_scope() as db:
        run = lock_run(db, run_id)
        step, task = _get_step(run, step_id), run.task
        if step.status != S.RUNNING:
            return
        agent = db.get_one(Agent, agent_id)
        calls = db.scalar(select(func.count()).where(Execution.agent_id == agent.id)) or 0
        config = None
        try:
            adapter = get_adapter(agent.provider)
            config = config_for(agent, credentials.reveal(db, run.organization_id, agent.credential_id), calls)
            request, withheld = build_request(db, run, step, task, archive, agent.context_limit_chars)
        except (AppError, DecryptionError) as exc:
            _retry_or_fail(db, run, step, agent, AgentError(C.AUTHENTICATION, str(exc)))
            return
        execution = Execution(
            organization_id=run.organization_id,
            kind="agent",
            status=X.RUNNING,
            project_id=task.project_id,
            workspace_id=ws_id,
            task_id=task.id,
            run_id=run.id,
            step_id=step.id,
            agent_id=agent.id,
            label=f"{step.key} · {agent.name}",
            timeout_seconds=agent.timeout_seconds,
            started_at=utcnow(),
        )
        agent.last_execution_at = utcnow()
        db.add(execution)
        db.flush()
        execution_id, provider = execution.id, agent.provider

    started = time.monotonic()
    error: AgentError | None = None
    result = None
    try:
        result = adapter.run(config, request, cancel_probe(execution_id))
        _check_output(result.output, step.required_permissions, withheld)
    except AgentError as exc:
        error = exc
    except AppError as exc:
        error = AgentError(C.INVALID_OUTPUT, exc.message)
    except Exception:  # an adapter bug must not take the run down with it
        import logging

        logging.getLogger(__name__).exception("agent adapter crashed")
        error = AgentError(C.INVALID_OUTPUT, "The agent adapter failed unexpectedly")
    elapsed = time.monotonic() - started
    AGENT_LATENCY.labels(provider).observe(elapsed)
    AGENT_EXECUTIONS.labels(provider, str(error.category) if error else "SUCCEEDED").inc()

    with session_scope() as db:
        check_lease(db, job)
        run = lock_run(db, run_id)
        step = _get_step(run, step_id)
        agent = db.get_one(Agent, agent_id, with_for_update=True)
        execution = db.get_one(Execution, execution_id)
        if result:
            _record_usage(execution, agent, result)
        if error:
            status = {C.TIMEOUT: X.TIMED_OUT, C.CANCELLED: X.CANCELLED}.get(error.category, X.FAILED)
            finish(db, execution, status, error.category, error.message, int(elapsed * 1000))
            if step.status == S.RUNNING:
                _retry_or_fail(db, run, step, agent, error)
            return
        assert result
        output = result.output
        execution.output = redact_value(
            {**output.model_dump(exclude={"files"}), "files": [f.path for f in output.files]}
        )
        finish(db, execution, X.SUCCEEDED, duration_ms=int(elapsed * 1000))
        if agent.quota_exhausted_until:
            agent.quota_exhausted_until, agent.quota_message = None, ""
        agent.health_status, agent.health_message, agent.health_checked_at = "HEALTHY", "", utcnow()
        if step.status != S.RUNNING:
            return  # cancelled while the agent was working; nothing is applied

    if output.files:
        failure = _apply_files(job, ws_id, output)
        if failure:
            with session_scope() as db:
                check_lease(db, job)
                run = lock_run(db, run_id)
                step = _get_step(run, step_id)
                if step.status == S.RUNNING:
                    _retry_or_fail(db, run, step, None, failure)
            return

    with session_scope() as db:
        check_lease(db, job)
        run = lock_run(db, run_id)
        step = _get_step(run, step_id)
        if step.status == S.RUNNING:
            _conclude(db, run, step, output)


def _conclude(db: Session, run: OrchestrationRun, step: OrchestrationStep, output: AgentOutput) -> None:
    result = {**output.model_dump(exclude={"files"}), "files": [f.path for f in output.files]}
    findings = "\n".join(f"{f.severity}: {f.message}" for f in output.findings)
    explanation = f"{output.summary}\n{findings}".strip()
    if step.category == "security" and output.verdict != "approve":
        step.result = redact_value(result)
        return _fail_step(db, run, step, C.SECURITY_REJECTED, explanation)
    if step.category == "review" and output.verdict != "approve":
        step.result = redact_value(result)
        return _fail_step(db, run, step, C.CHANGES_REQUESTED, explanation)
    if step.kind == "test":
        result["test"] = step.data["test"]
        # The exit code decides. An agent's opinion cannot turn a failed test into a passed one.
        if step.data["test"]["status"] == "failed":
            step.result = redact_value(result)
            return _fail_step(db, run, step, C.TEST_FAILED, f"Tests failed.\n{step.data['test']['output']}")
    _succeed_step(db, run, step, result)


def _check_output(output: AgentOutput, permissions: list[str], withheld: list[str]) -> None:
    if not output.files:
        return
    if "workspace.write" not in permissions:
        raise AgentError(C.SECURITY_REJECTED, "The agent tried to change files in a read-only step")
    for change in output.files:
        try:
            path = safe_relative_path(change.path)
        except AppError as exc:
            raise AgentError(
                C.SECURITY_REJECTED, f"The agent tried to write to a forbidden path: {exc.message}"
            ) from exc
        if path in withheld or is_sensitive(path):
            raise AgentError(C.SECURITY_REJECTED, f"The agent tried to change a protected file: {path}")
        if change.content and contains_secret(change.content):
            raise AgentError(C.SECURITY_REJECTED, f"The agent wrote something that looks like a secret to {path}")


def _record_usage(execution: Execution, agent: Agent, result) -> None:
    execution.input_tokens = result.usage.input_tokens
    execution.output_tokens = result.usage.output_tokens
    if agent.billing == "free":
        execution.estimated_cost_usd = 0
        return
    rates = (agent.config.get("input_cost_per_million"), agent.config.get("output_cost_per_million"))
    tokens = (result.usage.input_tokens, result.usage.output_tokens)
    if None not in rates and None not in tokens:
        execution.estimated_cost_usd = sum(t * r for t, r in zip(tokens, rates, strict=True)) / 1_000_000


def _wait_for_workspace(job: Job, ws_id: uuid.UUID, seconds: float = 300) -> None:
    """Block until this job owns the workspace. A finished agent answer is worth waiting for."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            with session_scope() as db:
                check_lease(db, job)
                workspaces.acquire(db, ws_id, job.lease_token)
                return
        except Defer as exc:
            if time.monotonic() > deadline:
                raise RuntimeBackendError("The workspace stayed busy for too long") from exc
            time.sleep(0.5)


def _apply_files(job: Job, ws_id: uuid.UUID, output: AgentOutput) -> AgentError | None:
    try:
        _wait_for_workspace(job, ws_id)
        with session_scope() as db:
            ws = db.get_one(Workspace, ws_id)
            runtime, spec = get_runtime(ws.runtime), spec_for(ws)
        for change in output.files:
            path = safe_relative_path(change.path)
            if change.content is None:
                runtime.delete_file(spec, path)
            else:
                runtime.write_file(spec, path, change.content.encode())
    except (RuntimeBackendError, AppError) as exc:
        return AgentError(C.INFRASTRUCTURE, f"Changes could not be applied: {exc}")
    finally:
        with session_scope() as db:
            workspaces.release(db, ws_id, job.lease_token)
    return None


# --- Tests ----------------------------------------------------------------------------------------


def _ensure_tested(job: Job, run_id: uuid.UUID, step_id: uuid.UUID, ws_id: uuid.UUID) -> bool:
    """Run the project's test command once per step. The result survives a change of agent."""
    with session_scope() as db:
        run = lock_run(db, run_id)
        step, task = _get_step(run, step_id), run.task
        if step.status != S.RUNNING:
            return False
        if "test" in step.data:
            return True
        command = db.get_one(Project, task.project_id).test_command
        if not command:
            step.data = {**step.data, "test": {"status": "not_configured", "exit_code": None, "output": ""}}
            run.degraded = [*run.degraded, "testing: the project has no test command, so nothing was tested"]
            return True
    try:
        _wait_for_workspace(job, ws_id)
    except RuntimeBackendError as exc:
        return _test_problem(job, run_id, step_id, str(exc))
    with session_scope() as db:
        check_lease(db, job)
        execution = Execution(
            organization_id=run.organization_id,
            kind="command",
            status=X.RUNNING,
            project_id=task.project_id,
            workspace_id=ws_id,
            task_id=task.id,
            run_id=run_id,
            step_id=step_id,
            label=redact(" ".join(command))[:300],
            argv=command,
            timeout_seconds=get_settings().default_command_timeout,
            started_at=utcnow(),
        )
        db.add(execution)
        db.flush()
        execution_id = execution.id
    result, tail = perform(execution_id)
    with session_scope() as db:
        check_lease(db, job)
        workspaces.release(db, ws_id, job.lease_token, seconds=result.duration_ms / 1000)
        run = lock_run(db, run_id)
        step = _get_step(run, step_id)
        if step.status != S.RUNNING:
            return False
        if result.exit_code is None:
            _retry_or_fail(db, run, step, None, AgentError(C.INFRASTRUCTURE, result.message or "Tests did not run"))
            return False
        passed = result.status == X.SUCCEEDED
        step.data = {
            **step.data,
            "test": {
                "status": "passed" if passed else "failed",
                "exit_code": result.exit_code,
                "timed_out": result.status == X.TIMED_OUT,
                "duration_ms": result.duration_ms,
                "execution_id": str(execution_id),
                "output": tail[-3000:],
            },
        }
        task_event(
            db,
            run.task,
            "tests_passed" if passed else "tests_failed",
            f"Exit code {result.exit_code}",
            run_id=run_id,
            step_id=step_id,
            execution_id=str(execution_id),
        )
    return True


def _test_problem(job: Job, run_id: uuid.UUID, step_id: uuid.UUID, message: str) -> bool:
    with session_scope() as db:
        check_lease(db, job)
        run = lock_run(db, run_id)
        step = _get_step(run, step_id)
        if step.status == S.RUNNING:
            _retry_or_fail(db, run, step, None, AgentError(C.INFRASTRUCTURE, message))
    return False


# --- Approval -------------------------------------------------------------------------------------


def _prepare_approval(job: Job, run_id: uuid.UUID, step_id: uuid.UUID, ws_id: uuid.UUID) -> None:
    """Freeze the change as a patch. People approve these exact bytes and only they can be published."""
    settings = get_settings()
    with session_scope() as db:
        ws = db.get_one(Workspace, ws_id)
        assert ws.repository
        runtime, spec, branch, base = get_runtime(ws.runtime), spec_for(ws), ws.branch, ws.base_commit
        url, token = client_for(db, ws.repository.connection).remote(ws.repository.full_name)
    failure: tuple[ErrorCategory, str] | None = None
    patch = b""
    summary: dict = {}
    try:
        _wait_for_workspace(job, ws_id)
        archive = runtime.export_repo(spec, settings.max_archive_bytes)
        with session_scope() as db:
            workspaces.release(db, ws_id, job.lease_token)
        patch, summary = gitops.build_patch(url, branch, token, base, archive)
        if len(patch) > settings.max_patch_bytes:
            failure = (C.TASK_FAILED, f"The change is larger than {settings.max_patch_bytes} bytes")
        elif contains_secret(patch.decode(errors="replace")):
            failure = (C.SECURITY_REJECTED, "The change contains something that looks like a secret")
    except (RuntimeBackendError, GitHubError) as exc:
        failure = (C.INFRASTRUCTURE, str(exc))
    with session_scope() as db:
        check_lease(db, job)
        run = lock_run(db, run_id)
        step, task = _get_step(run, step_id), run.task
        if step.status != S.RUNNING:
            return
        if failure:
            if failure[0] == C.INFRASTRUCTURE:
                return _retry_or_fail(db, run, step, None, AgentError(*failure))
            return _fail_step(db, run, step, *failure)
        artifact = Artifact(
            organization_id=run.organization_id,
            run_id=run.id,
            kind="patch",
            sha256=hashlib.sha256(patch).hexdigest(),
            base_commit=base,
            content=patch,
            summary=summary,
        )
        db.add(artifact)
        db.flush()
        testing = next((s for s in run.steps if s.kind == "test"), None)
        approval = Approval(
            organization_id=run.organization_id,
            kind="change",
            project_id=task.project_id,
            task_id=task.id,
            run_id=run.id,
            step_id=step.id,
            artifact_id=artifact.id,
            title=f"Review the change for: {task.title}"[:300],
            details={
                **summary,
                "tests": (testing.data.get("test") or {}).get("status") if testing else "not_part_of_workflow",
                "privileged_paths": [f for f in summary["files"] if f.startswith(PRIVILEGED_PATHS)],
                "degraded": run.degraded,
            },
        )
        db.add(approval)
        transition(step, S.WAITING_FOR_APPROVAL)
        task_event(db, task, "approval_requested", "The change is ready for review", run_id=run.id, step_id=step.id)
        notify(
            db,
            run.organization_id,
            task.created_by,
            "approval.requested",
            f"{task.title} is ready for review",
            f"/runs/{run.id}",
        )
        advance(db, run)


def decide(db: Session, approval: Approval, user_id: uuid.UUID, decision: str, comment: str) -> None:
    """Record a human decision. There is no code path from an agent to this function."""
    run = lock_run(db, approval.run_id)
    db.refresh(approval, with_for_update=True)
    if approval.status != "PENDING":
        raise Conflict("This approval was already decided", code="already_decided")
    step = _get_step(run, approval.step_id)
    if decision == "request_changes" and approval.kind != "change":
        raise AppError("Changes can only be requested on a change", code="invalid_decision")
    approval.status = "APPROVED" if decision == "approve" else "REJECTED"
    approval.decided_by, approval.decided_at, approval.comment = user_id, utcnow(), redact(comment)
    audit(
        db,
        f"approval.{decision}",
        org_id=run.organization_id,
        actor_id=user_id,
        target=approval,
        kind=approval.kind,
    )
    task_event(
        db,
        run.task,
        "approval_decided",
        comment,
        run_id=run.id,
        step_id=step.id,
        actor_id=user_id,
        decision=decision,
    )
    if approval.kind == "agent_failover":
        agent_id = approval.details["agent_id"]
        if decision == "approve":
            step.data = {**step.data, "approved_agent": agent_id}
        else:
            step.excluded_agents = [*step.excluded_agents, agent_id]
        transition(step, S.READY)
        _schedule(db, run, step)
        return advance(db, run)
    if decision == "approve":
        return _succeed_step(db, run, step, {"summary": "Approved", "approved_by": str(user_id), "files": []})
    if decision == "request_changes":
        return reopen_for_changes(db, run, f"[reviewer] {comment}")
    _fail_step(db, run, step, C.TASK_FAILED, f"Rejected by the reviewer. {comment}".strip())


# --- Waiting and manual assignment ----------------------------------------------------------------


def assign_agent(db: Session, run: OrchestrationRun, step_id: uuid.UUID, agent: Agent, actor_id: uuid.UUID) -> None:
    step = next((s for s in run.steps if s.id == step_id), None)
    if not step:
        raise NotFound("Step not found")
    if step.status != S.WAITING_FOR_AGENT:
        raise Conflict("Only a step that waits for an agent can be reassigned", code="invalid_transition")
    step.excluded_agents = [a for a in step.excluded_agents if a != str(agent.id)]
    reason = obstacle(db, agent, step, db.get_one(Project, run.task.project_id))
    if reason:
        raise Conflict(f"{agent.name} cannot take this step: {reason}", code="agent_not_eligible")
    task = run.task
    task.assigned_agents = {**task.assigned_agents, step.key: str(agent.id)}
    # A person made this choice knowingly, including any change of data boundary.
    step.data = {**step.data, "approved_agent": str(agent.id), "handoff_reason": "MANUAL"}
    audit(db, "agent.assign", org_id=run.organization_id, actor_id=actor_id, target=step, agent=str(agent.id))
    transition(step, S.READY)
    _schedule(db, run, step)
    advance(db, run)


def wake_waiting(db: Session) -> int:
    """Restart steps whose missing agent became available, for example after a quota reset."""
    woken = 0
    rows = db.execute(
        select(OrchestrationStep.id, OrchestrationStep.run_id).where(OrchestrationStep.status == S.WAITING_FOR_AGENT)
    ).all()
    for step_id, run_id in rows:
        run = lock_run(db, run_id)
        step = _get_step(run, step_id)
        if step.status == S.WAITING_FOR_AGENT and choose(db, step, run.task, db.get_one(Project, run.task.project_id)):
            transition(step, S.READY)
            _schedule(db, run, step)
            advance(db, run)
            woken += 1
        db.commit()  # one run at a time, so locks are short
    return woken


# --- Publishing -----------------------------------------------------------------------------------


def publish(db: Session, run_id: uuid.UUID, user_id: uuid.UUID, *, branch: str, title: str, body: str) -> dict:
    """Open a pull request with the approved patch. Only ever called for an explicit user request."""
    run = lock_run(db, run_id)
    if run.pull_request and run.pull_request.get("number"):
        return run.pull_request
    if run.status != "SUCCEEDED":
        raise Conflict("Only a finished run can be published", code="run_not_finished")
    approval = db.scalars(
        select(Approval)
        .where(Approval.run_id == run.id, Approval.kind == "change", Approval.status == "APPROVED")
        .order_by(Approval.decided_at.desc())
    ).first()
    artifact = db.get(Artifact, approval.artifact_id) if approval and approval.artifact_id else None
    if not artifact:
        raise Conflict("The approved change is no longer stored", code="artifact_missing")
    if hashlib.sha256(artifact.content).hexdigest() != artifact.sha256:
        raise Conflict("The stored change does not match what was approved", code="artifact_mismatch")
    if not artifact.content:
        raise Conflict("The run changed nothing, so there is nothing to publish", code="nothing_to_publish")
    ws = db.get(Workspace, run.workspace_id) if run.workspace_id else None
    if not ws or not ws.repository:
        raise Conflict("The repository is no longer connected", code="repository_missing")
    repository = ws.repository
    if not repository.connection.allow_push:
        raise AppError("This connection is read-only. An administrator can allow pushing.", code="push_not_allowed")
    if branch in (repository.default_branch, ws.branch):
        raise AppError("Publish to a new branch, not to an existing one", code="invalid_branch")
    client = client_for(db, repository.connection)
    url, token = client.remote(repository.full_name)
    pushed = run.pull_request or {}
    if not pushed.get("commit"):
        commit = gitops.publish_patch(
            url,
            ws.branch,
            token,
            base_commit=artifact.base_commit,
            patch=artifact.content,
            new_branch=branch,
            message=f"{title}\n\nWanger-Run: {run.id}",
        )
        run.pull_request = pushed = {"branch": branch, "commit": commit}
        audit(
            db,
            "repository.push",
            org_id=run.organization_id,
            actor_id=user_id,
            target=run,
            branch=branch,
            commit=commit,
        )
        db.commit()  # the push happened; remember it even if opening the pull request fails
        run = lock_run(db, run_id)
    pull = client.create_pull_request(
        repository.full_name, head=pushed["branch"], base=ws.branch, title=title, body=body
    )
    run.pull_request = {**pushed, **pull}
    task_event(
        db,
        run.task,
        "pull_request",
        f"Pull request #{pull['number']}",
        run_id=run.id,
        actor_id=user_id,
        url=pull["url"],
    )
    audit(
        db,
        "repository.pull_request",
        org_id=run.organization_id,
        actor_id=user_id,
        target=run,
        url=pull["url"],
    )
    return run.pull_request
