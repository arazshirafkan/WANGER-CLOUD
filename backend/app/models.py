"""Relational schema. Every tenant-owned row carries ``organization_id``."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {
        datetime: DateTime(timezone=True),
        dict: JSONB,
        list: JSONB,
        list[str]: ARRAY(String),
        str: Text,
    }


class Entity:
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=text("now()"))


class Updated:
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow, server_default=text("now()"))


class Tenant:
    @declared_attr
    def organization_id(cls) -> Mapped[uuid.UUID]:
        return mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)


def _fk(target: str, ondelete: str = "CASCADE", **kw):
    return mapped_column(ForeignKey(f"{target}.id", ondelete=ondelete), index=True, **kw)


# --- Identity -------------------------------------------------------------------------------------


class User(Entity, Updated, Base):
    __tablename__ = "users"
    email: Mapped[str] = mapped_column(String(320), unique=True)
    display_name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str]
    locale: Mapped[str] = mapped_column(String(8), default="en")
    is_active: Mapped[bool] = mapped_column(default=True)


class AuthSession(Entity, Base):
    __tablename__ = "auth_sessions"
    user_id: Mapped[uuid.UUID] = _fk("users")
    token_digest: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(index=True)
    user_agent: Mapped[str] = mapped_column(String(300), default="")


class Organization(Entity, Updated, Base):
    __tablename__ = "organizations"
    name: Mapped[str] = mapped_column(String(120))
    settings: Mapped[dict] = mapped_column(default=dict)


ROLES = ("owner", "admin", "developer", "reviewer", "viewer")
_ROLE_CHECK = "role IN ('owner','admin','developer','reviewer','viewer')"


class Membership(Entity, Tenant, Base):
    __tablename__ = "memberships"
    user_id: Mapped[uuid.UUID] = _fk("users")
    role: Mapped[str] = mapped_column(String(20))
    user: Mapped[User] = relationship()
    organization: Mapped[Organization] = relationship()
    __table_args__ = (UniqueConstraint("organization_id", "user_id"), CheckConstraint(_ROLE_CHECK, "role"))


class Invitation(Entity, Tenant, Base):
    __tablename__ = "invitations"
    email: Mapped[str] = mapped_column(String(320))
    role: Mapped[str] = mapped_column(String(20))
    token_digest: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime]
    accepted_at: Mapped[datetime | None]
    __table_args__ = (CheckConstraint(_ROLE_CHECK, "role"),)


# --- Projects and repositories --------------------------------------------------------------------


class Credential(Entity, Tenant, Base):
    """Encrypted secret. ``ciphertext`` is bound to the row ID and organization."""

    __tablename__ = "credentials"
    kind: Mapped[str] = mapped_column(String(40))
    label: Mapped[str] = mapped_column(String(120))
    ciphertext: Mapped[str]
    revoked_at: Mapped[datetime | None]


class RepositoryConnection(Entity, Tenant, Base):
    __tablename__ = "repository_connections"
    provider: Mapped[str] = mapped_column(String(20))
    account_login: Mapped[str] = mapped_column(String(120))
    credential_id: Mapped[uuid.UUID | None] = _fk("credentials", "SET NULL")
    webhook_credential_id: Mapped[uuid.UUID | None] = _fk("credentials", "SET NULL")
    allow_push: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(String(20), default="connected")
    last_checked_at: Mapped[datetime | None]
    __table_args__ = (CheckConstraint("provider IN ('github','mock')", "provider"),)


class Repository(Entity, Tenant, Base):
    __tablename__ = "repositories"
    connection_id: Mapped[uuid.UUID] = _fk("repository_connections")
    full_name: Mapped[str] = mapped_column(String(250))
    default_branch: Mapped[str] = mapped_column(String(250))
    private: Mapped[bool]
    last_event: Mapped[dict] = mapped_column(default=dict)
    connection: Mapped[RepositoryConnection] = relationship()
    __table_args__ = (UniqueConstraint("connection_id", "full_name"),)


class WebhookDelivery(Entity, Tenant, Base):
    __tablename__ = "webhook_deliveries"
    connection_id: Mapped[uuid.UUID] = _fk("repository_connections")
    delivery_id: Mapped[str] = mapped_column(String(100))
    event: Mapped[str] = mapped_column(String(60))
    __table_args__ = (UniqueConstraint("connection_id", "delivery_id"),)


class Project(Entity, Updated, Tenant, Base):
    __tablename__ = "projects"
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(default="")
    visibility: Mapped[str] = mapped_column(String(20), default="organization")
    repository_id: Mapped[uuid.UUID | None] = _fk("repositories", "SET NULL")
    branch: Mapped[str] = mapped_column(String(250), default="main")
    test_command: Mapped[list[str]] = mapped_column(default=list)
    allow_external_agents: Mapped[bool] = mapped_column(default=False)
    created_by: Mapped[uuid.UUID | None] = _fk("users", "SET NULL")
    archived_at: Mapped[datetime | None]
    repository: Mapped[Repository | None] = relationship()
    __table_args__ = (
        UniqueConstraint("organization_id", "name"),
        CheckConstraint("visibility IN ('organization','restricted')", "visibility"),
    )


class ProjectMember(Entity, Base):
    """Overrides the organization role inside one project."""

    __tablename__ = "project_members"
    project_id: Mapped[uuid.UUID] = _fk("projects")
    user_id: Mapped[uuid.UUID] = _fk("users")
    role: Mapped[str] = mapped_column(String(20))
    user: Mapped[User] = relationship()
    __table_args__ = (UniqueConstraint("project_id", "user_id"), CheckConstraint(_ROLE_CHECK, "role"))


class ProjectContext(Entity, Updated, Tenant, Base):
    __tablename__ = "project_contexts"
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), unique=True)
    objective: Mapped[str] = mapped_column(default="")
    decisions: Mapped[list] = mapped_column(default=list)
    blockers: Mapped[list] = mapped_column(default=list)
    file_references: Mapped[list] = mapped_column(default=list)
    history: Mapped[list] = mapped_column(default=list)


# --- Workspaces -----------------------------------------------------------------------------------


class WorkspaceTemplate(Entity, Base):
    __tablename__ = "workspace_templates"
    slug: Mapped[str] = mapped_column(String(60))
    version: Mapped[int]
    name: Mapped[str] = mapped_column(String(120))
    spec: Mapped[dict]
    active: Mapped[bool] = mapped_column(default=True)
    __table_args__ = (UniqueConstraint("slug", "version"),)


class Workspace(Entity, Updated, Tenant, Base):
    __tablename__ = "workspaces"
    project_id: Mapped[uuid.UUID] = _fk("projects")
    owner_id: Mapped[uuid.UUID | None] = _fk("users", "SET NULL")
    template_id: Mapped[uuid.UUID] = _fk("workspace_templates", "RESTRICT")
    repository_id: Mapped[uuid.UUID | None] = _fk("repositories", "SET NULL")
    name: Mapped[str] = mapped_column(String(120))
    branch: Mapped[str] = mapped_column(String(250))
    base_commit: Mapped[str] = mapped_column(String(64), default="")
    runtime: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="CREATING")
    status_message: Mapped[str] = mapped_column(default="")
    cpu_limit: Mapped[float]
    memory_limit_mb: Mapped[int]
    pids_limit: Mapped[int]
    network_enabled: Mapped[bool] = mapped_column(default=False)
    environment: Mapped[dict] = mapped_column(default=dict)
    locked_by: Mapped[uuid.UUID | None]
    disk_bytes: Mapped[int | None] = mapped_column(BigInteger)
    active_seconds: Mapped[float] = mapped_column(default=0)
    last_activity_at: Mapped[datetime] = mapped_column(default=utcnow)
    deleted_at: Mapped[datetime | None]
    project: Mapped[Project] = relationship()
    repository: Mapped[Repository | None] = relationship()
    template: Mapped[WorkspaceTemplate] = relationship()


class WorkspaceEvent(Entity, Tenant, Base):
    __tablename__ = "workspace_events"
    workspace_id: Mapped[uuid.UUID] = _fk("workspaces")
    kind: Mapped[str] = mapped_column(String(60))
    message: Mapped[str] = mapped_column(default="")
    actor_id: Mapped[uuid.UUID | None]


# --- Agents ---------------------------------------------------------------------------------------


class Agent(Entity, Updated, Tenant, Base):
    __tablename__ = "agents"
    name: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(String(40))
    provider: Mapped[str] = mapped_column(String(60))
    model: Mapped[str] = mapped_column(String(120))
    capabilities: Mapped[list[str]]
    permissions: Mapped[list[str]]
    data_boundary: Mapped[str] = mapped_column(String(20))
    billing: Mapped[str] = mapped_column(String(20))
    config: Mapped[dict] = mapped_column(default=dict)
    credential_id: Mapped[uuid.UUID | None] = _fk("credentials", "SET NULL")
    enabled: Mapped[bool] = mapped_column(default=True)
    priority: Mapped[int] = mapped_column(default=100)
    timeout_seconds: Mapped[int] = mapped_column(default=120)
    max_concurrency: Mapped[int] = mapped_column(default=1)
    context_limit_chars: Mapped[int] = mapped_column(default=60_000)
    daily_execution_limit: Mapped[int | None]
    health_status: Mapped[str] = mapped_column(String(20), default="UNKNOWN")
    health_message: Mapped[str] = mapped_column(default="")
    health_checked_at: Mapped[datetime | None]
    quota_exhausted_until: Mapped[datetime | None]
    quota_message: Mapped[str] = mapped_column(default="")
    last_execution_at: Mapped[datetime | None]
    __table_args__ = (
        UniqueConstraint("organization_id", "name"),
        CheckConstraint("data_boundary IN ('internal','external')", "data_boundary"),
        CheckConstraint("billing IN ('free','paid','unknown')", "billing"),
    )


# --- Tasks and orchestration ----------------------------------------------------------------------


class Task(Entity, Updated, Tenant, Base):
    __tablename__ = "tasks"
    project_id: Mapped[uuid.UUID] = _fk("projects")
    workspace_id: Mapped[uuid.UUID | None] = _fk("workspaces", "SET NULL")
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(default="")
    workflow: Mapped[str] = mapped_column(String(40), default="standard")
    priority: Mapped[int] = mapped_column(default=2)
    status: Mapped[str] = mapped_column(String(30), default="DRAFT")
    status_reason: Mapped[str] = mapped_column(default="")
    file_references: Mapped[list] = mapped_column(default=list)
    assigned_agents: Mapped[dict] = mapped_column(default=dict)
    idempotency_key: Mapped[str | None] = mapped_column(String(100))
    created_by: Mapped[uuid.UUID | None] = _fk("users", "SET NULL")
    project: Mapped[Project] = relationship()
    workspace: Mapped[Workspace | None] = relationship()
    __table_args__ = (
        UniqueConstraint("organization_id", "idempotency_key"),
        Index("ix_tasks_org_status", "organization_id", "status"),
        CheckConstraint("priority BETWEEN 0 AND 4", "priority"),
    )


class TaskDependency(Base):
    __tablename__ = "task_dependencies"
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True)
    depends_on_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    __table_args__ = (CheckConstraint("task_id <> depends_on_id", "not_self"),)


class TaskEvent(Entity, Tenant, Base):
    """History, state transitions, agent handoffs and comments of a task."""

    __tablename__ = "task_events"
    seq: Mapped[int] = mapped_column(BigInteger, Identity(), index=True)
    task_id: Mapped[uuid.UUID] = _fk("tasks")
    run_id: Mapped[uuid.UUID | None]
    step_id: Mapped[uuid.UUID | None]
    kind: Mapped[str] = mapped_column(String(60))
    message: Mapped[str] = mapped_column(default="")
    data: Mapped[dict] = mapped_column(default=dict)
    actor_id: Mapped[uuid.UUID | None]


class OrchestrationRun(Entity, Updated, Tenant, Base):
    __tablename__ = "orchestration_runs"
    task_id: Mapped[uuid.UUID] = _fk("tasks")
    workspace_id: Mapped[uuid.UUID | None] = _fk("workspaces", "SET NULL")
    number: Mapped[int]
    workflow: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(30), default="QUEUED")
    error_category: Mapped[str | None] = mapped_column(String(40))
    error_message: Mapped[str] = mapped_column(default="")
    fix_cycles: Mapped[int] = mapped_column(default=0)
    feedback: Mapped[str] = mapped_column(default="")
    degraded: Mapped[list] = mapped_column(default=list)
    finished_at: Mapped[datetime | None]
    pull_request: Mapped[dict | None]
    task: Mapped[Task] = relationship()
    steps: Mapped[list["OrchestrationStep"]] = relationship(order_by="OrchestrationStep.position")
    __table_args__ = (UniqueConstraint("task_id", "number"),)


class OrchestrationStep(Entity, Updated, Tenant, Base):
    __tablename__ = "orchestration_steps"
    run_id: Mapped[uuid.UUID] = _fk("orchestration_runs")
    key: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(20))
    position: Mapped[int]
    depends_on: Mapped[list[str]] = mapped_column(default=list)
    category: Mapped[str] = mapped_column(String(40), default="")
    required_capabilities: Mapped[list[str]] = mapped_column(default=list)
    preferred_capabilities: Mapped[list[str]] = mapped_column(default=list)
    required_permissions: Mapped[list[str]] = mapped_column(default=list)
    status: Mapped[str] = mapped_column(String(30), default="PENDING")
    agent_id: Mapped[uuid.UUID | None] = _fk("agents", "SET NULL")
    excluded_agents: Mapped[list[str]] = mapped_column(default=list)
    attempts: Mapped[int] = mapped_column(default=0)
    agent_attempts: Mapped[int] = mapped_column(default=0)
    active_job_id: Mapped[uuid.UUID | None]
    data: Mapped[dict] = mapped_column(default=dict)  # progress kept across agents, e.g. test results
    result: Mapped[dict | None]
    error_category: Mapped[str | None] = mapped_column(String(40))
    error_message: Mapped[str] = mapped_column(default="")
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    __table_args__ = (UniqueConstraint("run_id", "key"),)


class Execution(Entity, Tenant, Base):
    """One agent call or one command, recorded before it starts."""

    __tablename__ = "executions"
    kind: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="QUEUED")
    project_id: Mapped[uuid.UUID] = _fk("projects")
    workspace_id: Mapped[uuid.UUID | None] = _fk("workspaces", "SET NULL")
    task_id: Mapped[uuid.UUID | None] = _fk("tasks")
    run_id: Mapped[uuid.UUID | None] = _fk("orchestration_runs")
    step_id: Mapped[uuid.UUID | None] = _fk("orchestration_steps")
    agent_id: Mapped[uuid.UUID | None] = _fk("agents", "SET NULL")
    actor_id: Mapped[uuid.UUID | None]
    label: Mapped[str] = mapped_column(String(300))
    argv: Mapped[list] = mapped_column(default=list)
    cwd: Mapped[str] = mapped_column(default=".")
    timeout_seconds: Mapped[int]
    cancel_requested: Mapped[bool] = mapped_column(default=False)
    exit_code: Mapped[int | None]
    error_category: Mapped[str | None] = mapped_column(String(40))
    error_message: Mapped[str] = mapped_column(default="")
    output: Mapped[dict | None]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    cpu_seconds: Mapped[float | None]
    peak_memory_bytes: Mapped[int | None] = mapped_column(BigInteger)
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    estimated_cost_usd: Mapped[float | None]
    agent: Mapped[Agent | None] = relationship()
    __table_args__ = (
        CheckConstraint("kind IN ('agent','command')", "kind"),
        Index("ix_executions_org_created", "organization_id", "created_at"),
    )


class ExecutionLog(Base):
    __tablename__ = "execution_logs"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    execution_id: Mapped[uuid.UUID] = _fk("executions")
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    stream: Mapped[str] = mapped_column(String(10))
    message: Mapped[str]


class Artifact(Entity, Tenant, Base):
    """The exact patch a human reviews; the same bytes are what a pull request publishes."""

    __tablename__ = "execution_artifacts"
    run_id: Mapped[uuid.UUID] = _fk("orchestration_runs")
    kind: Mapped[str] = mapped_column(String(20))
    sha256: Mapped[str] = mapped_column(String(64))
    base_commit: Mapped[str] = mapped_column(String(64))
    content: Mapped[bytes]
    summary: Mapped[dict] = mapped_column(default=dict)


class Approval(Entity, Tenant, Base):
    __tablename__ = "approvals"
    kind: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="PENDING")
    project_id: Mapped[uuid.UUID] = _fk("projects")
    task_id: Mapped[uuid.UUID] = _fk("tasks")
    run_id: Mapped[uuid.UUID] = _fk("orchestration_runs")
    step_id: Mapped[uuid.UUID] = _fk("orchestration_steps")
    artifact_id: Mapped[uuid.UUID | None] = _fk("execution_artifacts", "SET NULL")
    title: Mapped[str] = mapped_column(String(300))
    details: Mapped[dict] = mapped_column(default=dict)
    decided_by: Mapped[uuid.UUID | None] = _fk("users", "SET NULL")
    decided_at: Mapped[datetime | None]
    comment: Mapped[str] = mapped_column(default="")
    __table_args__ = (
        CheckConstraint("status IN ('PENDING','APPROVED','REJECTED','CANCELLED')", "status"),
        Index("ix_approvals_org_status", "organization_id", "status"),
    )


# --- Platform -------------------------------------------------------------------------------------


class Job(Entity, Base):
    """Durable queue consumed with ``FOR UPDATE SKIP LOCKED``."""

    __tablename__ = "jobs"
    kind: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict]
    status: Mapped[str] = mapped_column(String(20), default="QUEUED")
    priority: Mapped[int] = mapped_column(default=2)
    run_at: Mapped[datetime] = mapped_column(default=utcnow)
    lease_until: Mapped[datetime | None]
    lease_token: Mapped[uuid.UUID | None]
    attempts: Mapped[int] = mapped_column(default=0)
    last_error: Mapped[str] = mapped_column(default="")
    correlation_id: Mapped[str] = mapped_column(String(64), default="")
    finished_at: Mapped[datetime | None]
    __table_args__ = (
        Index(
            "ix_jobs_claim",
            "priority",
            "run_at",
            postgresql_where=text("status IN ('QUEUED','RUNNING')"),
        ),
    )


class RuntimeHealth(Base):
    """Last result reported by a worker. The API has no access to the runtimes themselves."""

    __tablename__ = "runtime_health"
    runtime: Mapped[str] = mapped_column(String(40), primary_key=True)
    healthy: Mapped[bool]
    message: Mapped[str] = mapped_column(default="")
    checked_at: Mapped[datetime] = mapped_column(default=utcnow)


class AuditLog(Base):
    """Append only. Rows outlive the users and organizations they mention, so there are no foreign keys."""

    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    organization_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    actor_id: Mapped[uuid.UUID | None]
    actor_type: Mapped[str] = mapped_column(String(20), default="user")
    action: Mapped[str] = mapped_column(String(80))
    target_type: Mapped[str] = mapped_column(String(40), default="")
    target_id: Mapped[str] = mapped_column(String(64), default="")
    data: Mapped[dict] = mapped_column(default=dict)
    request_id: Mapped[str] = mapped_column(String(64), default="")


class Notification(Entity, Tenant, Base):
    __tablename__ = "notifications"
    user_id: Mapped[uuid.UUID] = _fk("users")
    kind: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(300))
    link: Mapped[str] = mapped_column(String(300), default="")
    read_at: Mapped[datetime | None]
