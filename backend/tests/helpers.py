from app.worker import Worker

PASSWORD = "correct horse battery"
TEAM = ("architecture", "developer", "testing", "review", "security")
TEST_COMMAND = ["python3", "-m", "unittest", "discover"]


class Org:
    """An authenticated API client with shortcuts for common setup."""

    def __init__(self, client, token):
        self.client, self.headers = client, {"Authorization": f"Bearer {token}"}

    @classmethod
    def login(cls, client, email):
        response = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD, "token": True})
        assert response.status_code == 200, response.text
        client.cookies.clear()
        return cls(client, response.json()["token"])

    @classmethod
    def register(cls, client, email, invitation=None):
        body = {"email": email, "password": PASSWORD, "display_name": email.split("@")[0]}
        if invitation:
            body["invitation"] = invitation
        response = client.post("/api/v1/auth/register", json=body)
        assert response.status_code == 201, response.text
        client.cookies.clear()
        return cls.login(client, email)

    def member(self, email, role):
        token = self.ok("POST", "/organization/invitations", json={"email": email, "role": role})["token"]
        return Org.register(self.client, email, token)

    def request(self, method, path, headers=None, **kw):
        return self.client.request(method, f"/api/v1{path}", headers={**self.headers, **(headers or {})}, **kw)

    def ok(self, method, path, **kw):
        response = self.request(method, path, **kw)
        assert response.is_success, f"{method} {path}: {response.status_code} {response.text}"
        return response.json() if response.content else None

    def fails(self, status, method, path, **kw):
        response = self.request(method, path, **kw)
        assert response.status_code == status, f"{method} {path}: {response.status_code} {response.text}"
        return response.json()["error"]

    def get(self, path):
        return self.ok("GET", path)

    # Setup

    def user_id(self):
        return self.get("/auth/me")["user"]["id"]

    def connection(self, allow_push=False):
        return self.ok("POST", "/repositories/connections", json={"provider": "mock", "allow_push": allow_push})

    def project(self, name="Demo", allow_push=False, **extra):
        connection = self.connection(allow_push)
        repository = self.ok(
            "POST", "/repositories", json={"connection_id": connection["id"], "full_name": "demo/hello-wanger"}
        )
        body = {"name": name, "repository_id": repository["id"], "test_command": TEST_COMMAND, **extra}
        return self.ok("POST", "/projects", json=body)

    def workspace(self, project, name="ws", runtime="local", **extra):
        body = {"project_id": project["id"], "name": name, "template": "python", "runtime": runtime, **extra}
        ws = self.ok("POST", "/workspaces", json=body)
        drain()
        ws = self.get(f"/workspaces/{ws['id']}")
        assert ws["status"] == "READY", ws["status_message"]
        return ws

    def agent(self, category, name=None, script=(), **extra):
        body = {
            "name": name or f"{category}-1",
            "category": category,
            "provider": "mock",
            "model": "mock-1",
            "config": {"script": list(script)},
            **extra,
        }
        return self.ok("POST", "/agents", json=body)

    def team(self, **scripts):
        return {c: self.agent(c, script=scripts.get(c, ())) for c in TEAM}

    def task(self, project, ws, title="Add farewell()", workflow="quick", submit=True, **extra):
        body = {
            "project_id": project["id"],
            "workspace_id": ws["id"] if ws else None,
            "title": title,
            "workflow": workflow,
            "submit": submit,
            **extra,
        }
        return self.ok("POST", "/tasks", json=body)

    def run(self, task):
        return self.get(f"/orchestration/runs/{self.get('/tasks/' + task['id'])['latest_run_id']}")

    def status(self, task):
        return self.get(f"/tasks/{task['id']}")["status"]

    def steps(self, task):
        return {s["key"]: s for s in self.run(task)["steps"]}

    def events(self, task, kind=None):
        return [e for e in self.get(f"/tasks/{task['id']}/events") if kind in (None, e["kind"])]

    def decide(self, decision="approve", comment=""):
        pending = self.get("/approvals?status=PENDING")
        assert len(pending) == 1, pending
        body = {"decision": decision, "comment": comment}
        return self.ok("POST", f"/approvals/{pending[0]['id']}", json=body)


def drain(limit=200):
    """Run the worker in this thread until the queue is empty, ignoring back-off delays."""
    worker = Worker()
    for _ in range(limit):
        if not worker.run_one(ignore_schedule=True):
            return
    raise AssertionError("the queue never became empty")
