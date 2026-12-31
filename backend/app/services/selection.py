"""Choosing an agent for a step.

Hard requirements (capabilities, permissions, data boundary, billing) are never relaxed. Softer
differences are allowed but reported as degraded functionality.
"""

from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents.registry import adapters
from app.config import get_settings
from app.models import Agent, Execution, OrchestrationStep, Project, Task, utcnow


@dataclass
class Choice:
    agent: Agent
    degraded: list[str] = field(default_factory=list)
    crosses_boundary: bool = False


def obstacle(db: Session, agent: Agent, step: OrchestrationStep, project: Project) -> str | None:
    """Why this agent cannot take the step now, or None."""
    now = utcnow()
    if missing := set(step.required_capabilities) - set(agent.capabilities):
        return f"lacks capability: {', '.join(sorted(missing))}"
    if missing := set(step.required_permissions) - set(agent.permissions):
        return f"lacks permission: {', '.join(sorted(missing))}"
    if agent.data_boundary == "external" and not project.allow_external_agents:
        return "sends data outside this deployment, which the project does not allow"
    if agent.billing != "free" and not get_settings().allow_paid_providers:
        return "may cost money, which this deployment does not allow"
    if not agent.enabled:
        return "disabled"
    if agent.provider not in adapters():
        return "provider not available"
    if str(agent.id) in step.excluded_agents:
        return "already failed this step"
    if agent.health_status == "UNHEALTHY":
        return "unhealthy"
    if agent.quota_exhausted_until and agent.quota_exhausted_until > now:
        return "quota exhausted"
    if agent.daily_execution_limit is not None:
        used = db.scalar(
            select(func.count()).where(Execution.agent_id == agent.id, Execution.created_at > now - timedelta(days=1))
        )
        if (used or 0) >= agent.daily_execution_limit:
            return "daily limit reached"
    return None


def choose(db: Session, step: OrchestrationStep, task: Task, project: Project) -> Choice | None:
    agents = db.scalars(select(Agent).where(Agent.organization_id == step.organization_id)).all()
    eligible = [a for a in agents if obstacle(db, a, step, project) is None]
    if not eligible:
        return None
    previous = db.get(Agent, step.agent_id) if step.agent_id else None
    if previous in eligible:
        return Choice(previous)
    wanted = task.assigned_agents.get(step.key)

    def rank(agent: Agent):
        return (
            str(agent.id) != wanted,
            # During failover, stay inside the same data boundary whenever possible.
            previous is not None and agent.data_boundary != previous.data_boundary,
            agent.category != step.category,
            -len(set(step.preferred_capabilities) & set(agent.capabilities)),
            agent.priority,
            agent.name,
        )

    best = min(eligible, key=rank)
    choice = Choice(best)
    if missing := set(step.preferred_capabilities) - set(best.capabilities):
        choice.degraded.append(f"{best.name} lacks preferred capability: {', '.join(sorted(missing))}")
    if best.category != step.category:
        choice.degraded.append(f"{best.name} is a {best.category} agent standing in for {step.category}")
    if previous:
        if best.context_limit_chars < previous.context_limit_chars:
            choice.degraded.append(f"{best.name} accepts less context than {previous.name}")
        choice.crosses_boundary = previous.data_boundary == "internal" and best.data_boundary == "external"
    return choice
