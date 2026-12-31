"""Agents, runtime providers, usage and limits."""

import uuid
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import delete, func, select

from app.agents.base import CAPABILITIES, CATEGORIES
from app.agents.registry import adapters, config_for, get_adapter
from app.api import schemas as s
from app.api.deps import DB, Me, owned
from app.audit import audit
from app.authz import AGENT_PERMISSIONS, visible_projects
from app.config import get_settings
from app.errors import AppError, Conflict, NotFound
from app.models import Agent, Execution, OrchestrationStep, Project, RuntimeHealth, Workspace, utcnow
from app.runtime.registry import runtimes
from app.security.redaction import contains_secret
from app.services import credentials, workspaces
from app.states import StepStatus

router = APIRouter()

DEFAULT_PERMISSIONS = {
    "developer": ["workspace.read", "workspace.write"],
    "debugging": ["workspace.read", "workspace.write"],
    "documentation": ["workspace.read", "workspace.write"],
    "testing": ["workspace.read", "workspace.exec"],
}


def _agent_out(db, agent: Agent) -> s.AgentOut:
    out = s.AgentOut.model_validate(agent)
    out.has_credential = agent.credential_id is not None
    # A provider's remaining quota is not visible to us, so only an observed exhaustion is reported.
    exhausted = agent.quota_exhausted_until and agent.quota_exhausted_until > utcnow()
    out.quota_status = "EXHAUSTED" if exhausted else "UNKNOWN"
    out.executions_today = (
        db.scalar(
            select(func.count()).where(
                Execution.agent_id == agent.id, Execution.created_at > utcnow() - timedelta(days=1)
            )
        )
        or 0
    )
    return out


@router.get("/agents")
def list_agents(me: Me, db: DB) -> list[s.AgentOut]:
    rows = db.scalars(select(Agent).where(Agent.organization_id == me.organization_id).order_by(Agent.name))
    return [_agent_out(db, a) for a in rows]


@router.get("/agents/adapters")
def list_adapters(me: Me):
    return {
        "adapters": [a.declaration().as_dict() for a in adapters().values()],
        "categories": {k: list(v) for k, v in CATEGORIES.items()},
        "capabilities": CAPABILITIES,
        "permissions": sorted(AGENT_PERMISSIONS),
        "paid_providers_allowed": get_settings().allow_paid_providers,
    }


@router.post("/agents", status_code=201)
def create_agent(body: s.AgentIn, me: Me, db: DB) -> s.AgentOut:
    me.require("agent.manage")
    adapter = get_adapter(body.provider)
    declared = adapter.declaration()
    if body.category not in CATEGORIES:
        raise AppError("Unknown agent category", code="unknown_category")
    capabilities = body.capabilities if body.capabilities is not None else list(CATEGORIES[body.category])
    permissions = (
        body.permissions if body.permissions is not None else DEFAULT_PERMISSIONS.get(body.category, ["workspace.read"])
    )
    if not capabilities or set(capabilities) - set(declared.capabilities):
        raise AppError("The provider does not support these capabilities", code="unsupported_capability")
    if set(permissions) - AGENT_PERMISSIONS:
        raise AppError("Unknown agent permission", code="unknown_permission")
    if unknown := set(body.config) - set(declared.config_fields):
        raise AppError(f"Unknown configuration: {sorted(unknown)}", code="invalid_agent_config")
    if contains_secret(str(body.config)):
        raise AppError("Put the API key in the credential field, not in the configuration", code="secret_rejected")
    billing = body.billing or declared.billing
    if billing != "free":
        if not get_settings().allow_paid_providers:
            raise AppError("This deployment does not allow agents that may cost money", code="paid_provider_blocked")
        if not body.acknowledge_costs:
            raise AppError("Confirm that this agent may cost money", code="costs_not_acknowledged")
    if db.scalar(select(Agent.id).where(Agent.organization_id == me.organization_id, Agent.name == body.name)):
        raise Conflict("An agent with this name already exists", code="name_taken")
    agent = Agent(
        organization_id=me.organization_id,
        capabilities=sorted(set(capabilities)),
        permissions=sorted(set(permissions)),
        data_boundary=body.data_boundary or declared.data_boundary,
        billing=billing,
        **body.model_dump(
            exclude={
                "capabilities",
                "permissions",
                "data_boundary",
                "billing",
                "acknowledge_costs",
                "credential",
            }
        ),
    )
    adapter.validate(config_for(agent, body.credential))
    if body.credential:
        agent.credential_id = credentials.store(
            db, me.organization_id, "agent_api_key", f"API key for {body.name}", body.credential
        ).id
    db.add(agent)
    db.flush()
    audit(
        db,
        "agent.create",
        org_id=me.organization_id,
        actor_id=me.user.id,
        target=agent,
        provider=body.provider,
        billing=billing,
        data_boundary=agent.data_boundary,
    )
    return _agent_out(db, agent)


@router.get("/agents/{agent_id}")
def get_agent(agent_id: uuid.UUID, me: Me, db: DB) -> s.AgentOut:
    return _agent_out(db, owned(db, me, Agent, agent_id, "Agent"))


@router.patch("/agents/{agent_id}")
def update_agent(agent_id: uuid.UUID, body: s.AgentUpdate, me: Me, db: DB) -> s.AgentOut:
    me.require("agent.manage")
    agent = owned(db, me, Agent, agent_id, "Agent")
    changes = body.model_dump(exclude_unset=True, exclude={"credential", "clear_quota"})
    for key, value in changes.items():
        if value is not None or key == "daily_execution_limit":
            setattr(agent, key, value)
    if body.credential:
        get_adapter(agent.provider).validate(config_for(agent, body.credential))
        credentials.revoke(db, agent.credential_id)
        agent.credential_id = credentials.store(
            db, me.organization_id, "agent_api_key", f"API key for {agent.name}", body.credential
        ).id
        agent.health_status, agent.health_message = "UNKNOWN", ""
    if body.clear_quota:
        # Only forgets our local note, e.g. after a plan upgrade. The provider still enforces its limits.
        agent.quota_exhausted_until, agent.quota_message = None, ""
    audit(
        db,
        "agent.update",
        org_id=me.organization_id,
        actor_id=me.user.id,
        target=agent,
        fields=sorted(body.model_dump(exclude_unset=True)),
    )
    db.flush()
    return _agent_out(db, agent)


@router.delete("/agents/{agent_id}", status_code=204)
def delete_agent(agent_id: uuid.UUID, me: Me, db: DB) -> None:
    me.require("agent.manage")
    agent = owned(db, me, Agent, agent_id, "Agent")
    active = db.scalar(
        select(OrchestrationStep.id)
        .where(OrchestrationStep.agent_id == agent.id, OrchestrationStep.status == StepStatus.RUNNING)
        .limit(1)
    )
    if active:
        raise Conflict("The agent is working. Disable it or wait.", code="agent_in_use")
    credentials.revoke(db, agent.credential_id)
    audit(db, "agent.delete", org_id=me.organization_id, actor_id=me.user.id, target=agent, name=agent.name)
    db.execute(delete(Agent).where(Agent.id == agent.id))


@router.post("/agents/{agent_id}/health")
def check_agent(agent_id: uuid.UUID, me: Me, db: DB) -> s.AgentOut:
    """Contact the provider now and store the result."""
    me.require("task.write")
    agent = owned(db, me, Agent, agent_id, "Agent")
    try:
        config = config_for(agent, credentials.reveal(db, me.organization_id, agent.credential_id))
        healthy, message = get_adapter(agent.provider).check(config)
    except AppError as exc:
        healthy, message = False, exc.message
    agent.health_status = "HEALTHY" if healthy else "UNHEALTHY"
    agent.health_message, agent.health_checked_at = message, utcnow()
    db.flush()
    return _agent_out(db, agent)


@router.get("/providers")
def list_providers(me: Me):
    return [r.capabilities().as_dict() for r in runtimes().values()]


@router.get("/providers/{provider_id}/health")
def provider_health(provider_id: str, db: DB, me: Me):
    runtime = runtimes().get(provider_id)
    if not runtime:
        raise NotFound("Provider not found")
    capabilities = runtime.capabilities()
    if capabilities.status != "available":
        return {"id": provider_id, "healthy": False, "message": capabilities.blocked_reason}
    report = db.get(RuntimeHealth, provider_id)
    if not report or report.checked_at < utcnow() - timedelta(minutes=2):
        return {"id": provider_id, "healthy": False, "message": "No worker has reported in the last two minutes"}
    return {"id": provider_id, "healthy": report.healthy, "message": report.message}


@router.get("/usage")
def usage(me: Me, db: DB, days: Annotated[int, Query(ge=1, le=90)] = 30):
    """Measured values only. ``unpriced_executions`` counts calls whose cost is not known."""
    since = utcnow() - timedelta(days=days)
    base = (Execution.project_id.in_(visible_projects(me)), Execution.created_at > since)
    totals = db.execute(
        select(
            func.count(),
            func.count().filter(Execution.status == "FAILED"),
            func.coalesce(func.sum(Execution.duration_ms), 0),
            func.coalesce(func.sum(Execution.cpu_seconds), 0),
            func.max(Execution.peak_memory_bytes),
            func.coalesce(func.sum(Execution.input_tokens), 0),
            func.coalesce(func.sum(Execution.output_tokens), 0),
            func.coalesce(func.sum(Execution.estimated_cost_usd), 0),
            func.count().filter(
                Execution.kind == "agent",
                Execution.estimated_cost_usd.is_(None),
                Execution.status == "SUCCEEDED",
            ),
        ).where(*base)
    ).one()
    keys = (
        "executions",
        "failed",
        "duration_ms",
        "cpu_seconds",
        "peak_memory_bytes",
        "input_tokens",
        "output_tokens",
        "estimated_cost_usd",
        "unpriced_executions",
    )
    day = func.date_trunc("day", Execution.created_at)
    daily = db.execute(
        select(
            day,
            func.count().filter(Execution.kind == "agent"),
            func.count().filter(Execution.kind == "command"),
        )
        .where(*base)
        .group_by(day)
        .order_by(day)
    ).all()
    by_agent = db.execute(
        select(
            Agent.name,
            func.count(),
            func.count().filter(Execution.status != "SUCCEEDED"),
            func.count().filter(Execution.error_category == "QUOTA_EXHAUSTED"),
            func.avg(Execution.duration_ms),
        )
        .join(Agent, Agent.id == Execution.agent_id)
        .where(*base)
        .group_by(Agent.name)
        .order_by(func.count().desc())
    ).all()
    by_project = db.execute(
        select(Project.name, func.count(), func.coalesce(func.sum(Execution.cpu_seconds), 0))
        .join(Project, Project.id == Execution.project_id)
        .where(*base)
        .group_by(Project.name)
        .order_by(func.count().desc())
    ).all()
    return {
        "days": days,
        "totals": dict(zip(keys, totals, strict=True)),
        "daily": [{"date": d.date(), "agent": a, "command": c} for d, a, c in daily],
        "by_agent": [
            {
                "agent": n,
                "executions": c,
                "failed": f,
                "quota_failures": q,
                "average_ms": round(float(ms or 0)),
            }
            for n, c, f, q, ms in by_agent
        ],
        "by_project": [{"project": n, "executions": c, "cpu_seconds": float(cpu)} for n, c, cpu in by_project],
    }


@router.get("/resources")
def resources(me: Me, db: DB):
    settings = get_settings()
    count = db.scalar(
        select(func.count()).where(Workspace.organization_id == me.organization_id, Workspace.deleted_at.is_(None))
    )
    return {
        "workspaces": {"used": count, "limit": settings.max_workspaces_per_org},
        "executions": {
            "used": workspaces.running_executions(db, me.organization_id),
            "limit": settings.max_concurrent_executions_per_org,
        },
        "disk_bytes": workspaces.disk_usage(db, me.organization_id),
        "limits": {
            "max_queued_tasks": settings.max_queued_tasks_per_org,
            "default_command_timeout": settings.default_command_timeout,
            "max_command_timeout": settings.max_command_timeout,
            "max_output_bytes": settings.max_output_bytes,
            "idle_after_minutes": settings.idle_after_minutes,
            "idle_stop_after_minutes": settings.idle_stop_after_minutes,
            "log_retention_days": settings.log_retention_days,
            "allow_workspace_egress": settings.allow_workspace_egress,
            "allow_paid_providers": settings.allow_paid_providers,
        },
    }
