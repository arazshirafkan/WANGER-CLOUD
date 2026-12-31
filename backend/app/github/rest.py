"""GitHub REST client, authenticated with a fine-grained personal access token or installation token."""

import httpx

from app.config import get_settings
from app.github.base import GitHubError, RepoInfo, validate_full_name


class GitHubRest:
    def __init__(self, token: str | None, transport: httpx.BaseTransport | None = None):
        self._token = token
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "wanger-cloud",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._http = httpx.Client(
            base_url=get_settings().github_api_url, headers=headers, timeout=20, transport=transport
        )

    def _request(self, method: str, path: str, **kwargs):
        try:
            response = self._http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise GitHubError("GitHub could not be reached", code="github_unreachable") from exc
        if response.is_success:
            return response.json()
        if response.status_code == 401:
            raise GitHubError("GitHub rejected the credential", code="github_authentication")
        limited = response.headers.get("x-ratelimit-remaining") == "0" or "retry-after" in response.headers
        if response.status_code == 429 or (response.status_code == 403 and limited):
            raise GitHubError("GitHub rate limit reached", code="github_rate_limited")
        if response.status_code == 403:
            raise GitHubError("The credential lacks permission for this operation", code="github_forbidden")
        if response.status_code == 404:
            raise GitHubError("Repository or resource not found, or not visible", code="github_not_found")
        raise GitHubError(f"GitHub returned status {response.status_code}")

    def _pages(self, path: str, params: dict | None = None, pages: int = 5) -> list[dict]:
        items: list[dict] = []
        for page in range(1, pages + 1):
            batch = self._request("GET", path, params={**(params or {}), "per_page": 100, "page": page})
            items += batch
            if len(batch) < 100:
                break
        return items

    @staticmethod
    def _repo(data: dict) -> RepoInfo:
        return RepoInfo(
            data["full_name"],
            data["default_branch"],
            data["private"],
            bool((data.get("permissions") or {}).get("push")),
        )

    def login(self) -> str:
        return self._request("GET", "/user")["login"]

    def list_repositories(self) -> list[RepoInfo]:
        return [self._repo(r) for r in self._pages("/user/repos", {"sort": "pushed"})]

    def get_repository(self, full_name: str) -> RepoInfo:
        return self._repo(self._request("GET", f"/repos/{validate_full_name(full_name)}"))

    def branches(self, full_name: str) -> list[dict]:
        rows = self._pages(f"/repos/{validate_full_name(full_name)}/branches")
        return [{"name": b["name"], "commit": b["commit"]["sha"]} for b in rows]

    def commits(self, full_name: str, branch: str) -> list[dict]:
        path = f"/repos/{validate_full_name(full_name)}/commits"
        return [
            {
                "sha": c["sha"],
                "message": c["commit"]["message"].split("\n")[0],
                "author": c["commit"]["author"]["name"],
                "date": c["commit"]["author"]["date"],
            }
            for c in self._request("GET", path, params={"sha": branch, "per_page": 30})
        ]

    @staticmethod
    def _pull(data: dict) -> dict:
        return {
            "number": data["number"],
            "title": data["title"],
            "state": "merged" if data.get("merged_at") else data["state"],
            "head": data["head"]["ref"],
            "base": data["base"]["ref"],
            "url": data["html_url"],
        }

    def pull_requests(self, full_name: str) -> list[dict]:
        path = f"/repos/{validate_full_name(full_name)}/pulls"
        return [self._pull(p) for p in self._request("GET", path, params={"state": "all", "per_page": 30})]

    def ci_status(self, full_name: str, ref: str) -> dict:
        from urllib.parse import quote

        path = f"/repos/{validate_full_name(full_name)}/commits/{quote(ref, safe='')}/check-runs"
        checks = [
            {"name": c["name"], "status": c["status"], "conclusion": c["conclusion"], "url": c["html_url"]}
            for c in self._request("GET", path, params={"per_page": 100})["check_runs"]
        ]
        return {"state": summarise(checks), "checks": checks}

    def create_pull_request(self, full_name: str, *, head: str, base: str, title: str, body: str) -> dict:
        path = f"/repos/{validate_full_name(full_name)}/pulls"
        return self._pull(self._request("POST", path, json={"head": head, "base": base, "title": title, "body": body}))

    def remote(self, full_name: str) -> tuple[str, str | None]:
        return f"{get_settings().github_web_url}/{validate_full_name(full_name)}.git", self._token


def summarise(checks: list[dict]) -> str:
    if not checks:
        return "none"
    if any(c["conclusion"] in ("failure", "timed_out", "cancelled", "action_required") for c in checks):
        return "failure"
    return "success" if all(c["status"] == "completed" for c in checks) else "pending"
