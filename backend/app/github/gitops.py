"""Git operations on trusted clones.

Workspaces are untrusted: a workload can rewrite its own ``.git`` with hooks or filters that would run
on the worker. Git is therefore never executed inside a workspace. To publish, workspace files are laid
over a fresh clone and the resulting patch is what gets reviewed and later pushed.

The token is passed through the environment as a one-off config entry, so it appears neither in process
arguments nor in ``.git/config``.
"""

import base64
import io
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from app.github.base import GitHubError, validate_branch
from app.security.redaction import redact

AUTHOR = {
    "GIT_AUTHOR_NAME": "Wanger Cloud",
    "GIT_AUTHOR_EMAIL": "noreply@wanger-cloud.invalid",
    "GIT_COMMITTER_NAME": "Wanger Cloud",
    "GIT_COMMITTER_EMAIL": "noreply@wanger-cloud.invalid",
}


def git(args: list[str], cwd: Path | None = None, token: str | None = None, stdin: bytes | None = None) -> bytes:
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith(("GIT_CONFIG", "GIT_DIR", "WANGER_"))},
        **AUTHOR,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_ALLOW_PROTOCOL": "https:file",
    }
    if token:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env |= {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "http.extraHeader",
            "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
        }
    # Clones are short-lived. Background maintenance would change .git while it is archived or deleted.
    options = ("core.hooksPath=/dev/null", "safe.directory=*", "maintenance.auto=false", "gc.auto=0")
    command = ["git", *(part for option in options for part in ("-c", option)), *args]
    try:
        done = subprocess.run(command, cwd=cwd, env=env, input=stdin, capture_output=True, timeout=300)
    except subprocess.TimeoutExpired as exc:
        raise GitHubError("Git operation timed out") from exc
    if done.returncode:
        detail = redact(done.stderr.decode(errors="replace"), (token,) if token else ())
        raise GitHubError(f"git {args[0]} failed: {detail.strip()[-300:]}", code="git_failed")
    return done.stdout


@contextmanager
def trusted_clone(url: str, branch: str, token: str | None) -> Iterator[Path]:
    validate_branch(branch)
    with tempfile.TemporaryDirectory(prefix="wanger-clone-") as tmp:
        path = Path(tmp) / "repo"
        partial = ["--filter=blob:none"] if url.startswith("https://") else []
        git(["clone", "--quiet", "--no-tags", *partial, "--branch", branch, "--", url, str(path)], token=token)
        yield path


def snapshot(url: str, branch: str, token: str | None) -> tuple[str, bytes]:
    """Return (commit, tar of the working tree with a fresh, credential-free ``.git``)."""
    with trusted_clone(url, branch, token) as path:
        commit = git(["rev-parse", "HEAD"], path).decode().strip()
        # A single local commit lets developers use `git diff` and `git status` inside the workspace.
        shutil.rmtree(path / ".git")
        git(["init", "--quiet", "-b", branch], path)
        git(["add", "-A", "-f"], path)
        git(["commit", "--quiet", "--allow-empty", "-m", f"Workspace base: {commit}"], path)
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as out:
            out.add(path, arcname=".")
        return commit, buffer.getvalue()


def _overlay(clone: Path, workspace_tar: bytes) -> None:
    """Replace the working tree with the workspace files, ignoring any ``.git`` the workspace holds."""
    # The index is left alone, so tracked files that .gitignore matches are not reported as deleted.
    for child in clone.iterdir():
        if child.name != ".git":
            shutil.rmtree(child) if child.is_dir() and not child.is_symlink() else child.unlink()

    def keep(member: tarfile.TarInfo, dest: str) -> tarfile.TarInfo | None:
        if any(part.lower() == ".git" for part in Path(member.name).parts):
            return None
        if not (member.isreg() or member.isdir() or member.issym()):
            return None
        return tarfile.data_filter(member, dest)

    try:
        with tarfile.open(fileobj=io.BytesIO(workspace_tar)) as source:
            source.extractall(clone, filter=keep)  # noqa: S202 - filtered
    except tarfile.FilterError as exc:
        raise GitHubError(f"Workspace contains an unsafe path: {exc}", code="unsafe_workspace") from exc


def build_patch(url: str, branch: str, token: str | None, base_commit: str, workspace_tar: bytes) -> tuple[bytes, dict]:
    with trusted_clone(url, branch, token) as path:
        git(["checkout", "--quiet", "--detach", _sha(base_commit)], path, token)
        _overlay(path, workspace_tar)
        git(["add", "-A"], path)
        patch = git(["diff", "--cached", "--binary", "--no-color", "--no-ext-diff", base_commit], path)
        files, added, removed = [], 0, 0
        for line in git(["diff", "--cached", "--numstat", "--no-renames", "-z", base_commit], path).split(b"\0"):
            if line:
                plus, minus, name = line.decode(errors="replace").split("\t", 2)
                files.append(name)
                added += int(plus) if plus.isdigit() else 0
                removed += int(minus) if minus.isdigit() else 0
        return patch, {"files": files[:500], "file_count": len(files), "added": added, "removed": removed}


def publish_patch(
    url: str, branch: str, token: str | None, *, base_commit: str, patch: bytes, new_branch: str, message: str
) -> str:
    """Commit the reviewed patch on its base and push it as a new branch. Never forces."""
    validate_branch(new_branch)
    with trusted_clone(url, branch, token) as path:
        git(["checkout", "--quiet", "-b", new_branch, _sha(base_commit)], path, token)
        git(["apply", "--index", "--binary", "-"], path, stdin=patch)
        git(["commit", "--quiet", "-m", message], path)
        commit = git(["rev-parse", "HEAD"], path).decode().strip()
        existing = git(["ls-remote", "--heads", "origin", f"refs/heads/{new_branch}"], path, token).decode()
        if existing:
            raise GitHubError("The target branch already exists", code="branch_exists")
        git(["push", "--quiet", "origin", f"HEAD:refs/heads/{new_branch}"], path, token)
        return commit


def _sha(value: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{40,64}", value):
        raise GitHubError("Workspace has no valid base commit", code="invalid_base_commit")
    return value
