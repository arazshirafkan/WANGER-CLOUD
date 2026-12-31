"""Isolation checks against a real Docker daemon. Skipped when none is reachable."""

import json
import threading
import time
import uuid

import pytest

from app.runtime.base import ExecRequest, RuntimeBackendError, WorkspaceSpec
from app.runtime.docker_runtime import DockerRuntime
from app.states import ExecutionStatus
from tests.helpers import drain

IMAGE = "python:3.13-slim"
runtime = DockerRuntime()
pytestmark = [
    pytest.mark.docker,
    pytest.mark.skipif(not runtime.health()[0], reason="Docker is not reachable"),
]


@pytest.fixture(scope="module")
def specs():
    made = [WorkspaceSpec(uuid.uuid4(), IMAGE, 1.0, 256, 64) for _ in range(2)]
    import io
    import tarfile

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        entry = tarfile.TarInfo("hello.txt")
        entry.size = 2
        archive.addfile(entry, io.BytesIO(b"hi"))
    for spec in made:
        runtime.create(spec, buffer.getvalue())
    yield made
    for spec in made:
        runtime.delete(spec)


def execute(spec, *argv, timeout=20, should_cancel=lambda: False):
    output = {"stdout": b"", "stderr": b""}

    def collect(stream, chunk):
        output[stream] += chunk

    request = ExecRequest(uuid.uuid4(), argv, timeout_seconds=timeout, on_output=collect, should_cancel=should_cancel)
    result = runtime.execute(spec, request)
    return result, output["stdout"].decode(), output["stderr"].decode()


def python(spec, code, **kw):
    return execute(spec, "python", "-c", code, **kw)


def test_container_is_hardened(specs):
    code = """
import json, os, socket
def attempt(action):
    try:
        action(); return "allowed"
    except OSError:
        return "refused"
status = dict(l.split(":", 1) for l in open("/proc/self/status").read().splitlines())
print(json.dumps({
    "uid": os.getuid(),
    "capabilities": int(status["CapEff"].strip(), 16) | int(status["CapBnd"].strip(), 16),
    "no_new_privs": status["NoNewPrivs"].strip(),
    "root_write": attempt(lambda: open("/usr/evil", "w")),
    "socket": os.path.exists("/var/run/docker.sock"),
    "network": attempt(lambda: socket.create_connection(("1.1.1.1", 53), 2)),
    "interfaces": [n for _, n in socket.if_nameindex()],
    "workspace_write": attempt(lambda: open("/workspace/repo/ok", "w")),
    "environment": sorted(os.environ),
}))
"""
    result, out, err = python(specs[0], code)
    assert result.status == ExecutionStatus.SUCCEEDED, err
    found = json.loads(out)
    assert found["uid"] == 10001
    assert found["capabilities"] == 0
    assert found["no_new_privs"] == "1"
    assert found["root_write"] == found["network"] == "refused"
    assert found["interfaces"] == ["lo"]
    assert found["workspace_write"] == "allowed"
    assert found["socket"] is False
    assert not [k for k in found["environment"] if k.startswith("WANGER")]


def test_one_workspace_cannot_see_another(specs):
    execute(specs[0], "sh", "-c", "echo private > only-here")
    result, out, _ = execute(specs[1], "sh", "-c", "ls; ls /workspace; ls /workspace/..")
    assert result.status == ExecutionStatus.SUCCEEDED
    assert "only-here" not in out and str(specs[0].workspace_id) not in out


def test_memory_limit_is_enforced(specs):
    result, _, _ = python(specs[0], "x = bytearray(600 * 1024 * 1024); print('survived')")
    assert result.status == ExecutionStatus.FAILED
    assert "memory limit" in result.message


def test_process_limit_is_enforced(specs):
    code = """
import subprocess
try:
    procs = [subprocess.Popen(["sleep", "5"]) for _ in range(200)]
    print("unlimited")
except OSError:
    print("stopped")
"""
    _, out, _ = python(specs[0], code)
    assert out.strip() == "stopped"


def test_timeout_and_cancel_remove_the_container(specs):
    result, _, _ = execute(specs[0], "sleep", "60", timeout=1)
    assert result.status == ExecutionStatus.TIMED_OUT
    stop = threading.Event()
    threading.Timer(1, stop.set).start()
    started = time.monotonic()
    result, _, _ = execute(specs[0], "sleep", "60", should_cancel=stop.is_set)
    assert result.status == ExecutionStatus.CANCELLED and time.monotonic() - started < 15
    left = runtime.client.containers.list(
        all=True, filters={"label": f"cloud.wanger.workspace={specs[0].workspace_id}"}
    )
    assert left == []


def test_files_round_trip_and_usage_is_measured(specs):
    runtime.write_file(specs[0], "deep/dir/file.txt", b"content")
    result, out, _ = python(specs[0], "print(open('deep/dir/file.txt').read()); sum(range(30_000_000))")
    assert out.strip() == "content"
    assert result.cpu_seconds and result.peak_memory_bytes
    runtime.delete_file(specs[0], "deep/dir/file.txt")
    assert execute(specs[0], "test", "-e", "deep/dir/file.txt")[0].exit_code == 1
    assert b"hello.txt" in runtime.export_repo(specs[0], 10_000_000)
    with pytest.raises(RuntimeBackendError):
        runtime.export_repo(specs[0], 100)


def test_a_planted_symlink_cannot_reach_the_host(specs, tmp_path):
    execute(specs[1], "ln", "-s", str(tmp_path), "escape")
    try:
        runtime.write_file(specs[1], "escape/evil", b"x")
    except RuntimeBackendError:
        pass
    assert list(tmp_path.iterdir()) == []


def test_orphans_are_removed_after_their_deadline(specs):
    container = runtime._container(
        specs[0],
        ["sleep", "60"],
        labels={"cloud.wanger.workspace": str(specs[0].workspace_id), "cloud.wanger.deadline": "1"},
    )
    container.start()
    assert runtime.cleanup_orphans() >= 1


def test_missing_storage_is_an_error_not_an_empty_workspace():
    with pytest.raises(RuntimeBackendError):
        execute(WorkspaceSpec(uuid.uuid4(), IMAGE, 1, 128, 32), "true")


def test_full_workflow_in_containers(org, settings):
    project = org.project(test_command=["python", "-m", "unittest", "discover"])
    ws = org.workspace(project, runtime="docker")
    org.agent("developer", "a", ["quota_exhausted"], priority=1)
    org.agent("developer", "b")
    org.agent("testing")
    task = org.task(project, ws)
    drain()
    assert org.status(task) == "WAITING_FOR_APPROVAL"
    assert org.steps(task)["testing"]["data"]["test"]["status"] == "passed"
    assert org.get("/approvals")[0]["details"]["files"] == ["greeting.py", "test_farewell.py"]
    org.decide()
    org.ok("DELETE", f"/workspaces/{ws['id']}")
    drain()
    names = [v.name for v in runtime.client.volumes.list()]
    assert f"wanger-ws-{ws['id']}" not in names
