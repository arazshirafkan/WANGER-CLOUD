from dataclasses import dataclass
from typing import Protocol

from app.errors import AppError, IntegrationError


@dataclass(frozen=True)
class RepoInfo:
    full_name: str
    default_branch: str
    private: bool
    can_push: bool


class GitHubError(IntegrationError):
    code = "github_error"


class GitHubClient(Protocol):
    def login(self) -> str: ...
    def list_repositories(self) -> list[RepoInfo]: ...
    def get_repository(self, full_name: str) -> RepoInfo: ...
    def branches(self, full_name: str) -> list[dict]: ...
    def commits(self, full_name: str, branch: str) -> list[dict]: ...
    def pull_requests(self, full_name: str) -> list[dict]: ...
    def ci_status(self, full_name: str, ref: str) -> dict: ...
    def create_pull_request(self, full_name: str, *, head: str, base: str, title: str, body: str) -> dict: ...
    def remote(self, full_name: str) -> tuple[str, str | None]:
        """(clone URL without credentials, token or None)"""


def validate_full_name(full_name: str) -> str:
    import re

    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}", full_name) or full_name.endswith(
        ("/.", "/..")
    ):
        raise AppError("Repository must look like owner/name", code="invalid_repository")
    return full_name


def validate_branch(name: str) -> str:
    import re

    if (
        not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._/+-]{0,199}", name)
        or ".." in name
        or "//" in name
        or name.endswith(("/", ".", ".lock"))
    ):
        raise AppError("Branch name is not valid", code="invalid_branch")
    return name
