"""Runtime backend contract: where workspaces live and commands run."""

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Protocol

from app.states import ExecutionStatus


class RuntimeBackendError(Exception):
    """The runtime itself failed, as opposed to a command returning a non-zero exit code."""


class RuntimeNotAvailable(RuntimeBackendError):
    """The backend is declared but not connected or not enabled in this deployment."""


@dataclass(frozen=True)
class RuntimeCapabilities:
    """What a backend can do. Shown to users as is, so entries must be verifiable facts."""

    id: str
    name: str
    status: str  # available | disabled | blocked
    operations: tuple[str, ...]
    isolation: str
    authentication: str
    resource_limits: str
    persistence: str
    network: str
    idle_timeout: str
    pricing: str
    free_tier: str
    security_notes: str
    blocked_reason: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class WorkspaceSpec:
    workspace_id: uuid.UUID
    image: str
    cpu_limit: float
    memory_limit_mb: int
    pids_limit: int
    network_enabled: bool = False
    environment: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ExecRequest:
    execution_id: uuid.UUID
    argv: Sequence[str]
    cwd: str = "."
    timeout_seconds: int = 120
    on_output: Callable[[str, bytes], None] = lambda stream, chunk: None
    should_cancel: Callable[[], bool] = lambda: False


@dataclass(frozen=True)
class ExecResult:
    status: ExecutionStatus
    exit_code: int | None
    duration_ms: int
    cpu_seconds: float | None = None
    peak_memory_bytes: int | None = None
    message: str = ""


class RuntimeBackend(Protocol):
    def capabilities(self) -> RuntimeCapabilities: ...

    def health(self) -> tuple[bool, str]: ...

    def create(self, spec: WorkspaceSpec, repo_tar: bytes) -> None:
        """Provision storage and load ``repo_tar`` (paths relative to the repository root)."""

    def delete(self, spec: WorkspaceSpec) -> None:
        """Remove everything the workspace owns. Succeeds when it is already gone."""

    def halt(self, spec: WorkspaceSpec) -> None:
        """Kill any process still running for the workspace."""

    def execute(self, spec: WorkspaceSpec, request: ExecRequest) -> ExecResult: ...

    def write_file(self, spec: WorkspaceSpec, path: str, content: bytes) -> None: ...

    def delete_file(self, spec: WorkspaceSpec, path: str) -> None: ...

    def export_repo(self, spec: WorkspaceSpec, max_bytes: int) -> bytes:
        """Tar of the repository directory. The content is untrusted."""

    def cleanup_orphans(self) -> int:
        """Kill executions whose deadline passed, for example after a worker crash."""
