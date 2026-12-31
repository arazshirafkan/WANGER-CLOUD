"""Failure handling: every error category has a defined, bounded outcome."""

import uuid
from datetime import timedelta

import pytest

from app.db import session_scope
from app.models import Agent, Artifact, Execution, Job, utcnow
from app.services import jobs, orchestrator
from app.services.jobs import LeaseLost
from app.states import ExecutionStatus
from app.worker import Worker
from tests.helpers import drain


@pytest.fixture
def setup(org, settings):
    project = org.project()
    return project, org.workspace(project)


def test_transient_errors_are_retried_with_the_same_agent(org, setup):
    org.agent("developer", script=["rate_limited", "network"])
    org.agent("testing")
    task = org.task(*setup)
    drain()
    assert org.status(task) == "WAITING_FOR_APPROVAL"
    assert not org.events(task, "agent_handoff")
    retries = [e["data"]["category"] for e in org.events(task, "step_retry")]
    assert retries == ["RATE_LIMITED", "INFRASTRUCTURE"]


@pytest.mark.parametrize("failure", ["unavailable", "timeout", "invalid_output"])
def test_persistent_errors_move_to_another_agent_after_bounded_attempts(org, setup, failure):
    org.agent("developer", "a", [failure] * 20, priority=1)
    org.agent("developer", "b", priority=2)
    org.agent("testing")
    task = org.task(*setup)
    drain()
    assert org.status(task) == "WAITING_FOR_APPROVAL"
    assert org.steps(task)["development"]["agent_name"] == "b"
    calls = [e for e in org.get("/executions") if e["kind"] == "agent" and e["status"] != "SUCCEEDED"]
    assert len(calls) == 3


def test_retries_across_agents_have_a_total_limit(org, setup, settings):
    settings(max_attempts_per_step=4)
    for name in "abc":
        org.agent("developer", name, ["network"] * 50)
    task = org.task(*setup)
    drain()
    assert org.status(task) == "FAILED"
    assert org.steps(task)["development"]["attempts"] == 4
    assert org.run(task)["error_category"] == "INFRASTRUCTURE"


def test_rejected_credentials_mark_the_agent_unhealthy(org, setup):
    org.agent("developer", "a", ["authentication"], priority=1)
    org.agent("developer", "b", priority=2)
    org.agent("testing")
    task = org.task(*setup)
    drain()
    assert org.status(task) == "WAITING_FOR_APPROVAL"
    assert {a["name"]: a["health_status"] for a in org.get("/agents")}["a"] == "UNHEALTHY"


def test_failed_tests_go_back_to_the_developer_with_the_output(org, setup):
    org.agent("developer", script=["broken_code"])
    org.agent("testing")
    task = org.task(*setup)
    drain()
    assert org.status(task) == "WAITING_FOR_APPROVAL"
    run = org.run(task)
    assert run["fix_cycles"] == 1
    assert "AssertionError" in org.events(task, "fix_cycle")[0]["message"]
    assert org.steps(task)["testing"]["data"]["test"]["status"] == "passed"


def test_an_agent_cannot_talk_a_failed_test_into_passing(org, setup):
    """The mock testing agent never complains; the exit code still decides."""
    org.agent("developer", script=["broken_code"] * 9)
    org.agent("testing")
    task = org.task(*setup)
    drain()
    assert org.status(task) == "FAILED"
    assert org.run(task)["error_category"] == "TEST_FAILED"
    assert not org.get("/approvals")


def test_review_can_request_changes_once(org, setup):
    for category in ("architecture", "developer", "testing", "security"):
        org.agent(category)
    org.agent("review", script=["request_changes"])
    task = org.task(*setup, workflow="standard")
    drain()
    assert org.status(task) == "WAITING_FOR_APPROVAL"
    assert org.run(task)["fix_cycles"] == 1


def test_security_rejection_blocks_the_task(org, setup):
    org.team(security=["reject"])
    task = org.task(*setup, workflow="standard")
    drain()
    assert org.status(task) == "BLOCKED"
    assert org.run(task)["error_category"] == "SECURITY_REJECTED"
    assert not org.get("/approvals")


def test_agent_cannot_write_outside_the_repository(org, setup):
    org.agent("developer", script=["forbidden_path"])
    org.agent("testing")
    task = org.task(*setup)
    drain()
    assert org.status(task) == "BLOCKED"
    assert org.run(task)["error_category"] == "SECURITY_REJECTED"


def test_failover_never_picks_an_agent_without_the_needed_rights(org, setup):
    org.agent("developer", "a", ["quota_exhausted"], priority=1)
    org.agent("developer", "read-only", permissions=["workspace.read"])
    org.agent("review", "reviewer")
    task = org.task(*setup)
    drain()
    assert org.status(task) == "WAITING_FOR_AGENT"


def test_stand_in_from_another_category_is_reported_as_degraded(org, setup):
    org.agent("developer", "a", ["quota_exhausted"], priority=1)
    org.agent(
        "devops", "ops", capabilities=["devops", "code_generation"], permissions=["workspace.read", "workspace.write"]
    )
    org.agent("testing")
    task = org.task(*setup)
    drain()
    assert org.status(task) == "WAITING_FOR_APPROVAL"
    assert any("standing in" in note for note in org.run(task)["degraded"])


def test_handing_work_to_an_external_agent_needs_a_person(org, setup):
    project, ws = setup
    org.agent("developer", "inside", ["quota_exhausted"], priority=1)
    org.agent("developer", "outside", data_boundary="external", priority=2)
    org.agent("testing")
    task = org.task(project, ws)
    drain()
    assert org.status(task) == "WAITING_FOR_AGENT", "the project does not allow external agents"
    org.ok("POST", f"/tasks/{task['id']}/cancel")

    org.ok("PATCH", f"/projects/{project['id']}", json={"allow_external_agents": True})
    with session_scope() as db:
        agent = db.query(Agent).filter_by(name="inside").one()
        agent.quota_exhausted_until = None
        agent.config = {"script": ["ok", "quota_exhausted"]}
    task = org.task(project, ws)
    drain()
    assert org.status(task) == "WAITING_FOR_APPROVAL"
    assert org.get("/approvals?status=PENDING")[0]["kind"] == "agent_failover"
    assert not [e for e in org.get("/executions") if e["label"].endswith("outside")]
    org.decide()
    drain()
    assert org.steps(task)["development"]["agent_name"] == "outside"


def test_daily_limit_set_by_the_operator_is_respected(org, setup):
    org.agent("developer", daily_execution_limit=1, script=["network"])
    task = org.task(*setup)
    drain()
    assert org.status(task) == "WAITING_FOR_AGENT"
    assert len(org.get("/executions")) == 1


def test_cancel_and_resume_keep_finished_steps(org, setup):
    org.agent("developer")
    org.agent("testing")
    task = org.task(*setup)
    worker = Worker()
    worker.run_one(ignore_schedule=True)
    first = org.steps(task)["development"]
    assert first["status"] == "SUCCEEDED"
    org.ok("POST", f"/tasks/{task['id']}/cancel")
    drain()
    assert org.status(task) == "CANCELLED"
    org.ok("POST", f"/tasks/{task['id']}/retry", json={"mode": "resume"})
    drain()
    assert org.status(task) == "WAITING_FOR_APPROVAL"
    assert org.steps(task)["development"]["finished_at"] == first["finished_at"]


def test_cancelling_while_an_agent_works_discards_its_answer(org, setup, monkeypatch):
    from app.agents.mock import MockAdapter

    org.agent("developer")
    task = org.task(*setup)
    original = MockAdapter.run

    def cancelled_midway(self, *args):
        org.ok("POST", f"/tasks/{task['id']}/cancel")
        return original(self, *args)

    monkeypatch.setattr(MockAdapter, "run", cancelled_midway)
    drain()
    assert org.status(task) == "CANCELLED"
    _, ws = setup
    execution = org.ok("POST", f"/workspaces/{ws['id']}/commands", json={"argv": ["ls"]})
    drain()
    names = [x["message"] for x in org.get(f"/executions/{execution['id']}/logs")]
    assert "test_farewell.py" not in names


def test_reviewer_can_send_a_change_back_or_reject_it(org, setup):
    org.agent("developer")
    org.agent("testing")
    task = org.task(*setup)
    drain()
    org.decide("request_changes", "Please rename it")
    assert org.steps(task)["development"]["status"] == "READY"
    drain()
    org.decide("reject", "Not needed")
    assert org.status(task) == "FAILED"


def test_dependent_task_starts_when_its_dependency_succeeds(org, setup):
    org.agent("developer")
    org.agent("testing")
    first = org.task(*setup, title="First")
    second = org.task(*setup, title="Second", depends_on=[first["id"]])
    assert org.status(second) == "BLOCKED"
    drain()
    assert org.status(second) == "BLOCKED"
    org.decide()
    assert org.status(second) == "QUEUED"
    drain()
    assert org.status(second) == "WAITING_FOR_APPROVAL"


def test_dependency_cycles_are_refused(org, setup):
    a = org.task(*setup, submit=False)
    b = org.task(*setup, submit=False, depends_on=[a["id"]])
    error = org.fails(400, "PATCH", f"/tasks/{a['id']}", json={"depends_on": [b["id"]]})
    assert error["code"] == "dependency_cycle"


def test_same_idempotency_key_creates_one_task(org, setup):
    project, ws = setup
    body = {"project_id": project["id"], "workspace_id": ws["id"], "title": "Once"}
    headers = {"Idempotency-Key": "abc"}
    first = org.ok("POST", "/tasks", json=body, headers=headers)
    assert org.ok("POST", "/tasks", json=body, headers=headers)["id"] == first["id"]
    error = org.fails(409, "POST", "/tasks", json={**body, "title": "Other"}, headers=headers)
    assert error["code"] == "idempotency_conflict"


def test_a_change_with_a_secret_never_reaches_approval(org, setup):
    project, ws = setup
    org.agent("developer")
    org.agent("testing")
    program = "open('settings.txt', 'w').write('ghp_' + 'a1B2' * 9)"
    org.ok("POST", f"/workspaces/{ws['id']}/commands", json={"argv": ["python3", "-c", program]})
    task = org.task(project, ws)
    drain()
    assert org.status(task) == "BLOCKED"
    with session_scope() as db:
        assert db.query(Artifact).count() == 0


# --- Crash recovery -------------------------------------------------------------------------------


class WorkerDied(BaseException):
    """Not an Exception, so nothing in the worker can handle it: like a killed process."""


def _expire_leases():
    with session_scope() as db:
        for job in db.query(Job).filter_by(status="RUNNING"):
            job.lease_until = utcnow() - timedelta(seconds=1)


def test_a_step_interrupted_by_a_crash_is_recovered(org, setup, monkeypatch):
    from app.agents.mock import MockAdapter

    org.agent("developer")
    org.agent("testing")
    task = org.task(*setup)
    original = MockAdapter.run
    monkeypatch.setattr(MockAdapter, "run", lambda *a: (_ for _ in ()).throw(WorkerDied()))
    with pytest.raises(WorkerDied):
        Worker().run_one(ignore_schedule=True)
    assert org.steps(task)["development"]["status"] == "RUNNING"
    monkeypatch.setattr(MockAdapter, "run", original)
    _expire_leases()
    drain()
    assert org.status(task) == "WAITING_FOR_APPROVAL"
    statuses = [e["status"] for e in org.get("/executions") if e["kind"] == "agent"]
    assert statuses.count("UNKNOWN") == 1, "an unobserved result is never called a success or a failure"


def test_an_interrupted_command_is_not_run_twice(org, setup, monkeypatch):
    from app.runtime.local_runtime import LocalRuntime

    _, ws = setup
    execution = org.ok("POST", f"/workspaces/{ws['id']}/commands", json={"argv": ["true"]})
    monkeypatch.setattr(LocalRuntime, "execute", lambda *a: (_ for _ in ()).throw(WorkerDied()))
    with pytest.raises(WorkerDied):
        Worker().run_one(ignore_schedule=True)
    assert org.get(f"/workspaces/{ws['id']}")["status"] == "RUNNING"
    _expire_leases()
    drain()
    assert org.get(f"/executions/{execution['id']}")["status"] == "UNKNOWN"
    assert org.get(f"/workspaces/{ws['id']}")["status"] == "READY"


def test_a_worker_that_lost_its_lease_cannot_record_a_result(org, setup):
    org.agent("developer")
    org.task(*setup)
    with session_scope() as db:
        stale = jobs.claim(db, ignore_schedule=True)
    _expire_leases()
    with session_scope() as db:
        assert jobs.claim(db, ignore_schedule=True).id == stale.id
    with session_scope() as db, pytest.raises(LeaseLost):
        jobs.check_lease(db, stale)


def test_a_step_that_always_crashes_ends_as_failed(org, setup, monkeypatch):
    org.agent("developer")
    task = org.task(*setup)
    monkeypatch.setattr(orchestrator, "build_request", lambda *a: 1 / 0)
    drain()
    assert org.status(task) == "FAILED"
    assert org.run(task)["error_category"] == "INFRASTRUCTURE"


def test_agent_concurrency_limit_defers_work(org, setup):
    agent = org.agent("developer")
    task = org.task(*setup)
    with session_scope() as db:
        row = db.get(Agent, uuid.UUID(agent["id"]))
        db.add(
            Execution(
                organization_id=row.organization_id,
                kind="agent",
                status=ExecutionStatus.RUNNING,
                agent_id=row.id,
                project_id=uuid.UUID(setup[0]["id"]),
                label="busy",
                timeout_seconds=1,
            )
        )
    assert Worker().run_one(ignore_schedule=True)
    assert org.steps(task)["development"]["status"] == "READY"
    with session_scope() as db:
        assert db.query(Job).filter_by(kind="step.run").one().attempts == 0
