"""The product's main promise, end to end through the public API."""

from app.db import session_scope
from app.github.gitops import git
from app.github.mock import MockGitHub
from app.models import Agent, Base
from app.states import TaskStatus
from tests.helpers import drain


def test_task_is_planned_built_tested_reviewed_and_published(org, settings):
    project = org.project(allow_push=True)
    ws = org.workspace(project)
    org.team()
    task = org.task(project, ws, workflow="standard")
    drain()

    assert org.status(task) == TaskStatus.WAITING_FOR_APPROVAL
    steps = org.steps(task)
    assert [s["status"] for s in steps.values()] == ["SUCCEEDED"] * 5 + ["WAITING_FOR_APPROVAL"]
    assert steps["testing"]["data"]["test"]["status"] == "passed"
    assert "Ran 2 tests" in steps["testing"]["data"]["test"]["output"]

    approval = org.get(f"/approvals/{org.get('/approvals?status=PENDING')[0]['id']}")
    assert "+def farewell" in approval["patch"]
    assert approval["details"]["files"] == ["greeting.py", "test_farewell.py"]

    run = org.run(task)
    pr = {"branch": "wanger/farewell", "title": "Add farewell", "confirm": True}
    assert (
        org.fails(409, "POST", f"/orchestration/runs/{run['id']}/pull-request", json=pr)["code"] == "run_not_finished"
    )

    org.decide()
    assert org.status(task) == "SUCCEEDED"
    pull = org.ok("POST", f"/orchestration/runs/{run['id']}/pull-request", json=pr)
    assert pull["number"] == 1
    again = org.ok("POST", f"/orchestration/runs/{run['id']}/pull-request", json=pr)
    assert again == pull, "publishing twice must not open a second pull request"

    branches = {b["name"]: b["commit"] for b in org.get(f"/projects/{project['id']}/repository/branches")}
    assert branches["wanger/farewell"] == pull["commit"]
    github = MockGitHub(org.get("/organization")["id"])
    published = git(["show", f"{pull['commit']}:greeting.py"], github._path("demo/hello-wanger")).decode()
    assert "def farewell" in published
    assert "farewell" not in git(["show", "main:greeting.py"], github._path("demo/hello-wanger")).decode()


def test_quota_exhaustion_hands_the_task_to_another_agent(org, settings):
    project = org.project()
    ws = org.workspace(project)
    org.agent("developer", "dev-a", ["quota_exhausted"], priority=1)
    backup = org.agent("developer", "dev-b", priority=2)
    org.agent("testing")
    task = org.task(project, ws)
    drain()

    assert org.status(task) == "WAITING_FOR_APPROVAL"
    handoff = org.events(task, "agent_handoff")[0]["data"]
    assert (handoff["from_agent"], handoff["to_agent"]) == ("dev-a", "dev-b")
    assert handoff["reason"] == "QUOTA_EXHAUSTED"
    assert org.steps(task)["development"]["agent_id"] == backup["id"]
    agents = {a["name"]: a for a in org.get("/agents")}
    assert agents["dev-a"]["quota_status"] == "EXHAUSTED"
    assert agents["dev-b"]["quota_status"] == "UNKNOWN", "quota we cannot see must not be invented"
    failed = [e for e in org.get("/executions") if e["error_category"] == "QUOTA_EXHAUSTED"]
    assert len(failed) == 1


def test_finished_work_survives_a_quota_failure_and_a_wait(org, settings):
    """No spare agent: the task is saved, waits, and continues where it stopped."""
    project = org.project()
    ws = org.workspace(project)
    org.agent("developer")
    org.agent("testing", script=["quota_exhausted"])
    task = org.task(project, ws)
    drain()
    assert org.status(task) == "WAITING_FOR_AGENT"
    before = org.steps(task)
    assert before["development"]["status"] == "SUCCEEDED"
    assert before["testing"]["data"]["test"]["status"] == "passed"
    assert any(n["kind"] == "task.waiting_for_agent" for n in org.get("/notifications"))

    spare = org.agent("testing", "testing-2")
    org.ok(
        "POST",
        f"/orchestration/runs/{org.run(task)['id']}/steps/{before['testing']['id']}/assign",
        json={"agent_id": spare["id"]},
    )
    drain()
    after = org.steps(task)
    assert org.status(task) == "WAITING_FOR_APPROVAL"
    assert after["development"]["finished_at"] == before["development"]["finished_at"]
    commands = [e for e in org.get("/executions") if e["kind"] == "command"]
    assert len(commands) == 1, "the tests that already ran must not run again"


def test_waiting_task_continues_by_itself_after_the_quota_resets(org, settings):
    from datetime import timedelta

    from app.models import utcnow
    from app.worker import orchestrator_wake

    project = org.project()
    ws = org.workspace(project)
    dev = org.agent("developer", script=["quota_exhausted"])
    org.agent("testing")
    task = org.task(project, ws)
    drain()
    orchestrator_wake()
    drain()
    assert org.status(task) == "WAITING_FOR_AGENT", "must not retry before the quota resets"
    with session_scope() as db:
        db.get(Agent, dev["id"]).quota_exhausted_until = utcnow() - timedelta(seconds=1)
    orchestrator_wake()
    drain()
    assert org.status(task) == "WAITING_FOR_APPROVAL"


def test_no_secret_is_stored_in_plain_text_anywhere(org, settings):
    from sqlalchemy import select

    settings(agent_allowed_hosts=["llm.example.com"], allow_paid_providers=True)
    key = "sk-" + "Z9" * 20
    org.ok(
        "POST",
        "/agents",
        json={
            "name": "remote",
            "category": "developer",
            "provider": "openai-compatible",
            "model": "m",
            "config": {"base_url": "https://llm.example.com/v1"},
            "credential": key,
            "acknowledge_costs": True,
        },
    )
    project = org.project()
    ws = org.workspace(project)
    path = f"/workspaces/{ws['id']}/commands"
    assert org.fails(400, "POST", path, json={"argv": ["echo", key]})["code"] == "secret_rejected"
    program = (
        "print('key', 'sk-' + 'Z9' * 20); print('-----BEGIN ' + 'PRIVATE KEY-----'); print('MII' + 'abc');"
        "print('-----END ' + 'PRIVATE KEY-----'); print('after')"
    )
    org.ok("POST", path, json={"argv": ["python3", "-c", program]})
    org.ok("POST", path, json={"argv": ["echo", "password=hunter2222"]})
    drain()
    done = {e["argv"][0]: e for e in org.get("/executions")}
    logs = [x["message"] for x in org.get(f"/executions/{done['python3']['id']}/logs")]
    assert logs == ["key [REDACTED]", "[REDACTED]", "after"]
    with session_scope() as db:
        for table in Base.metadata.sorted_tables:
            dump = str(db.execute(select(table)).all())
            assert key not in dump, table.name
            assert "hunter2222" not in dump, table.name
            assert "MIIabc" not in dump, table.name
