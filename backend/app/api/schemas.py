import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Email = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_lower=True, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"),
]
Role = Literal["admin", "developer", "reviewer", "viewer"]
AnyRole = Literal["owner", "admin", "developer", "reviewer", "viewer"]
Argv = Annotated[list[Annotated[str, Field(max_length=4000)]], Field(max_length=100)]


class In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Entity(Out):
    id: uuid.UUID
    created_at: datetime


# Identity


class RegisterIn(In):
    email: Email
    password: str = Field(min_length=12, max_length=200)
    display_name: Name
    organization_name: Name | None = None
    invitation: str | None = Field(default=None, max_length=200)


class LoginIn(In):
    email: Email
    password: str = Field(max_length=200)
    # Browsers keep the default and get an HttpOnly cookie. API clients ask for a token.
    token: bool = False


class UserOut(Entity):
    email: str
    display_name: str
    locale: str


class MembershipOut(BaseModel):
    organization_id: uuid.UUID
    organization_name: str
    role: str
    permissions: list[str]


class MeOut(BaseModel):
    user: UserOut
    memberships: list[MembershipOut]


class SessionOut(BaseModel):
    me: MeOut
    token: str | None = None


class MeUpdate(In):
    display_name: Name | None = None
    locale: Literal["en", "fa"] | None = None


class PasswordIn(In):
    current_password: str = Field(max_length=200)
    new_password: str = Field(min_length=12, max_length=200)


class InviteIn(In):
    email: Email
    role: Role


class RoleIn(In):
    role: AnyRole


class MemberOut(BaseModel):
    user_id: uuid.UUID
    display_name: str
    email: str
    role: str


class OrgUpdate(In):
    name: Name | None = None
    require_independent_approval: bool | None = None


# Projects


class ProjectIn(In):
    name: Name
    description: str = Field(default="", max_length=4000)
    visibility: Literal["organization", "restricted"] = "organization"
    repository_id: uuid.UUID | None = None
    branch: str | None = Field(default=None, max_length=200)
    test_command: Argv = []
    allow_external_agents: bool = False


class ProjectUpdate(In):
    name: Name | None = None
    description: str | None = Field(default=None, max_length=4000)
    visibility: Literal["organization", "restricted"] | None = None
    repository_id: uuid.UUID | None = None
    branch: str | None = Field(default=None, max_length=200)
    test_command: Argv | None = None
    allow_external_agents: bool | None = None


class RepositoryOut(Entity):
    connection_id: uuid.UUID
    full_name: str
    default_branch: str
    private: bool


class ProjectOut(Entity):
    name: str
    description: str
    visibility: str
    repository: RepositoryOut | None
    branch: str
    test_command: list[str]
    allow_external_agents: bool
    archived_at: datetime | None


class ProjectMemberIn(In):
    user_id: uuid.UUID
    role: AnyRole


Notes = Annotated[list[Annotated[str, Field(max_length=2000)]], Field(max_length=100)]


class ContextIn(In):
    objective: str | None = Field(default=None, max_length=8000)
    decisions: Notes | None = None
    blockers: Notes | None = None
    file_references: Notes | None = None


class ContextOut(Out):
    objective: str
    decisions: list
    blockers: list
    file_references: list
    history: list
    updated_at: datetime


# Repositories


class ConnectionIn(In):
    provider: Literal["github", "mock"]
    token: str | None = Field(default=None, min_length=10, max_length=500)
    allow_push: bool = False


class ConnectionUpdate(In):
    allow_push: bool


class ConnectionOut(Entity):
    provider: str
    account_login: str
    allow_push: bool
    status: str
    last_checked_at: datetime | None


class RepositoryIn(In):
    connection_id: uuid.UUID
    full_name: str = Field(max_length=250)


# Workspaces


class WorkspaceIn(In):
    project_id: uuid.UUID
    name: Name
    template: str = Field(max_length=60)
    runtime: str = Field(default="docker", max_length=40)
    branch: str | None = Field(default=None, max_length=200)
    cpu_limit: float | None = Field(default=None, gt=0, le=8)
    memory_limit_mb: int | None = Field(default=None, ge=128, le=16384)
    network_enabled: bool = False
    environment: dict[
        Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,99}$")],
        Annotated[str, Field(max_length=4000)],
    ] = Field(default={}, max_length=50)


class WorkspaceUpdate(In):
    name: Name | None = None
    cpu_limit: float | None = Field(default=None, gt=0, le=8)
    memory_limit_mb: int | None = Field(default=None, ge=128, le=16384)


class WorkspaceOut(Entity):
    project_id: uuid.UUID
    owner_id: uuid.UUID | None
    name: str
    branch: str
    base_commit: str
    runtime: str
    status: str
    status_message: str
    cpu_limit: float
    memory_limit_mb: int
    pids_limit: int
    network_enabled: bool
    environment: dict
    disk_bytes: int | None
    active_seconds: float
    last_activity_at: datetime
    project_name: str = ""
    repository_name: str = ""
    template_name: str = ""


class TemplateOut(Entity):
    slug: str
    version: int
    name: str
    spec: dict


class CommandIn(In):
    argv: Annotated[list[Annotated[str, Field(max_length=20_000)]], Field(min_length=1, max_length=100)]
    cwd: str = Field(default=".", max_length=500)
    timeout_seconds: int | None = Field(default=None, ge=1)


# Agents


class AgentIn(In):
    name: Name
    category: str
    provider: str
    model: str = Field(min_length=1, max_length=120)
    capabilities: list[str] | None = None
    permissions: list[str] | None = None
    data_boundary: Literal["internal", "external"] | None = None
    billing: Literal["free", "paid", "unknown"] | None = None
    acknowledge_costs: bool = False
    config: dict[str, Any] = {}
    credential: str | None = Field(default=None, min_length=4, max_length=500)
    priority: int = Field(default=100, ge=0, le=1000)
    timeout_seconds: int = Field(default=120, ge=1, le=900)
    max_concurrency: int = Field(default=1, ge=1, le=20)
    context_limit_chars: int = Field(default=60_000, ge=1000, le=4_000_000)
    daily_execution_limit: int | None = Field(default=None, ge=1)


class AgentUpdate(In):
    name: Name | None = None
    enabled: bool | None = None
    priority: int | None = Field(default=None, ge=0, le=1000)
    timeout_seconds: int | None = Field(default=None, ge=1, le=900)
    max_concurrency: int | None = Field(default=None, ge=1, le=20)
    daily_execution_limit: int | None = Field(default=None, ge=1)
    credential: str | None = Field(default=None, min_length=4, max_length=500)
    clear_quota: bool = False


class AgentOut(Entity):
    name: str
    category: str
    provider: str
    model: str
    capabilities: list[str]
    permissions: list[str]
    data_boundary: str
    billing: str
    config: dict
    has_credential: bool = False
    enabled: bool
    priority: int
    timeout_seconds: int
    max_concurrency: int
    context_limit_chars: int
    daily_execution_limit: int | None
    health_status: str
    health_message: str
    health_checked_at: datetime | None
    quota_status: str = "UNKNOWN"
    quota_exhausted_until: datetime | None
    quota_message: str
    last_execution_at: datetime | None
    executions_today: int = 0


# Tasks


class TaskIn(In):
    project_id: uuid.UUID
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    description: str = Field(default="", max_length=20_000)
    workspace_id: uuid.UUID | None = None
    workflow: str = "standard"
    priority: int = Field(default=2, ge=0, le=4)
    depends_on: list[uuid.UUID] = Field(default=[], max_length=50)
    file_references: Notes = []
    assigned_agents: dict[str, uuid.UUID] = {}
    submit: bool = False


class TaskUpdate(In):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)] | None = None
    description: str | None = Field(default=None, max_length=20_000)
    workspace_id: uuid.UUID | None = None
    workflow: str | None = None
    priority: int | None = Field(default=None, ge=0, le=4)
    depends_on: list[uuid.UUID] | None = Field(default=None, max_length=50)


class RetryIn(In):
    mode: Literal["resume", "restart"] = "resume"


class CommentIn(In):
    message: str = Field(min_length=1, max_length=4000)


class TaskOut(Entity):
    project_id: uuid.UUID
    workspace_id: uuid.UUID | None
    title: str
    description: str
    workflow: str
    priority: int
    status: str
    status_reason: str
    file_references: list
    assigned_agents: dict
    updated_at: datetime
    project_name: str = ""
    depends_on: list[uuid.UUID] = []
    latest_run_id: uuid.UUID | None = None


class TaskEventOut(Entity):
    seq: int
    run_id: uuid.UUID | None
    step_id: uuid.UUID | None
    kind: str
    message: str
    data: dict
    actor_id: uuid.UUID | None


class StepOut(Out):
    id: uuid.UUID
    key: str
    kind: str
    position: int
    depends_on: list[str]
    category: str
    required_capabilities: list[str]
    status: str
    agent_id: uuid.UUID | None
    agent_name: str | None = None
    attempts: int
    data: dict
    result: dict | None
    error_category: str | None
    error_message: str
    started_at: datetime | None
    finished_at: datetime | None


class RunOut(Entity):
    task_id: uuid.UUID
    workspace_id: uuid.UUID | None
    number: int
    workflow: str
    status: str
    error_category: str | None
    error_message: str
    fix_cycles: int
    degraded: list
    finished_at: datetime | None
    pull_request: dict | None
    steps: list[StepOut]
    task_title: str = ""
    project_id: uuid.UUID | None = None


class AssignIn(In):
    agent_id: uuid.UUID


class PullRequestIn(In):
    branch: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=20_000)
    confirm: Literal[True]


class ExecutionOut(Entity):
    kind: str
    status: str
    project_id: uuid.UUID
    workspace_id: uuid.UUID | None
    task_id: uuid.UUID | None
    run_id: uuid.UUID | None
    step_id: uuid.UUID | None
    agent_id: uuid.UUID | None
    label: str
    argv: list
    cwd: str
    timeout_seconds: int
    cancel_requested: bool
    exit_code: int | None
    error_category: str | None
    error_message: str
    output: dict | None
    started_at: datetime | None
    finished_at: datetime | None
    duration_ms: int | None
    cpu_seconds: float | None
    peak_memory_bytes: int | None
    input_tokens: int | None
    output_tokens: int | None
    estimated_cost_usd: float | None


class LogOut(Out):
    id: int
    created_at: datetime
    stream: str
    message: str


class ApprovalOut(Entity):
    kind: str
    status: str
    project_id: uuid.UUID
    task_id: uuid.UUID
    run_id: uuid.UUID
    step_id: uuid.UUID
    title: str
    details: dict
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    comment: str
    patch_sha256: str | None = None
    patch: str | None = None


class DecisionIn(In):
    decision: Literal["approve", "request_changes", "reject"]
    comment: str = Field(default="", max_length=4000)


class NotificationOut(Entity):
    kind: str
    title: str
    link: str
    read_at: datetime | None


class AuditOut(Out):
    id: int
    created_at: datetime
    actor_id: uuid.UUID | None
    actor_type: str
    action: str
    target_type: str
    target_id: str
    data: dict
    request_id: str
