"""Authentication, roles and tenant isolation."""

import uuid

import pytest
from fastapi.testclient import TestClient

from app import cli
from app.db import session_scope
from app.main import create_app
from app.models import AuthSession, Credential, utcnow
from tests.helpers import PASSWORD, Org, drain


def test_requests_without_a_session_are_refused(client):
    for path in ("/projects", "/agents", "/auth/me", "/usage", "/providers"):
        assert client.get(f"/api/v1{path}").status_code == 401


def test_login_gives_the_same_answer_for_unknown_email_and_wrong_password(client, org):
    answers = [
        client.post("/api/v1/auth/login", json={"email": email, "password": "wrong password"})
        for email in ("owner@example.com", "nobody@example.com")
    ]
    assert [a.status_code for a in answers] == [401, 401]
    assert answers[0].json()["error"]["message"] == answers[1].json()["error"]["message"]


def test_login_attempts_are_limited(client, org, settings):
    settings(login_rate_limit_per_minute=3)
    from app.api.ratelimit import limiter

    limiter.reset()
    codes = [
        client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": "x"}).status_code
        for _ in range(5)
    ]
    assert codes == [401, 401, 401, 429, 429]


def test_sessions_expire_and_can_be_ended(client, org):
    org.ok("POST", "/auth/logout")
    org.fails(401, "GET", "/auth/me")
    fresh = Org.login(client, "owner@example.com")
    with session_scope() as db:
        db.query(AuthSession).update({"expires_at": utcnow()})
    fresh.fails(401, "GET", "/auth/me")


def test_changing_the_password_ends_other_sessions(client, org):
    second = Org.login(client, "owner@example.com")
    org.ok("POST", "/auth/password", json={"current_password": PASSWORD, "new_password": "another long password"})
    second.fails(401, "GET", "/auth/me")
    org.get("/auth/me")


def test_cookie_sessions_need_the_client_header_for_writes(client, org):
    response = client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": PASSWORD})
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert response.json()["token"] is None
    assert client.get("/api/v1/auth/me").status_code == 200
    body = {"name": "x"}
    refused = client.post("/api/v1/projects", json=body)
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "csrf"
    assert client.post("/api/v1/projects", json=body, headers={"X-Wanger-Client": "web"}).status_code == 201


def test_bootstrap_mode_closes_after_the_first_account(client, settings):
    settings(registration_mode="bootstrap")
    owner = Org.register(client, "first@example.com")
    body = {"email": "second@example.com", "password": PASSWORD, "display_name": "x"}
    assert client.post("/api/v1/auth/register", json=body).status_code == 403
    member = owner.member("second@example.com", "developer")
    assert member.get("/auth/me")["memberships"][0]["role"] == "developer"


def test_an_invitation_works_once_and_only_for_its_email(client, org):
    token = org.ok("POST", "/organization/invitations", json={"email": "a@example.com", "role": "viewer"})["token"]
    body = {"password": PASSWORD, "display_name": "x", "invitation": token}
    assert client.post("/api/v1/auth/register", json={**body, "email": "b@example.com"}).status_code == 400
    assert client.post("/api/v1/auth/register", json={**body, "email": "a@example.com"}).status_code == 201
    assert client.post("/api/v1/auth/register", json={**body, "email": "a@example.com"}).status_code == 400


def test_another_tenant_sees_nothing(org, other, settings):
    project = org.project()
    ws = org.workspace(project)
    agent = org.agent("developer")
    org.agent("testing")
    task = org.task(project, ws)
    drain()
    run = org.run(task)
    execution = org.get("/executions")[0]
    approval = org.get("/approvals")[0]
    connection = org.get("/repositories/connections")[0]

    for path in (
        "/projects",
        "/workspaces",
        "/agents",
        "/tasks",
        "/orchestration/runs",
        "/executions",
        "/approvals",
        "/repositories",
        "/repositories/connections",
        "/notifications",
    ):
        assert org.get(path) or path == "/notifications"
        assert other.get(path) == [], path
    assert other.get("/usage")["totals"]["executions"] == 0
    assert other.get("/overview")["projects"] == 0
    assert project["id"] not in str(other.get("/audit"))

    for method, path, body in (
        ("GET", f"/projects/{project['id']}", None),
        ("GET", f"/projects/{project['id']}/export", None),
        ("GET", f"/projects/{project['id']}/repository/branches", None),
        ("PATCH", f"/projects/{project['id']}", {"name": "x"}),
        ("GET", f"/workspaces/{ws['id']}", None),
        ("POST", f"/workspaces/{ws['id']}/commands", {"argv": ["ls"]}),
        ("DELETE", f"/workspaces/{ws['id']}", None),
        ("GET", f"/tasks/{task['id']}", None),
        ("GET", f"/tasks/{task['id']}/events", None),
        ("POST", f"/tasks/{task['id']}/cancel", None),
        ("GET", f"/orchestration/runs/{run['id']}", None),
        ("GET", f"/executions/{execution['id']}/logs", None),
        ("GET", f"/approvals/{approval['id']}", None),
        ("POST", f"/approvals/{approval['id']}", {"decision": "approve"}),
        ("PATCH", f"/agents/{agent['id']}", {"enabled": False}),
        ("DELETE", f"/repositories/connections/{connection['id']}", None),
    ):
        other.fails(404, method, path, json=body)

    theirs = other.project()
    other.fails(404, "POST", "/projects", json={"name": "steal", "repository_id": project["repository"]["id"]})
    other.fails(404, "POST", "/tasks", json={"project_id": theirs["id"], "title": "x", "workspace_id": ws["id"]})
    other.fails(404, "GET", "/projects", headers={"X-Organization-Id": org.get("/organization")["id"]})


@pytest.mark.parametrize(
    ("role", "allowed"),
    [
        ("viewer", set()),
        ("reviewer", {"approve"}),
        ("developer", {"approve", "task", "command", "project"}),
        ("admin", {"approve", "task", "command", "project", "agent", "connect", "invite"}),
    ],
)
def test_roles(org, settings, role, allowed):
    project = org.project()
    ws = org.workspace(project)
    org.agent("developer")
    org.agent("testing")
    org.task(project, ws)
    drain()
    member = org.member(f"{role}@example.com", role)
    approval = org.get("/approvals")[0]["id"]
    attempts = {
        "command": ("POST", f"/workspaces/{ws['id']}/commands", {"argv": ["true"]}),
        "task": ("POST", "/tasks", {"project_id": project["id"], "title": "x"}),
        "project": ("POST", "/projects", {"name": "mine"}),
        "agent": ("POST", "/agents", {"name": "a", "category": "review", "provider": "mock", "model": "m"}),
        "connect": ("POST", "/repositories/connections", {"provider": "mock"}),
        "invite": ("POST", "/organization/invitations", {"email": "z@example.com", "role": "viewer"}),
        "approve": ("POST", f"/approvals/{approval}", {"decision": "approve"}),
    }
    result = {k for k, (method, path, body) in attempts.items() if member.request(method, path, json=body).is_success}
    assert result == allowed
    assert member.get(f"/projects/{project['id']}")["id"] == project["id"]


def test_restricted_projects_are_hidden_until_access_is_given(org):
    project = org.project(visibility="restricted")
    dev = org.member("dev@example.com", "developer")
    assert dev.get("/projects") == []
    dev.fails(404, "GET", f"/projects/{project['id']}")
    org.ok("PUT", f"/projects/{project['id']}/members", json={"user_id": dev.user_id(), "role": "viewer"})
    assert len(dev.get("/projects")) == 1
    dev.fails(403, "POST", "/tasks", json={"project_id": project["id"], "title": "x"})


def test_only_the_owner_or_an_admin_controls_a_workspace(org):
    project = org.project()
    ws = org.workspace(project)
    dev = org.member("dev@example.com", "developer")
    dev.fails(403, "POST", f"/workspaces/{ws['id']}/stop")
    dev.fails(403, "DELETE", f"/workspaces/{ws['id']}")


def test_an_organization_keeps_at_least_one_owner(org):
    assert (
        org.fails(409, "PATCH", f"/organization/members/{org.user_id()}", json={"role": "viewer"})["code"]
        == "last_owner"
    )
    admin = org.member("admin@example.com", "admin")
    admin.fails(403, "PATCH", f"/organization/members/{org.user_id()}", json={"role": "viewer"})
    admin.fails(403, "PATCH", f"/organization/members/{admin.user_id()}", json={"role": "owner"})


def test_independent_approval_can_be_required(org, settings):
    org.ok("PATCH", "/organization", json={"require_independent_approval": True})
    project = org.project()
    ws = org.workspace(project)
    org.agent("developer")
    org.agent("testing")
    org.task(project, ws)
    drain()
    approval = org.get("/approvals")[0]["id"]
    error = org.fails(403, "POST", f"/approvals/{approval}", json={"decision": "approve"})
    assert error["code"] == "independent_approval_required"
    reviewer = org.member("rev@example.com", "reviewer")
    reviewer.ok("POST", f"/approvals/{approval}", json={"decision": "approve"})


def test_publishing_needs_push_permission_on_the_connection(org, settings):
    project = org.project(allow_push=False)
    ws = org.workspace(project)
    org.agent("developer")
    org.agent("testing")
    task = org.task(project, ws)
    drain()
    org.decide()
    body = {"branch": "feature/x", "title": "x", "confirm": True}
    path = f"/orchestration/runs/{org.run(task)['id']}/pull-request"
    assert org.fails(400, "POST", path, json=body)["code"] == "push_not_allowed"
    org.fails(422, "POST", path, json={**body, "confirm": False})
    connection = org.get("/repositories/connections")[0]
    org.ok("PATCH", f"/repositories/connections/{connection['id']}", json={"allow_push": True})
    assert org.fails(400, "POST", path, json={**body, "branch": "main"})["code"] == "invalid_branch"
    org.ok("POST", path, json=body)


def test_credentials_are_bound_to_their_row_and_can_be_rotated(org, settings):
    import base64

    from pydantic import SecretStr

    from app.security.crypto import DecryptionError
    from app.services import credentials

    org_id = uuid.UUID(org.get("/organization")["id"])
    old, new = (f"{v}:{base64.b64encode(bytes([i]) * 32).decode()}" for i, v in enumerate(("k1", "k2")))
    settings(encryption_keys=SecretStr(old))
    with session_scope() as db:
        a = credentials.store(db, org_id, "t", "a", "secret-a").id
        b = credentials.store(db, org_id, "t", "b", "secret-b").id
    settings(encryption_keys=SecretStr(f"{new},{old}"))
    with session_scope() as db:
        assert credentials.rotate_all(db) == 2
    settings(encryption_keys=SecretStr(new))
    with session_scope() as db:
        assert credentials.reveal(db, org_id, a) == "secret-a"
        db.get(Credential, a).ciphertext = db.get(Credential, b).ciphertext
        db.flush()
        with pytest.raises(DecryptionError):
            credentials.reveal(db, org_id, a)


def test_errors_are_stable_and_do_not_echo_input(client, org):
    response = client.post("/api/v1/auth/register", json={"email": "bad", "password": "short-secret"})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_failed" and error["request_id"]
    assert "short-secret" not in response.text
    big = org.request("POST", "/projects", content=b"x" * 3_000_000)
    assert big.status_code == 413
    assert client.get("/api/v1/nope").json()["error"]["code"] == "http_error"


def test_metrics_need_a_token(client):
    assert client.get("/metrics").status_code == 404
    response = client.get("/metrics", headers={"Authorization": "Bearer test-metrics-token"})
    assert "wanger_http_requests_total" in response.text
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/readyz").json() == {"status": "ready"}


def test_production_refuses_unsafe_settings():
    from app.config import Settings

    key = "k:" + "A" * 43 + "="
    for values in (
        {},
        {"encryption_keys": key, "enable_local_runtime": True},
        {"encryption_keys": key, "enable_local_runtime": False, "registration_mode": "open"},
    ):
        with pytest.raises(ValueError):
            Settings(environment="production", **values)


def test_an_operator_can_reset_a_password(org, client):
    password = cli.reset_password("Owner@example.com")
    org.fails(401, "GET", "/auth/me")
    body = {"email": "owner@example.com", "password": password, "token": True}
    assert client.post("/api/v1/auth/login", json=body).status_code == 200
    with pytest.raises(SystemExit):
        cli.reset_password("nobody@example.com")


def test_the_api_description_is_not_public_in_production(client, settings):
    assert client.get("/api/v1/openapi.json").status_code == 200
    settings(environment="production", encryption_keys="v1:" + "A" * 43 + "=")
    assert TestClient(create_app()).get("/api/v1/openapi.json").status_code == 404
