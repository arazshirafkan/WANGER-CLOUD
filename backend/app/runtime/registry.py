from functools import lru_cache

from app.errors import AppError
from app.runtime.base import RuntimeBackend, WorkspaceSpec
from app.runtime.declared import GOOGLE_CLOUD_SHELL, OCI_COMPUTE
from app.runtime.docker_runtime import DockerRuntime
from app.runtime.local_runtime import LocalRuntime


@lru_cache
def runtimes() -> dict[str, RuntimeBackend]:
    backends = (DockerRuntime(), LocalRuntime(), GOOGLE_CLOUD_SHELL, OCI_COMPUTE)
    return {b.capabilities().id: b for b in backends}


def get_runtime(runtime_id: str) -> RuntimeBackend:
    """Return an enabled backend, or raise."""
    backend = runtimes().get(runtime_id)
    if not backend:
        raise AppError("Unknown runtime", code="unknown_runtime")
    capabilities = backend.capabilities()
    if capabilities.status != "available":
        raise AppError(
            f"{capabilities.name} is not available. {capabilities.blocked_reason}",
            code="runtime_not_available",
        )
    return backend


def spec_for(workspace) -> WorkspaceSpec:
    return WorkspaceSpec(
        workspace_id=workspace.id,
        image=workspace.template.spec["image"],
        cpu_limit=workspace.cpu_limit,
        memory_limit_mb=workspace.memory_limit_mb,
        pids_limit=workspace.pids_limit,
        network_enabled=workspace.network_enabled,
        environment=workspace.environment,
    )
