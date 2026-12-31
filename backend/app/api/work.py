"""Workspaces, tasks, orchestration runs, executions and approvals."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api import schemas as s
from app.api.deps import DB, Me, owned
from app.audit import audit, task_event
from app.authz import Principal, require_project, visible_projects
from app.errors import AppError, Conflict, Forbidden, NotFound
from app.models import (
    Agent,
    Approval,
    Artifact,
    Execution,
    ExecutionLog,
    OrchestrationRun,
    Organization,
    Project,
    Task,
    TaskDependency,
    TaskEvent,
    Workspace,
    WorkspaceEvent,
    WorkspaceTemplate,
)
from app.services import executions, orchestrator, workspaces
from app.services.workflows import WORKFLOWS
from app.states import ExecutionStatus, TaskStatus, WorkspaceStatus, transition

router = APIRouter()


def _in_project(db: Session, me: Principal, model, entity_id: uuid.UUID, name: str, permission: str = "project.read"):
    """Load a row and check the caller's role in the project it belongs to."""
    entity = owned(db, me, model, entity_id, name)
    try:
        require_project(db, me, entity.project_id, permission)
    except NotFound as exc:
        raise NotFound(f"{name} not found") from exc
    return entity


# --- Workspaces -----------------------------------------------------------------------------------


def _workspace_out(ws: Workspace) -> s.WorkspaceOut:
    out = s.WorkspaceOut.model_validate(ws)
    out.project_name = ws.project.name
    out.repository_name = ws.repository.full_name if ws.repository else ""
    out.template_name = f"{ws.template.name} v{ws.template.version}"
    return out


def _workspace(db: Session, me: Principal, workspace_id: uuid.UUID, permission: str) -> Workspace:
    ws = _in_project(db, me, Workspace, workspace_id, "Workspace", permission)
    if ws.deleted_at:
        raise NotFound("Workspace not found")
    return ws


def _workspace_control(db: Session, me: Principal, workspace_id: uuid.UUID) -> Workspace:
    """Lifecycle changes are for the workspace owner and administrators."""
    ws = _workspace(db, me, workspace_id, "workspace.write")
    if ws.owner_id != me.user.id and not me.can("workspace.manage"):
        raise Forbidden("Only the workspace owner or an administrator can do this")
    return ws


@router.get("/templates")
def list_templates(me: Me, db: DB) -> list[s.TemplateOut]:
    rows = db.scalars(select(WorkspaceTemplate).where(WorkspaceTemplate.active).order_by(WorkspaceTemplate.name))
    return [s.TemplateOut.model_validate(r) for r in rows]


@router.get("/workspaces")
def list_workspaces(me: Me, db: DB, project_id: uuid.UUID | None = None) -> list[s.WorkspaceOut]:
    query = select(Workspace).where(Workspace.project_id.in_(visible_projects(me)), Workspace.deleted_at.is_(None))
    if project_id:
        query = query.where(Workspace.project_id == project_id)
    return [_workspace_out(w) for w in db.scalars(query.order_by(Workspace.created_at.desc()))]


@router.post("/workspaces", status_code=202)
def create_workspace(body: s.WorkspaceIn, me: Me, db: DB) -> s.WorkspaceOut:
    project = require_project(db, me, body.project_id, "workspace.write")
    if body.network_enabled:
        me.require("workspace.manage")
    data = body.model_dump(exclude={"project_id", "template"})
    return _workspace_out(workspaces.create(db, project, me.user.id, template_slug=body.template, **data))


@router.get("/workspaces/{workspace_id}")
def get_workspace(workspace_id: uuid.UUID, me: Me, db: DB) -> s.WorkspaceOut:
    return _workspace_out(_workspace(db, me, workspace_id, "workspace.read"))


@router.patch("/workspaces/{workspace_id}")
def update_workspace(workspace_id: uuid.UUID, body: s.WorkspaceUpdate, me: Me, db: DB) -> s.WorkspaceOut:
    """New limits apply from the next command on."""
    ws = _workspace_control(db, me, workspace_id)
    changes = body.model_dump(exclude_none=True)
    for key, value in changes.items():
        setattr(ws, key, value)
    workspaces.event(db, ws, "configured", ", ".join(changes), me.user.id)
    db.flush()
    return _workspace_out(ws)


@router.post("/workspaces/{workspace_id}/start")
def start_workspace(workspace_id: uuid.UUID, me: Me, db: DB) -> s.WorkspaceOut:
    ws = _workspace_control(db, me, workspace_id)
    workspaces.start(db, ws, me.user.id)
    return _workspace_out(ws)


@router.post("/workspaces/{workspace_id}/stop", status_code=202)
def stop_workspace(workspace_id: uuid.UUID, me: Me, db: DB) -> s.WorkspaceOut:
    ws = _workspace_control(db, me, workspace_id)
    workspaces.request_stop(db, ws, me.user.id)
    return _workspace_out(ws)


@router.post("/workspaces/{workspace_id}/restart", status_code=202)
def restart_workspace(workspace_id: uuid.UUID, me: Me, db: DB) -> s.WorkspaceOut:
    ws = _workspace_control(db, me, workspace_id)
    workspaces.request_stop(db, ws, me.user.id, restart=True)
    return _workspace_out(ws)


@router.delete("/workspaces/{workspace_id}", status_code=202)
def delete_workspace(workspace_id: uuid.UUID, me: Me, db: DB) -> s.WorkspaceOut:
    ws = _workspace_control(db, me, workspace_id)
    workspaces.request_delete(db, ws, me.user.id)
    return _workspace_out(ws)


@router.get("/workspaces/{workspace_id}/events")
def workspace_events(workspace_id: uuid.UUID, me: Me, db: DB):
    ws = _workspace(db, me, workspace_id, "workspace.read")
    rows = db.scalars(
        select(WorkspaceEvent)
        .where(WorkspaceEvent.workspace_id == ws.id)
        .order_by(WorkspaceEvent.created_at.desc())
        .limit(100)
    )
    return [
        {"id": r.id, "created_at": r.created_at, "kind": r.kind, "message": r.message, "actor_id": r.actor_id}
        for r in rows
    ]


@router.post("/workspaces/{workspace_id}/commands", status_code=202)
def run_command(workspace_id: uuid.UUID, body: s.CommandIn, me: Me, db: DB) -> s.ExecutionOut:
    ws = _workspace(db, me, workspace_id, "workspace.exec")
    execution = executions.submit_command(db, ws, me.user.id, body.argv, body.cwd, body.timeout_seconds)
    return s.ExecutionOut.model_validate(execution)


# --- Tasks ----------------------------------------------------------------------------------------


def _task_out(db: Session, task: Task) -> s.TaskOut:
    out = s.TaskOut.model_validate(task)
    out.project_name = task.project.name
    out.depends_on = list(db.scalars(select(TaskDependency.depends_on_id).where(TaskDependency.task_id == task.id)))
    out.latest_run_id = db.scalar(
        select(OrchestrationRun.id)
        .where(OrchestrationRun.task_id == task.id)
        .order_by(OrchestrationRun.number.desc())
        .limit(1)
    )
    return out


def _task(db: Session, me: Principal, task_id: uuid.UUID, permission: str = "task.read") -> Task:
    return _in_project(db, me, Task, task_id, "Task", permission)


def _set_dependencies(db: Session, me: Principal, task: Task, ids: list[uuid.UUID]) -> None:
    for dependency_id in set(ids):
        dependency = _task(db, me, dependency_id)
        if dependency.project_id != task.project_id:
            raise AppError("Dependencies must be in the same project", code="invalid_dependency")
    # Serialise per project, otherwise two requests could each add half of a cycle.
    db.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"deps:{task.project_id}"))))
    reachable, frontier = set(), set(ids)
    while frontier:
        reachable |= frontier
        frontier = (
            set(db.scalars(select(TaskDependency.depends_on_id).where(TaskDependency.task_id.in_(frontier))))
            - reachable
        )
    if task.id in reachable:
        raise AppError("Tasks cannot depend on each other in a circle", code="dependency_cycle")
    for row in db.scalars(select(TaskDependency).where(TaskDependency.task_id == task.id)):
        db.delete(row)
    db.flush()
    db.add_all(TaskDependency(task_id=task.id, depends_on_id=i) for i in set(ids))
    db.flush()


def _check_task_fields(db: Session, me: Principal, project_id: uuid.UUID, workflow, workspace_id, assigned) -> None:
    if workflow is not None and workflow not in WORKFLOWS:
        raise AppError(f"Workflow must be one of {sorted(WORKFLOWS)}", code="unknown_workflow")
    if workspace_id and _workspace(db, me, workspace_id, "workspace.write").project_id != project_id:
        raise AppError("The workspace belongs to another project", code="invalid_workspace")
    for agent_id in (assigned or {}).values():
        owned(db, me, Agent, agent_id, "Agent")


@router.get("/tasks")
def list_tasks(
    me: Me,
    db: DB,
    project_id: uuid.UUID | None = None,
    status: TaskStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[s.TaskOut]:
    query = select(Task).where(Task.project_id.in_(visible_projects(me)))
    if project_id:
        query = query.where(Task.project_id == project_id)
    if status:
        query = query.where(Task.status == status)
    return [_task_out(db, t) for t in db.scalars(query.order_by(Task.created_at.desc()).limit(limit))]


@router.post("/tasks", status_code=201)
def create_task(
    body: s.TaskIn, me: Me, db: DB, idempotency_key: Annotated[str | None, Header(max_length=100)] = None
) -> s.TaskOut:
    project = require_project(db, me, body.project_id, "task.write")
    if idempotency_key:
        db.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"idem:{me.organization_id}:{idempotency_key}"))))
        existing = db.scalar(
            select(Task).where(Task.organization_id == me.organization_id, Task.idempotency_key == idempotency_key)
        )
        if existing:
            if existing.project_id != project.id or existing.title != body.title:
                raise Conflict("This idempotency key was used for another task", code="idempotency_conflict")
            return _task_out(db, existing)
    _check_task_fields(db, me, project.id, body.workflow, body.workspace_id, body.assigned_agents)
    task = Task(
        organization_id=me.organization_id,
        project_id=project.id,
        created_by=me.user.id,
        idempotency_key=idempotency_key,
        assigned_agents={k: str(v) for k, v in body.assigned_agents.items()},
        **body.model_dump(exclude={"project_id", "depends_on", "submit", "assigned_agents"}),
    )
    db.add(task)
    db.flush()
    _set_dependencies(db, me, task, body.depends_on)
    task_event(db, task, "created", actor_id=me.user.id)
    audit(db, "task.create", org_id=me.organization_id, actor_id=me.user.id, target=task, title=task.title)
    if body.submit:
        transition(task, TaskStatus.READY)
        orchestrator.submit(db, task, me.user.id)
    db.flush()
    return _task_out(db, task)


@router.get("/tasks/{task_id}")
def get_task(task_id: uuid.UUID, me: Me, db: DB) -> s.TaskOut:
    return _task_out(db, _task(db, me, task_id))


@router.patch("/tasks/{task_id}")
def update_task(task_id: uuid.UUID, body: s.TaskUpdate, me: Me, db: DB) -> s.TaskOut:
    task = _task(db, me, task_id, "task.write")
    db.refresh(task, with_for_update=True)
    changes = body.model_dump(exclude_unset=True)
    dependencies = changes.pop("depends_on", None)
    if task.status not in ("DRAFT", "READY", "BLOCKED") and set(changes) - {"priority"}:
        raise Conflict("Only the priority can change once a task has started", code="task_started")
    _check_task_fields(db, me, task.project_id, changes.get("workflow"), changes.get("workspace_id"), None)
    for key, value in changes.items():
        if value is not None or key == "workspace_id":
            setattr(task, key, value)
    if dependencies is not None:
        if task.status not in ("DRAFT", "READY"):
            raise Conflict("Dependencies can only change before a task is submitted", code="task_started")
        _set_dependencies(db, me, task, dependencies)
    db.flush()
    return _task_out(db, task)


@router.post("/tasks/{task_id}/submit", status_code=202)
def submit_task(task_id: uuid.UUID, me: Me, db: DB) -> s.TaskOut:
    task = _task(db, me, task_id, "task.write")
    db.refresh(task, with_for_update=True)
    if task.status == TaskStatus.DRAFT:
        transition(task, TaskStatus.READY)
    orchestrator.submit(db, task, me.user.id)
    db.flush()
    return _task_out(db, task)


@router.post("/tasks/{task_id}/cancel")
def cancel_task(task_id: uuid.UUID, me: Me, db: DB) -> s.TaskOut:
    task = _task(db, me, task_id, "task.write")
    orchestrator.cancel(db, task, me.user.id)
    audit(db, "task.cancel", org_id=me.organization_id, actor_id=me.user.id, target=task)
    db.flush()
    return _task_out(db, task)


@router.post("/tasks/{task_id}/retry", status_code=202)
def retry_task(task_id: uuid.UUID, me: Me, db: DB, body: s.RetryIn | None = None) -> s.TaskOut:
    """``resume`` keeps finished steps. ``restart`` begins a new run on the current workspace files."""
    task = _task(db, me, task_id, "task.write")
    mode = body.mode if body else "resume"
    if mode == "resume":
        orchestrator.resume(db, task, me.user.id)
    else:
        run = orchestrator.latest_run(db, task.id)
        if run and run.status not in orchestrator.TERMINAL_RUN:
            raise Conflict("The task is still running", code="task_active")
        orchestrator.submit(db, task, me.user.id)
    audit(db, "task.retry", org_id=me.organization_id, actor_id=me.user.id, target=task, mode=mode)
    db.flush()
    return _task_out(db, task)


@router.get("/tasks/{task_id}/events")
def task_events(task_id: uuid.UUID, me: Me, db: DB) -> list[s.TaskEventOut]:
    task = _task(db, me, task_id)
    rows = db.scalars(select(TaskEvent).where(TaskEvent.task_id == task.id).order_by(TaskEvent.seq).limit(500))
    return [s.TaskEventOut.model_validate(r) for r in rows]


@router.post("/tasks/{task_id}/comments", status_code=201)
def comment(task_id: uuid.UUID, body: s.CommentIn, me: Me, db: DB) -> list[s.TaskEventOut]:
    task = _task(db, me, task_id, "task.comment")
    task_event(db, task, "comment", body.message, actor_id=me.user.id, author=me.user.display_name)
    db.flush()
    return task_events(task_id, me, db)


# --- Orchestration --------------------------------------------------------------------------------


def _run_out(db: Session, run: OrchestrationRun) -> s.RunOut:
    out = s.RunOut.model_validate(run)
    names = dict(
        db.execute(
            select(Agent.id, Agent.name).where(Agent.id.in_([x.agent_id for x in run.steps if x.agent_id]))
        ).all()
    )
    for step in out.steps:
        step.agent_name = names.get(step.agent_id) if step.agent_id else None
    out.task_title, out.project_id = run.task.title, run.task.project_id
    return out


def _run(db: Session, me: Principal, run_id: uuid.UUID, permission: str = "task.read") -> OrchestrationRun:
    run = owned(db, me, OrchestrationRun, run_id, "Run")
    _task(db, me, run.task_id, permission)
    return run


@router.get("/orchestration/workflows")
def list_workflows(me: Me):
    return [
        {"id": w.id, "steps": [{"key": x.key, "kind": x.kind, "depends_on": x.depends_on} for x in w.steps]}
        for w in WORKFLOWS.values()
    ]


@router.get("/orchestration/runs")
def list_runs(me: Me, db: DB, task_id: uuid.UUID | None = None) -> list[s.RunOut]:
    query = (
        select(OrchestrationRun)
        .join(Task, Task.id == OrchestrationRun.task_id)
        .where(Task.project_id.in_(visible_projects(me)))
    )
    if task_id:
        query = query.where(OrchestrationRun.task_id == task_id)
    return [_run_out(db, r) for r in db.scalars(query.order_by(OrchestrationRun.created_at.desc()).limit(50))]


@router.get("/orchestration/runs/{run_id}")
def get_run(run_id: uuid.UUID, me: Me, db: DB) -> s.RunOut:
    return _run_out(db, _run(db, me, run_id))


@router.post("/orchestration/runs/{run_id}/steps/{step_id}/assign")
def assign_step(run_id: uuid.UUID, step_id: uuid.UUID, body: s.AssignIn, me: Me, db: DB) -> s.RunOut:
    _run(db, me, run_id, "task.write")
    agent = owned(db, me, Agent, body.agent_id, "Agent")
    run = orchestrator.lock_run(db, run_id)
    orchestrator.assign_agent(db, run, step_id, agent, me.user.id)
    db.flush()
    return _run_out(db, run)


@router.post("/orchestration/runs/{run_id}/pull-request", status_code=201)
def open_pull_request(run_id: uuid.UUID, body: s.PullRequestIn, me: Me, db: DB):
    """Push the approved patch to a new branch and open a pull request. Never merges."""
    _run(db, me, run_id, "repository.publish")
    return orchestrator.publish(db, run_id, me.user.id, branch=body.branch, title=body.title, body=body.body)


# --- Executions -----------------------------------------------------------------------------------


@router.get("/executions")
def list_executions(
    me: Me,
    db: DB,
    workspace_id: uuid.UUID | None = None,
    run_id: uuid.UUID | None = None,
    agent_id: uuid.UUID | None = None,
    status: ExecutionStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[s.ExecutionOut]:
    query = select(Execution).where(Execution.project_id.in_(visible_projects(me)))
    filters = {"workspace_id": workspace_id, "run_id": run_id, "agent_id": agent_id, "status": status}
    for column, value in filters.items():
        if value:
            query = query.where(getattr(Execution, column) == value)
    rows = db.scalars(query.order_by(Execution.created_at.desc()).limit(limit))
    return [s.ExecutionOut.model_validate(r) for r in rows]


@router.get("/executions/{execution_id}")
def get_execution(execution_id: uuid.UUID, me: Me, db: DB) -> s.ExecutionOut:
    return s.ExecutionOut.model_validate(_in_project(db, me, Execution, execution_id, "Execution"))


@router.get("/executions/{execution_id}/logs")
def execution_logs(execution_id: uuid.UUID, me: Me, db: DB, after: int = 0) -> list[s.LogOut]:
    execution = _in_project(db, me, Execution, execution_id, "Execution")
    rows = db.scalars(
        select(ExecutionLog)
        .where(ExecutionLog.execution_id == execution.id, ExecutionLog.id > after)
        .order_by(ExecutionLog.id)
        .limit(2000)
    )
    return [s.LogOut.model_validate(r) for r in rows]


@router.post("/executions/{execution_id}/cancel", status_code=202)
def cancel_execution(execution_id: uuid.UUID, me: Me, db: DB) -> s.ExecutionOut:
    execution = _in_project(db, me, Execution, execution_id, "Execution", "workspace.exec")
    if execution.kind != "command" or execution.run_id:
        raise Conflict("Cancel the task instead", code="belongs_to_task")
    if execution.status not in (ExecutionStatus.QUEUED, ExecutionStatus.RUNNING):
        raise Conflict("The execution already ended", code="already_finished")
    execution.cancel_requested = True
    db.flush()
    return s.ExecutionOut.model_validate(execution)


# --- Approvals ------------------------------------------------------------------------------------


def _approval_out(db: Session, approval: Approval, with_patch: bool = False) -> s.ApprovalOut:
    out = s.ApprovalOut.model_validate(approval)
    artifact = db.get(Artifact, approval.artifact_id) if approval.artifact_id else None
    if artifact:
        out.patch_sha256 = artifact.sha256
        if with_patch:
            out.patch = artifact.content.decode(errors="replace")
    return out


@router.get("/approvals")
def list_approvals(me: Me, db: DB, status: str | None = None, run_id: uuid.UUID | None = None) -> list[s.ApprovalOut]:
    query = select(Approval).where(Approval.project_id.in_(visible_projects(me)))
    if status:
        query = query.where(Approval.status == status)
    if run_id:
        query = query.where(Approval.run_id == run_id)
    return [_approval_out(db, a) for a in db.scalars(query.order_by(Approval.created_at.desc()).limit(100))]


@router.get("/approvals/{approval_id}")
def get_approval(approval_id: uuid.UUID, me: Me, db: DB) -> s.ApprovalOut:
    return _approval_out(db, _in_project(db, me, Approval, approval_id, "Approval"), with_patch=True)


@router.post("/approvals/{approval_id}")
def decide(approval_id: uuid.UUID, body: s.DecisionIn, me: Me, db: DB) -> s.ApprovalOut:
    approval = _in_project(db, me, Approval, approval_id, "Approval", "approval.decide")
    org = db.get_one(Organization, me.organization_id)
    task = db.get_one(Task, approval.task_id)
    if (
        body.decision == "approve"
        and org.settings.get("require_independent_approval")
        and task.created_by == me.user.id
    ):
        raise Forbidden("Another person must approve a task you created", code="independent_approval_required")
    orchestrator.decide(db, approval, me.user.id, body.decision, body.comment)
    db.flush()
    return _approval_out(db, approval)


# --- Overview -------------------------------------------------------------------------------------


@router.get("/overview")
def overview(me: Me, db: DB):
    projects = visible_projects(me)

    def counts(model, *where):
        return dict(
            db.execute(
                select(model.status, func.count()).where(model.project_id.in_(projects), *where).group_by(model.status)
            ).all()
        )

    return {
        "projects": db.scalar(select(func.count()).where(Project.id.in_(projects), Project.archived_at.is_(None))),
        "workspaces": counts(Workspace, Workspace.status != WorkspaceStatus.DELETED),
        "tasks": counts(Task),
        "pending_approvals": counts(Approval).get("PENDING", 0),
    }
