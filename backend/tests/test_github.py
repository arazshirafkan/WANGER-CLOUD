import hashlib
import hmac
import io
import json
import subprocess
import tarfile
import uuid

import httpx
import pytest

from app.github import gitops
from app.github.base import GitHubError
from app.github.gitops import git
from app.github.mock import MockGitHub
from app.github.rest import GitHubRest

TOKEN = "github_pat_" + "x" * 30


def rest(handler):
    return GitHubRest(TOKEN, httpx.MockTransport(handler))


def test_rest_client_maps_responses():
    seen = []

    def handler(request):
        seen.append(request)
        path = request.url.path
        if path == "/user":
            return httpx.Response(200, json={"login": "octo"})
        if path == "/user/repos":
            page = int(request.url.params["page"])
            rows = [
                {
                    "full_name": f"o/r{page}-{i}",
                    "default_branch": "main",
                    "private": True,
                    "permissions": {"push": False},
                }
                for i in range(100 if page == 1 else 2)
            ]
            return httpx.Response(200, json=rows)
        if path.endswith("/check-runs"):
            runs = [{"name": "ci", "status": "completed", "conclusion": "failure", "html_url": "u"}]
            return httpx.Response(200, json={"check_runs": runs})
        if path.endswith("/pulls"):
            assert json.loads(request.content)["head"] == "feature"
            return httpx.Response(
                201,
                json={
                    "number": 7,
                    "title": "t",
                    "state": "open",
                    "merged_at": None,
                    "head": {"ref": "feature"},
                    "base": {"ref": "main"},
                    "html_url": "u",
                },
            )
        raise AssertionError(path)

    client = rest(handler)
    assert client.login() == "octo"
    repos = client.list_repositories()
    assert len(repos) == 102 and repos[0].private and not repos[0].can_push
    assert client.ci_status("o/r", "main")["state"] == "failure"
    assert client.create_pull_request("o/r", head="feature", base="main", title="t", body="")["number"] == 7
    assert seen[0].headers["authorization"] == f"Bearer {TOKEN}"


@pytest.mark.parametrize(
    ("status", "headers", "code"),
    [
        (401, {}, "github_authentication"),
        (403, {}, "github_forbidden"),
        (403, {"x-ratelimit-remaining": "0"}, "github_rate_limited"),
        (404, {}, "github_not_found"),
        (500, {}, "github_error"),
    ],
)
def test_rest_errors_are_normalised_without_the_token(status, headers, code):
    with pytest.raises(GitHubError) as error:
        rest(lambda r: httpx.Response(status, headers=headers, json={"message": TOKEN})).login()
    assert error.value.code == code and TOKEN not in error.value.message


def test_real_github_is_off_by_default(org):
    error = org.fails(400, "POST", "/repositories/connections", json={"provider": "github", "token": TOKEN})
    assert error["code"] == "provider_disabled"


def test_a_token_is_verified_stored_encrypted_and_destroyed_on_revoke(org, settings, monkeypatch):
    from app.db import session_scope
    from app.models import Credential

    settings(enable_real_github=True)
    monkeypatch.setattr(GitHubRest, "login", lambda self: "octo")
    connection = org.ok("POST", "/repositories/connections", json={"provider": "github", "token": TOKEN})
    assert connection["account_login"] == "octo" and TOKEN not in json.dumps(connection)
    with session_scope() as db:
        assert TOKEN not in db.query(Credential).one().ciphertext
    org.ok("DELETE", f"/repositories/connections/{connection['id']}")
    with session_scope() as db:
        assert db.query(Credential).one().ciphertext == ""
    error = org.fails(400, "GET", f"/repositories/connections/{connection['id']}/available")
    assert error["code"] == "connection_revoked"


def test_webhook_signature_and_replay(org, client):
    project = org.project()
    connection = org.get("/repositories/connections")[0]
    hook = org.ok("POST", f"/repositories/connections/{connection['id']}/webhook")
    body = json.dumps({"repository": {"full_name": "demo/hello-wanger"}, "ref": "refs/heads/main"}).encode()

    def send(secret, content=body):
        signature = "sha256=" + hmac.new(secret.encode(), content, hashlib.sha256).hexdigest()
        headers = {"X-Hub-Signature-256": signature, "X-GitHub-Event": "push", "X-GitHub-Delivery": "d1"}
        return client.post(hook["path"], content=content, headers=headers)

    assert send("wrong").status_code == 401
    assert client.post(hook["path"], content=body).status_code == 401
    assert send(hook["secret"]).json() == {"status": "accepted"}
    assert send(hook["secret"]).json() == {"status": "duplicate"}
    unknown = hook["path"].rsplit("/", 1)[0] + f"/{uuid.uuid4()}"
    assert client.post(unknown, content=body).status_code == 401
    assert project["repository"]["full_name"] == "demo/hello-wanger"


def test_repository_browsing(org):
    path = f"/projects/{org.project()['id']}/repository"
    assert [b["name"] for b in org.get(f"{path}/branches")] == ["main"]
    assert org.get(f"{path}/commits")[0]["message"] == "Initial commit"
    assert org.get(f"{path}/pulls") == []
    assert org.get(f"{path}/ci")["state"] == "none"
    assert org.fails(400, "GET", f"{path}/commits?branch=--upload-pack=x")["code"] == "invalid_branch"


# --- Git safety -----------------------------------------------------------------------------------


@pytest.fixture
def remote():
    return MockGitHub(uuid.uuid4()).remote("demo/hello-wanger")[0]


def tar_of(entries):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, content in entries.items():
            info = tarfile.TarInfo(name)
            if isinstance(content, tuple):
                info.type, info.linkname = tarfile.SYMTYPE, content[0]
                archive.addfile(info)
            else:
                info.size = len(content)
                archive.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


def test_a_planted_git_directory_is_ignored(remote, tmp_path):
    """A workload that rewrites its own .git must not get code running on the worker."""
    base, _ = gitops.snapshot(remote, "main", None)
    marker = tmp_path / "pwned"
    evil = f"#!/bin/sh\ntouch {marker}\n".encode()
    config = f"[core]\n\tfsmonitor = touch {marker}\n".encode()
    archive = tar_of(
        {".git/hooks/pre-commit": evil, ".git/config": config, "sub/.GIT/config": config, "new.txt": b"x\n"}
    )
    patch, summary = gitops.build_patch(remote, "main", None, base, archive)
    assert not marker.exists()
    assert "new.txt" in summary["files"] and not any("git" in f.lower() for f in summary["files"])
    assert b"fsmonitor" not in patch


@pytest.mark.parametrize("entries", [{"link": ("/etc",), "link/passwd": b"x"}, {"../evil": b"x"}])
def test_archives_cannot_escape_the_clone(remote, entries):
    base, _ = gitops.snapshot(remote, "main", None)
    with pytest.raises(GitHubError):
        gitops.build_patch(remote, "main", None, base, tar_of(entries))


def test_tracked_files_that_are_ignored_are_not_reported_as_deleted(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    git(["init", "-q", "-b", "main"], source)
    (source / "kept.log").write_text("tracked\n")
    (source / ".gitignore").write_text("*.log\nbuild/\n")
    (source / ".gitattributes").write_text("kept.log export-ignore\n")
    git(["add", "-A", "-f"], source)
    git(["commit", "-q", "-m", "x"], source)
    url = f"file://{source}"
    base, tree = gitops.snapshot(url, "main", None)
    patch, summary = gitops.build_patch(url, "main", None, base, tree)
    assert patch == b"" and summary["files"] == []


def test_publish_round_trips_binary_files_and_never_overwrites(remote):
    base, _ = gitops.snapshot(remote, "main", None)
    data = bytes(range(256))
    patch, _ = gitops.build_patch(remote, "main", None, base, tar_of({"blob.bin": data, "latin.txt": b"caf\xe9\n"}))
    options = {"base_commit": base, "patch": patch, "message": "m"}
    commit = gitops.publish_patch(remote, "main", None, new_branch="feature/x", **options)
    bare = remote.removeprefix("file://")
    shown = subprocess.run(["git", "-C", bare, "show", f"{commit}:blob.bin"], capture_output=True, check=True).stdout
    assert shown == data
    with pytest.raises(GitHubError) as error:
        gitops.publish_patch(remote, "main", None, new_branch="feature/x", **options)
    assert error.value.code == "branch_exists"


def test_the_token_is_not_visible_in_arguments_or_errors(monkeypatch):
    calls = []
    real = subprocess.run

    def spy(command, **kw):
        calls.append(command)
        return real(command, **kw)

    monkeypatch.setattr(subprocess, "run", spy)
    with pytest.raises(GitHubError) as error:
        git(["ls-remote", f"file:///nonexistent/{TOKEN}"], token=TOKEN)
    assert TOKEN not in error.value.message
    assert not any("Authorization" in str(c) for c in calls)


def test_git_leaves_no_background_maintenance_behind(tmp_path, monkeypatch):
    """Detached maintenance changes .git while it is being archived or removed."""
    monkeypatch.setenv("GIT_TRACE", str(tmp_path / "trace"))
    gitops.git(["init", "--quiet", str(tmp_path / "repo")])
    gitops.git(["commit", "--quiet", "--allow-empty", "-m", "x"], tmp_path / "repo")
    assert "commit" in (tmp_path / "trace").read_text()
    assert "maintenance run" not in (tmp_path / "trace").read_text()
