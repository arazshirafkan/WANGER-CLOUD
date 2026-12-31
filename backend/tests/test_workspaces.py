import threading
import time
import uuid
from datetime import timedelta

import pytest

from app.db import session_scope
from app.models import RuntimeHealth, Workspace, utcnow
from app.runtime.paths import safe_relative_path
from app.services import workspaces
from app.worker import report_health
from tests.helpers import drain


@pytest.fixture
def ws(org):
    return org.workspace(org.project())


def run(org, ws, *argv, **extra):
    execution = org.ok("POST", f"/workspaces/{ws['id']}/commands", json={"argv": list(argv), **extra})
    drain()
    execution = org.get(f"/executions/{execution['id']}")
    logs = "\n".join(x["message"] for x in org.get(f"/executions/{execution['id']}/logs"))
    return execution, logs


def test_lifecycle(org, ws):
    path = f"/workspaces/{ws['id']}"
    assert len(ws["base_commit"]) == 40
    assert org.ok("POST", f"{path}/stop")["status"] == "STOPPING"
    drain()
    assert org.get(path)["status"] == "STOPPED"
    error = org.fails(409, "POST", f"{path}/commands", json={"argv": ["ls"]})
    assert error["code"] == "workspace_not_ready"
    assert org.ok("POST", f"{path}/start")["status"] == "READY"
    org.ok("POST", f"{path}/restart")
    drain()
    assert org.get(path)["status"] == "READY"
    org.ok("DELETE", path)
    drain()
    org.fails(404, "GET", path)
    with session_scope() as db:
        assert db.get(Workspace, uuid.UUID(ws["id"])).status == "DELETED"


def test_invalid_transitions_are_refused(org, ws):
    assert org.fails(409, "POST", f"/workspaces/{ws['id']}/start")["code"] == "invalid_transition"


def test_command_reports_output_exit_code_and_usage(org, ws):
    execution, logs = run(
        org, ws, "python3", "-c", "import sys; print('hi'); print('no', file=sys.stderr); sys.exit(3)"
    )
    assert (execution["status"], execution["exit_code"]) == ("FAILED", 3)
    assert set(logs.splitlines()) == {"hi", "no"}
    assert execution["cpu_seconds"] is not None and execution["peak_memory_bytes"] > 0
    assert org.get(f"/workspaces/{ws['id']}")["status"] == "READY"


def test_command_timeout(org, ws):
    started = time.monotonic()
    execution, _ = run(org, ws, "sleep", "30", timeout_seconds=1)
    assert execution["status"] == "TIMED_OUT"
    assert time.monotonic() - started < 10


def test_command_can_be_cancelled(org, ws):
    execution = org.ok("POST", f"/workspaces/{ws['id']}/commands", json={"argv": ["sleep", "30"]})
    worker = threading.Thread(target=drain)
    worker.start()
    path = f"/executions/{execution['id']}"
    for _ in range(100):
        if org.get(path)["status"] == "RUNNING":
            break
        time.sleep(0.05)
    assert org.get(f"/workspaces/{ws['id']}")["status"] == "RUNNING"
    org.ok("POST", f"{path}/cancel")
    worker.join(timeout=10)
    assert org.get(path)["status"] == "CANCELLED"


def test_output_is_limited(org, ws, settings):
    settings(max_output_bytes=1000)
    _, logs = run(org, ws, "python3", "-c", "print('x' * 80 + '\\n', end='') or [print('y' * 80) for _ in range(1000)]")
    assert len(logs) < 1300 and "Output limit" in logs


def test_worker_environment_is_not_passed_to_commands(org, ws, monkeypatch):
    monkeypatch.setenv("DATABASE_PASSWORD", "do-not-leak")
    _, logs = run(org, ws, "env")
    assert "WANGER_" not in logs and "do-not-leak" not in logs


def test_missing_command_is_a_failure_with_a_reason(org, ws):
    execution, _ = run(org, ws, "no-such-program")
    assert execution["status"] == "FAILED" and execution["exit_code"] in (127, 1)


@pytest.mark.parametrize(
    "path", ["/etc/passwd", "../x", "a/../../x", ".git/config", "a/.GIT/hooks", "", "a\\b", "x\x00"]
)
def test_unsafe_paths_are_refused(path):
    from app.errors import AppError

    with pytest.raises(AppError):
        safe_relative_path(path)


def test_working_directory_stays_inside_the_repository(org, ws):
    body = {"argv": ["ls"], "cwd": "../../.."}
    assert org.fails(400, "POST", f"/workspaces/{ws['id']}/commands", json=body)["code"] == "invalid_path"


def test_local_runtime_does_not_write_through_symlinks(org, ws, tmp_path):
    from app.runtime.base import RuntimeBackendError
    from app.runtime.registry import get_runtime, spec_for

    run(org, ws, "ln", "-s", str(tmp_path), "link")
    with session_scope() as db:
        spec = spec_for(db.get(Workspace, uuid.UUID(ws["id"])))
    with pytest.raises(RuntimeBackendError):
        get_runtime("local").write_file(spec, "link/evil", b"x")
    assert not list(tmp_path.iterdir())


def test_idle_workspaces_are_marked_and_then_stopped(org, ws):
    def age(minutes):
        with session_scope() as db:
            db.get(Workspace, uuid.UUID(ws["id"])).last_activity_at = utcnow() - timedelta(minutes=minutes)
        with session_scope() as db:
            workspaces.maintain(db)
        drain()
        return org.get(f"/workspaces/{ws['id']}")["status"]

    assert age(1) == "READY"
    assert age(20) == "IDLE"
    assert run(org, ws, "true")[0]["status"] == "SUCCEEDED"
    assert age(90) == "STOPPED"


def test_a_workspace_used_by_a_task_is_neither_stopped_nor_deleted(org, ws):
    task = org.task({"id": ws["project_id"]}, ws)
    assert org.fails(409, "POST", f"/workspaces/{ws['id']}/stop")["code"] == "workspace_in_use"
    with session_scope() as db:
        db.get(Workspace, uuid.UUID(ws["id"])).last_activity_at = utcnow() - timedelta(days=2)
    with session_scope() as db:
        workspaces.maintain(db)
    assert org.get(f"/workspaces/{ws['id']}")["status"] == "READY"
    org.ok("POST", f"/tasks/{task['id']}/cancel")
    org.ok("POST", f"/workspaces/{ws['id']}/stop")


def test_limits_and_switched_off_backends(org, ws, settings):
    body = {"project_id": ws["project_id"], "name": "x", "template": "python", "runtime": "local"}
    for runtime in ("google-cloud-shell", "oci-compute"):
        error = org.fails(400, "POST", "/workspaces", json={**body, "runtime": runtime})
        assert error["code"] == "runtime_not_available"
        health = org.get(f"/providers/{runtime}/health")
        assert health["healthy"] is False and health["message"]
    error = org.fails(400, "POST", "/workspaces", json={**body, "network_enabled": True})
    assert error["code"] == "egress_disabled"
    error = org.fails(400, "POST", "/workspaces", json={**body, "environment": {"K": "ghp_" + "a" * 36}})
    assert error["code"] == "secret_rejected"
    settings(max_workspaces_per_org=1)
    assert org.fails(429, "POST", "/workspaces", json=body)["code"] == "limit_exceeded"


def test_a_missing_branch_fails_the_workspace_with_a_reason(org):
    project = org.project()
    body = {"project_id": project["id"], "name": "x", "template": "python", "runtime": "local", "branch": "nope"}
    created = org.ok("POST", "/workspaces", json=body)
    drain()
    ws = org.get(f"/workspaces/{created['id']}")
    assert ws["status"] == "FAILED" and "nope" in ws["status_message"]
    org.ok("DELETE", f"/workspaces/{ws['id']}")


def test_project_context_is_kept_and_exported(org, ws, settings):
    project_id = ws["project_id"]
    org.agent("developer")
    org.agent("testing")
    org.ok("PATCH", f"/projects/{project_id}/context", json={"objective": "Say goodbye", "decisions": ["Use unittest"]})
    task = org.task({"id": project_id}, ws)
    drain()
    org.decide()
    context = org.get(f"/projects/{project_id}/context")
    assert context["objective"] == "Say goodbye"
    assert context["history"][0]["tests"] == "passed"
    export = org.get(f"/projects/{project_id}/export")
    assert export["tasks"][0]["title"] == task["title"]
    assert "def farewell" not in str(export), "an export holds no source code"
    error = org.fails(400, "PATCH", f"/projects/{project_id}/context", json={"objective": "ghp_" + "a" * 36})
    assert error["code"] == "secret_rejected"
    org.ok("DELETE", f"/projects/{project_id}/context/history")
    assert org.get(f"/projects/{project_id}/context")["history"] == []


def test_runtime_health_comes_from_a_worker_and_goes_stale(org):
    assert org.get("/providers/local/health")["message"].startswith("No worker")
    report_health()
    assert org.get("/providers/local/health")["healthy"] is True
    with session_scope() as db:
        db.get(RuntimeHealth, "local").checked_at = utcnow() - timedelta(minutes=5)
    assert org.get("/providers/local/health")["healthy"] is False
