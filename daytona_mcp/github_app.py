from __future__ import annotations

import os
import re
import time
from pathlib import PurePosixPath
from typing import Any

import httpx
import jwt


class GitHubApp:
    """Mint repository-scoped GitHub App installation tokens on demand."""

    def __init__(self, *, app_id: str | None = None, installation_id: str | None = None,
                 private_key: str | None = None, allowed_repositories: str | None = None,
                 http_client: httpx.AsyncClient | None = None):
        self.app_id = app_id or os.getenv("GITHUB_APP_ID", "")
        self.installation_id = installation_id or os.getenv("GITHUB_INSTALLATION_ID", "")
        key = private_key or os.getenv("GITHUB_APP_PRIVATE_KEY", "")
        self.private_key = key.replace("\\n", "\n")
        configured = allowed_repositories if allowed_repositories is not None else os.getenv("GITHUB_ALLOWED_REPOSITORIES", "")
        self.allowed_repositories = {item.strip().lower() for item in configured.split(",") if item.strip()}
        self.allow_all_repositories = "*" in self.allowed_repositories
        self._http = http_client

    @property
    def configured(self) -> bool:
        return bool(self.app_id and self.installation_id and self.private_key and self.allowed_repositories)

    def authorize_repository(self, repository: str) -> str:
        normalized = repository.strip().lower()
        parts = normalized.split("/")
        if len(parts) != 2 or any(not part or part in {".", ".."} for part in parts):
            raise ValueError("repository must use owner/name format")
        if not self.allow_all_repositories and normalized not in self.allowed_repositories:
            raise PermissionError(f"Repository {repository} is not in GITHUB_ALLOWED_REPOSITORIES.")
        if not self.configured:
            raise RuntimeError("GitHub App is not configured; set its App ID, installation ID, private key, and repository allowlist.")
        return normalized

    def _app_jwt(self) -> str:
        now = int(time.time())
        return jwt.encode({"iat": now - 30, "exp": now + 8 * 60, "iss": self.app_id},
                          self.private_key, algorithm="RS256")

    async def installation_token(self, repository: str, permissions: dict[str, str]) -> str:
        normalized = self.authorize_repository(repository)
        _, name = normalized.split("/", 1)
        url = f"https://api.github.com/app/installations/{self.installation_id}/access_tokens"
        payload = {"repositories": [name], "permissions": permissions}
        headers = {"Authorization": f"Bearer {self._app_jwt()}",
                   "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if self._http:
            response = await self._http.post(url, headers=headers, json=payload)
        else:
            async with httpx.AsyncClient(timeout=20) as client:
                response = await client.post(url, headers=headers, json=payload)
        if response.is_error:
            # Do not include request headers or token material in errors.
            raise RuntimeError(f"GitHub could not issue an installation token ({response.status_code}). Check app installation, permissions, and repository access.")
        data: dict[str, Any] = response.json()
        token = data.get("token")
        if not isinstance(token, str) or not token:
            raise RuntimeError("GitHub token endpoint returned no token.")
        return token

    async def repo_token(self, repository: str, *, write_contents: bool = False,
                         write_pull_requests: bool = False,
                         create_repositories: bool = False) -> str:
        permissions = {"contents": "write" if write_contents else "read"}
        if write_pull_requests:
            permissions["pull_requests"] = "write"
        if create_repositories:
            permissions["repository_creation"] = "write"
        return await self.installation_token(repository, permissions)

    async def api_request(self, method: str, url: str, token: str,
                          body: dict[str, Any] | None = None) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2022-11-28"}
        if self._http:
            response = await self._http.request(method, url, headers=headers, json=body)
        else:
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.request(method, url, headers=headers, json=body)
        if response.is_error:
            raise RuntimeError(f"GitHub API request failed ({response.status_code}). Check repository permissions and branch protection rules.")
        return response.json() if response.content else {}


def configured_git_identity() -> tuple[str, str]:
    """Return the Git author identity configured for this MCP deployment."""
    name = os.getenv("GIT_USERNAME", "").strip()
    email = os.getenv("GIT_EMAIL", "").strip()
    missing = [key for key, value in (("GIT_USERNAME", name), ("GIT_EMAIL", email)) if not value]
    if missing:
        raise RuntimeError(
            "Git author identity is not configured; set " + " and ".join(missing)
            + " in the FastMCP Cloud environment."
        )
    if "\n" in name or "\r" in name or "\n" in email or "\r" in email:
        raise ValueError("GIT_USERNAME and GIT_EMAIL must each be a single line.")
    return name, email


def parse_github_repository(url: str) -> str:
    """Return owner/name for a GitHub HTTPS or SSH URL; reject embedded credentials."""
    value = url.strip()
    if value.startswith("git@github.com:"):
        path = value.removeprefix("git@github.com:")
    else:
        parsed = httpx.URL(value)
        if parsed.host != "github.com" or parsed.scheme != "https":
            raise ValueError("Only https://github.com/owner/repo or git@github.com:owner/repo is supported.")
        if parsed.username or parsed.password:
            raise ValueError("Do not put Git credentials in the repository URL.")
        path = parsed.path.lstrip("/")
    path = path.removesuffix(".git").strip("/")
    parts = path.split("/")
    if len(parts) != 2 or not all(re.fullmatch(r"[A-Za-z0-9_.-]+", part) for part in parts):
        raise ValueError("GitHub URL must point to exactly one owner/repository.")
    return f"{parts[0]}/{parts[1]}".lower()


def validate_git_branch(branch: str) -> str:
    """Reject Git ref syntax that Git itself cannot safely accept."""
    if not isinstance(branch, str) or not branch or len(branch) > 240:
        raise ValueError("branch must contain 1 to 240 characters")
    invalid = set(" ~^:?*[\\")
    if (branch.startswith(("-", "/")) or branch.endswith(("/", "."))
            or ".." in branch or "@{" in branch or branch == "@"
            or any(ord(char) < 32 or ord(char) == 127 or char in invalid for char in branch)):
        raise ValueError("branch is not a valid Git branch name")
    components = branch.split("/")
    if any(not part or part.startswith(".") or part.endswith(".lock") for part in components):
        raise ValueError("branch is not a valid Git branch name")
    return branch


def validate_commit_paths(files: list[str], workspace: Any) -> list[str]:
    """Allow only explicit regular files within the project and outside secret paths."""
    if not isinstance(files, list) or not files:
        raise ValueError("files must be a non-empty list of explicit file paths")
    normalized: list[str] = []
    seen: set[str] = set()
    for path in files:
        if not isinstance(path, str) or not path.strip():
            raise ValueError("Every commit path must be a non-empty relative file path")
        workspace.validate_path(path)
        rel = str(PurePosixPath(path))
        if rel in {"", "."} or rel.startswith("-"):
            raise ValueError("Commit paths must name individual files")
        if rel.casefold() in seen:
            raise ValueError(f"Duplicate commit path: {path}")
        seen.add(rel.casefold())
        normalized.append(rel)
    return normalized

