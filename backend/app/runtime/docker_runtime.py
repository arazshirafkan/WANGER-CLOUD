"""Isolated runtime: one Docker volume per workspace, one hardened throwaway container per command.

Nothing runs between commands, so an idle workspace costs disk only. Containers get no Docker socket,
no host mounts, no capabilities, a read-only root filesystem, a non-root user and, by default, no
network.
"""

import io
import tarfile
import threading
import time
from functools import cached_property

import docker
from docker.errors import APIError, DockerException, NotFound

from app.config import get_settings
from app.runtime.base import (
    ExecRequest,
    ExecResult,
    RuntimeBackendError,
    RuntimeCapabilities,
    WorkspaceSpec,
)
from app.runtime.paths import safe_relative_path
from app.states import ExecutionStatus

UID = 10001
MOUNT = "/workspace"
LABEL = "cloud.wanger.workspace"
DEADLINE = "cloud.wanger.deadline"


class DockerRuntime:
    @cached_property
    def client(self) -> docker.DockerClient:
        try:
            return docker.from_env(timeout=60)
        except DockerException as exc:
            raise RuntimeBackendError("Docker is not reachable") from exc

    def capabilities(self) -> RuntimeCapabilities:
        enabled = get_settings().enable_docker_runtime
        return RuntimeCapabilities(
            id="docker",
            name="Docker host",
            status="available" if enabled else "disabled",
            operations=("create", "execute", "stop", "delete"),
            isolation="One volume per workspace and one hardened container per command (shared host kernel).",
            authentication="Docker API access held by the worker only",
            resource_limits="CPU, memory and process count are enforced. Disk is measured, not capped.",
            persistence="Files persist in a named volume until the workspace is deleted. Processes do not.",
            network="None by default. Outbound access needs an operator setting and an administrator.",
            idle_timeout="Set by WANGER_IDLE_STOP_AFTER_MINUTES. Idle workspaces use no CPU or memory.",
            pricing="Free software. You pay for the host, if it is not your own.",
            free_tier="Not applicable",
            security_notes="Containers share the host kernel. Use a dedicated host, never a production one.",
            blocked_reason="" if enabled else "Set WANGER_ENABLE_DOCKER_RUNTIME=true to enable it.",
        )

    def health(self) -> tuple[bool, str]:
        try:
            info = self.client.version()
        except (DockerException, RuntimeBackendError, OSError):
            self.__dict__.pop("client", None)
            return False, "Docker is not reachable from this process"
        return True, f"Docker {info.get('Version', '')} is reachable"

    @staticmethod
    def _volume(spec: WorkspaceSpec) -> str:
        return f"wanger-ws-{spec.workspace_id}"

    def _ensure_image(self, image: str) -> None:
        try:
            self.client.images.get(image)
        except NotFound:
            self.client.images.pull(image)

    def _container(self, spec: WorkspaceSpec, command: list[str], **overrides):
        options = {
            "image": spec.image,
            "entrypoint": [],
            "command": command,
            "working_dir": f"{MOUNT}/repo",
            "user": f"{UID}:{UID}",
            "environment": {
                "HOME": f"{MOUNT}/home",
                "LANG": "C.UTF-8",
                "PYTHONDONTWRITEBYTECODE": "1",
                **spec.environment,
            },
            "volumes": {self._volume(spec): {"bind": MOUNT, "mode": "rw"}},
            "network_mode": "bridge" if spec.network_enabled else "none",
            "read_only": True,
            "tmpfs": {"/tmp": "rw,nosuid,nodev,size=256m"},  # noqa: S108 - inside the container
            "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges:true"],
            "nano_cpus": int(spec.cpu_limit * 1_000_000_000),
            "mem_limit": f"{spec.memory_limit_mb}m",
            "memswap_limit": f"{spec.memory_limit_mb}m",
            "pids_limit": spec.pids_limit,
            "init": True,
            "log_config": {"type": "json-file", "config": {"max-size": "5m", "max-file": "1"}},
            "labels": {LABEL: str(spec.workspace_id)},
        }
        return self.client.containers.create(**{**options, **overrides})

    def _with_helper(self, spec: WorkspaceSpec, action):
        """Copy files through a container that is created but never started."""
        try:
            container = self._container(spec, ["true"])
            try:
                return action(container)
            finally:
                container.remove(force=True)
        except (DockerException, OSError) as exc:
            raise RuntimeBackendError(f"Docker file operation failed: {_explain(exc)}") from exc

    def create(self, spec: WorkspaceSpec, repo_tar: bytes) -> None:
        self.delete(spec)
        try:
            self._ensure_image(spec.image)
            self.client.volumes.create(self._volume(spec), labels={LABEL: str(spec.workspace_id)})
        except (DockerException, OSError) as exc:
            raise RuntimeBackendError(f"Workspace storage could not be created: {_explain(exc)}") from exc
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as out:
            for name in ("repo", "home"):
                out.addfile(_owned(tarfile.TarInfo(name), tarfile.DIRTYPE, 0o755))
            with tarfile.open(fileobj=io.BytesIO(repo_tar)) as source:
                for member in source:
                    member.name = f"repo/{member.name.removeprefix('./')}"
                    if member.name.rstrip("/.") == "repo":
                        continue
                    data = source.extractfile(member) if member.isreg() else None
                    out.addfile(_owned(member), data)
        self._with_helper(spec, lambda c: c.put_archive(MOUNT, buffer.getvalue()))

    def halt(self, spec: WorkspaceSpec) -> None:
        try:
            for container in self._containers(f"{LABEL}={spec.workspace_id}"):
                container.remove(force=True)
        except (DockerException, OSError) as exc:
            raise RuntimeBackendError(f"Containers could not be stopped: {_explain(exc)}") from exc

    def delete(self, spec: WorkspaceSpec) -> None:
        self.halt(spec)
        try:
            self.client.volumes.get(self._volume(spec)).remove(force=True)
        except NotFound:
            pass
        except (DockerException, OSError) as exc:
            raise RuntimeBackendError(f"Volume could not be removed: {_explain(exc)}") from exc

    def execute(self, spec: WorkspaceSpec, request: ExecRequest) -> ExecResult:
        cwd = safe_relative_path(request.cwd, allow_root=True)
        try:
            self.client.volumes.get(self._volume(spec))  # Docker would silently create a missing one
            container = self._container(
                spec,
                list(request.argv),
                working_dir=f"{MOUNT}/repo/{cwd}",
                name=f"wanger-exec-{request.execution_id}",
                labels={
                    LABEL: str(spec.workspace_id),
                    DEADLINE: str(int(time.time()) + request.timeout_seconds + 30),
                },
            )
        except NotFound as exc:
            raise RuntimeBackendError("Workspace storage or image is missing") from exc
        except (DockerException, OSError) as exc:
            raise RuntimeBackendError(f"Container could not be created: {_explain(exc)}") from exc
        try:
            return self._run(container, request)
        except (DockerException, OSError) as exc:
            raise RuntimeBackendError(f"Execution was interrupted: {_explain(exc)}") from exc
        finally:
            try:
                container.remove(force=True)
            except (DockerException, OSError):
                pass  # cleanup_orphans removes it after its deadline

    def _run(self, container, request: ExecRequest) -> ExecResult:
        output = container.attach(stdout=True, stderr=True, stream=True, demux=True)

        def pump() -> None:
            try:
                for out, err in output:
                    if out:
                        request.on_output("stdout", out)
                    if err:
                        request.on_output("stderr", err)
            except (DockerException, OSError, ValueError):
                pass  # the stream closes when the container is killed

        reader = threading.Thread(target=pump, daemon=True)
        reader.start()
        started = time.monotonic()
        try:
            container.start()
        except APIError as exc:
            request.on_output("stderr", f"{request.argv[0]}: {_explain(exc)}\n".encode())
            return ExecResult(ExecutionStatus.FAILED, 127, 0, message="Command could not be started")

        status = None
        cpu_ns = memory = 0
        next_sample = 0.0
        while True:
            container.reload()
            if container.status in ("exited", "dead"):
                break
            now = time.monotonic()
            if now >= next_sample:
                sample = container.stats(stream=False, one_shot=True)
                cpu_ns = max(cpu_ns, sample.get("cpu_stats", {}).get("cpu_usage", {}).get("total_usage", 0))
                stats = sample.get("memory_stats", {})
                memory = max(memory, stats.get("max_usage", 0), stats.get("usage", 0))
                next_sample = now + 1
            if status is None:
                if now - started > request.timeout_seconds:
                    status = ExecutionStatus.TIMED_OUT
                elif request.should_cancel():
                    status = ExecutionStatus.CANCELLED
                if status:
                    container.kill()
            time.sleep(0.1)
        duration = int((time.monotonic() - started) * 1000)
        reader.join(timeout=5)
        state = container.attrs["State"]
        code = state["ExitCode"]
        message = ""
        if status is None:
            status = ExecutionStatus.SUCCEEDED if code == 0 else ExecutionStatus.FAILED
            if state.get("OOMKilled"):
                message = "The command exceeded the workspace memory limit"
        return ExecResult(
            status,
            code,
            duration,
            cpu_seconds=round(cpu_ns / 1e9, 3) if cpu_ns else None,
            peak_memory_bytes=memory or None,
            message=message,
        )

    def write_file(self, spec: WorkspaceSpec, path: str, content: bytes) -> None:
        clean = safe_relative_path(path)
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as archive:
            parts = clean.split("/")
            for depth in range(1, len(parts)):
                directory = tarfile.TarInfo("/".join(parts[:depth]))
                archive.addfile(_owned(directory, tarfile.DIRTYPE, 0o755))
            entry = _owned(tarfile.TarInfo(clean), mode=0o644)
            entry.size = len(content)
            entry.mtime = int(time.time())
            archive.addfile(entry, io.BytesIO(content))
        self._with_helper(spec, lambda c: c.put_archive(f"{MOUNT}/repo", buffer.getvalue()))

    def delete_file(self, spec: WorkspaceSpec, path: str) -> None:
        import uuid

        request = ExecRequest(uuid.uuid4(), ["rm", "-f", "--", safe_relative_path(path)], timeout_seconds=30)
        result = self.execute(spec, request)
        if result.status != ExecutionStatus.SUCCEEDED:
            raise RuntimeBackendError("File could not be deleted")

    def export_repo(self, spec: WorkspaceSpec, max_bytes: int) -> bytes:
        def read(container) -> bytes:
            stream, _ = container.get_archive(f"{MOUNT}/repo/.")
            buffer = bytearray()
            for chunk in stream:
                buffer += chunk
                if len(buffer) > max_bytes:
                    raise RuntimeBackendError("Workspace is larger than the export limit")
            return bytes(buffer)

        return self._with_helper(spec, read)

    def _containers(self, label: str):
        return self.client.containers.list(all=True, filters={"label": label}, ignore_removed=True)

    def cleanup_orphans(self) -> int:
        removed = 0
        try:
            for container in self._containers(DEADLINE):
                if int(container.labels.get(DEADLINE, "0")) < time.time():
                    container.remove(force=True)
                    removed += 1
        except (DockerException, OSError) as exc:
            raise RuntimeBackendError(f"Orphan cleanup failed: {_explain(exc)}") from exc
        return removed


def _owned(info: tarfile.TarInfo, kind: bytes | None = None, mode: int | None = None) -> tarfile.TarInfo:
    info.uid = info.gid = UID
    info.uname = info.gname = ""
    if kind:
        info.type = kind
    if mode:
        info.mode = mode
    return info


def _explain(exc: Exception) -> str:
    return str(getattr(exc, "explanation", None) or exc)[:300]
