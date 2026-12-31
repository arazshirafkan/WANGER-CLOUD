"""Mock GitHub backed by real bare Git repositories on local disk.

Branches, commits, clones and pushes are genuine Git operations; only the GitHub API and its pull
requests are simulated. Each organization gets its own copy, so tenants cannot see each other's pushes.
"""

import json
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

from app.config import get_settings
from app.github.base import GitHubError, RepoInfo, validate_branch, validate_full_name
from app.github.gitops import git

DEMO = "demo/hello-wanger"
DEMO_FILES = {
    "README.md": "# hello-wanger\n\nA small Python project used by the Wanger Cloud demo.\n",
    "greeting.py": 'def greet(name: str) -> str:\n    return f"Hello, {name}!"\n',
    "test_greeting.py": (
        "import unittest\n\nfrom greeting import greet\n\n\n"
        "class GreetTest(unittest.TestCase):\n"
        "    def test_greets_by_name(self):\n"
        '        self.assertEqual(greet("Wanger"), "Hello, Wanger!")\n\n\n'
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
}


class MockGitHub:
    def __init__(self, organization_id: uuid.UUID):
        self.root = (get_settings().data_dir / "mock-github" / str(organization_id)).resolve()
        self._seed()

    def _path(self, full_name: str) -> Path:
        path = self.root / f"{validate_full_name(full_name)}.git"
        if not path.is_dir():
            raise GitHubError("Repository or resource not found, or not visible", code="github_not_found")
        return path

    def _seed(self) -> None:
        bare = self.root / f"{DEMO}.git"
        if bare.exists():
            return
        bare.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp) / "tree"
            tree.mkdir()
            git(["init", "--quiet", "-b", "main"], tree)
            for name, content in DEMO_FILES.items():
                (tree / name).write_text(content)
            git(["add", "-A"], tree)
            git(["commit", "--quiet", "-m", "Initial commit"], tree)
            staged = bare.with_name(f".{uuid.uuid4().hex}")
            git(["clone", "--quiet", "--bare", str(tree), str(staged)])
            try:
                staged.rename(bare)
            except OSError:  # another process seeded it first
                import shutil

                shutil.rmtree(staged, ignore_errors=True)

    def login(self) -> str:
        return "mock-user"

    def list_repositories(self) -> list[RepoInfo]:
        names = sorted(
            f"{p.parent.name}/{p.name.removesuffix('.git')}"
            for p in self.root.glob("*/*.git")
            if not p.name.startswith(".")
        )
        return [self.get_repository(n) for n in names]

    def get_repository(self, full_name: str) -> RepoInfo:
        self._path(full_name)
        return RepoInfo(full_name, "main", False, True)

    def branches(self, full_name: str) -> list[dict]:
        out = git(
            ["for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads"], self._path(full_name)
        ).decode()
        return [{"name": n, "commit": c} for n, c in (line.split() for line in out.splitlines())]

    def commits(self, full_name: str, branch: str) -> list[dict]:
        validate_branch(branch)
        out = git(
            ["log", "-30", "--format=%H%x1f%s%x1f%an%x1f%aI", f"refs/heads/{branch}", "--"],
            self._path(full_name),
        ).decode()
        keys = ("sha", "message", "author", "date")
        return [dict(zip(keys, line.split("\x1f"), strict=True)) for line in out.splitlines()]

    def _pulls_file(self, full_name: str) -> Path:
        return self._path(full_name) / "wanger-pulls.json"

    def pull_requests(self, full_name: str) -> list[dict]:
        path = self._pulls_file(full_name)
        return json.loads(path.read_text()) if path.exists() else []

    def ci_status(self, full_name: str, ref: str) -> dict:
        self._path(full_name)
        return {"state": "none", "checks": []}

    def create_pull_request(self, full_name: str, *, head: str, base: str, title: str, body: str) -> dict:
        pulls = self.pull_requests(full_name)
        if head not in {b["name"] for b in self.branches(full_name)}:
            raise GitHubError("Head branch does not exist", code="github_validation")
        number = len(pulls) + 1
        pull = {
            "number": number,
            "title": title,
            "state": "open",
            "head": head,
            "base": base,
            "url": f"mock://github/{full_name}/pull/{number}",
            "created_at": datetime.now(UTC).isoformat(),
        }
        self._pulls_file(full_name).write_text(json.dumps([pull, *pulls]))
        return pull

    def remote(self, full_name: str) -> tuple[str, str | None]:
        return f"file://{self._path(full_name)}", None
