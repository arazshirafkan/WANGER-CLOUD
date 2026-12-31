"""Development runtime: plain subprocesses in a per-workspace directory.

This provides **no isolation boundary**. Commands run as the worker's own user. It is disabled by
default, refused in production, and exists for machines without Docker.
"""

import io
import os
import shutil
import signal
import subprocess
import tarfile
import threading
import time
from pathlib import Path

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


class LocalRuntime:
    def __init__(self) -> None:
        self.root = (get_settings().data_dir / "local-workspaces").resolve()

    def capabilities(self) -> RuntimeCapabilities:
        enabled = get_settings().enable_local_runtime
        return RuntimeCapabilities(
            id="local",
            name="Local process (development only)",
            status="available" if enabled else "disabled",
            operations=("create", "execute", "stop", "delete"),
            isolation="None. Commands run as the worker's operating system user.",
            authentication="None",
            resource_limits="Address space and CPU time via prlimit where available. No process or disk limit.",
            persistence="A directory under the data path, kept until the workspace is deleted.",
            network="Unrestricted host network",
            idle_timeout="Set by WANGER_IDLE_STOP_AFTER_MINUTES",
            pricing="Free. Uses your own machine.",
            free_tier="Not applicable",
            security_notes="Use only with code you trust. Cannot be enabled in production.",
            blocked_reason="" if enabled else "Set WANGER_ENABLE_LOCAL_RUNTIME=true to enable it.",
        )

    def health(self) -> tuple[bool, str]:
        try:
            self.root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return False, f"Data directory is not writable: {exc.strerror}"
        return True, "Data directory is writable"

    def _repo(self, spec: WorkspaceSpec) -> Path:
        return self.root / str(spec.workspace_id) / "repo"

    def _target(self, spec: WorkspaceSpec, path: str) -> Path:
        """Resolve symlinks as well, so a link inside the repository cannot point a write outside it."""
        repo = self._repo(spec).resolve()
        target = repo / safe_relative_path(path, allow_root=True)
        if not target.parent.resolve().is_relative_to(repo) and target != repo:
            raise RuntimeBackendError("Path escapes the workspace")
        if target.is_symlink() or not target.resolve().is_relative_to(repo):
            raise RuntimeBackendError("Path escapes the workspace")
        return target

    def create(self, spec: WorkspaceSpec, repo_tar: bytes) -> None:
        self.delete(spec)
        repo = self._repo(spec)
        repo.mkdir(parents=True)
        (repo.parent / "home").mkdir()
        with tarfile.open(fileobj=io.BytesIO(repo_tar)) as archive:
            archive.extractall(repo, filter="data")

    def delete(self, spec: WorkspaceSpec) -> None:
        shutil.rmtree(self.root / str(spec.workspace_id), ignore_errors=True)

    def halt(self, spec: WorkspaceSpec) -> None:
        """Processes belong to the worker thread that started them and end with their execution."""

    def execute(self, spec: WorkspaceSpec, request: ExecRequest) -> ExecResult:
        repo = self._repo(spec)
        if not repo.is_dir():
            raise RuntimeBackendError("Workspace directory is missing")
        env = {
            "PATH": os.environ.get("PATH", os.defpath),
            "HOME": str(repo.parent / "home"),
            "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            **spec.environment,
        }
        argv = list(request.argv)
        if prlimit := shutil.which("prlimit"):
            memory = spec.memory_limit_mb * 1024 * 1024
            argv = [prlimit, f"--as={memory}", f"--cpu={request.timeout_seconds}", "--core=0", *argv]
        started = time.monotonic()
        try:
            process = subprocess.Popen(
                argv,
                cwd=self._target(spec, request.cwd),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
        except OSError as exc:
            request.on_output("stderr", f"{request.argv[0]}: {exc.strerror}\n".encode())
            return ExecResult(ExecutionStatus.FAILED, 127, 0, message="Command could not be started")

        def pump(stream: str, pipe) -> None:
            while chunk := pipe.read1(8192):
                request.on_output(stream, chunk)

        readers = [
            threading.Thread(target=pump, args=("stdout", process.stdout), daemon=True),
            threading.Thread(target=pump, args=("stderr", process.stderr), daemon=True),
        ]
        for reader in readers:
            reader.start()

        status = None
        while True:
            pid, wait_status, usage = os.wait4(process.pid, os.WNOHANG)
            if pid:
                break
            if status is None:
                if time.monotonic() - started > request.timeout_seconds:
                    status = ExecutionStatus.TIMED_OUT
                elif request.should_cancel():
                    status = ExecutionStatus.CANCELLED
                if status:
                    self._kill(process.pid)
            time.sleep(0.05)
        process.returncode = code = os.waitstatus_to_exitcode(wait_status)
        self._kill(process.pid)  # background children in the same session
        for reader in readers:
            reader.join(timeout=5)
        if status is None:
            status = ExecutionStatus.SUCCEEDED if code == 0 else ExecutionStatus.FAILED
        return ExecResult(
            status,
            code,
            int((time.monotonic() - started) * 1000),
            cpu_seconds=round(usage.ru_utime + usage.ru_stime, 3),
            peak_memory_bytes=usage.ru_maxrss * 1024,
        )

    @staticmethod
    def _kill(pgid: int) -> None:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass

    def write_file(self, spec: WorkspaceSpec, path: str, content: bytes) -> None:
        target = self._target(spec, path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    def delete_file(self, spec: WorkspaceSpec, path: str) -> None:
        self._target(spec, path).unlink(missing_ok=True)

    def export_repo(self, spec: WorkspaceSpec, max_bytes: int) -> bytes:
        repo = self._repo(spec)
        if not repo.is_dir():
            raise RuntimeBackendError("Workspace directory is missing")
        size = sum(f.lstat().st_size for f in repo.rglob("*") if f.is_file() and not f.is_symlink())
        if size > max_bytes:
            raise RuntimeBackendError("Workspace is larger than the export limit")
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as archive:
            archive.add(repo, arcname=".")
        return buffer.getvalue()

    def cleanup_orphans(self) -> int:
        return 0
