from __future__ import annotations

import asyncio
import re
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastmcp import Context, FastMCP
from fastmcp.apps import AppConfig, ResourceCSP
from fastmcp.server.lifespan import lifespan as fastmcp_lifespan
from fastmcp.tools.base import ToolResult

from .advanced import register_advanced_tools
from .daytona import DaytonaManager, sandbox_state_name
from .edits import FileEditStore
from .github_app import (
    GitHubApp,
    configured_git_identity,
    parse_github_repository,
    validate_commit_paths,
    validate_git_branch,
)
from .nexus import SaviraNexusAPI, register_nexus_tools
from .store import ProjectStore
from .terminal import DaytonaTerminal, git_identity_config_command
from .workspace import SandboxWorkspace

_FILE_DIFF_URI = "ui://daytona-mcp/file-diff-v1.html"
_TERMINAL_URI = "ui://daytona-mcp/terminal-manager-v1.html"
_RESOURCE_APP = AppConfig(csp=ResourceCSP(connectDomains=[], resourceDomains=[]))
_FILE_APP = AppConfig(resource_uri=_FILE_DIFF_URI, visibility=["model", "app"])
_TERMINAL_APP = AppConfig(resource_uri=_TERMINAL_URI, visibility=["model", "app"])


@dataclass
class OpenWorkspace:
    project_id: str
    sandbox: Any
    path: str


class WorkspaceRuntime:
    def __init__(self, manager: DaytonaManager):
        self.manager = manager
        self.sessions: dict[str, OpenWorkspace] = {}

    async def open(self, project_id: str) -> tuple[str, OpenWorkspace]:
        sandbox, path = await self.manager.get_project_sandbox(project_id)
        token = secrets.token_urlsafe(32)
        session = OpenWorkspace(project_id, sandbox, path)
        self.manager.store.create_workspace_session(token, project_id, sandbox.id, path)
        self.sessions[token] = session
        return token, session

    async def get(self, token: str, *, touch_activity: bool = True) -> OpenWorkspace:
        # Read the durable capability on every call so revocation/expiry is
        # consistent across workers, not just in this process's local cache.
        saved = self.manager.store.get_workspace_session(token)
        if saved is None:
            self.sessions.pop(token, None)
            raise ValueError("Invalid or expired workspace_session. Call open_project to open a project.")
        session = self.sessions.get(token)
        if session is None:
            project = self.manager.store.get_project(saved["project_id"])
            if not project or project.get("sandbox_id") != saved["sandbox_id"]:
                self.manager.store.delete_workspace_session(token)
                raise ValueError("This workspace_session no longer matches the project's registered sandbox. Call open_project again.")
            sandbox, path = await self.manager.get_project_sandbox(saved["project_id"], create=False)
            if sandbox.id != saved["sandbox_id"] or path != saved["workspace_path"]:
                self.manager.store.delete_workspace_session(token)
                raise ValueError("This workspace_session no longer matches the project's active sandbox. Call open_project again.")
            session = OpenWorkspace(saved["project_id"], sandbox, path)
            self.sessions[token] = session
        elif (session.project_id != saved["project_id"]
              or session.sandbox.id != saved["sandbox_id"]):
            self.sessions.pop(token, None)
            raise ValueError("This workspace_session no longer matches its persisted project and sandbox.")
        elif session.path != saved["workspace_path"]:
            # Repository checkout can move the project root after open_project.
            session.path = saved["workspace_path"]
        if touch_activity:
            if self.manager.is_project_stopping(session.project_id):
                raise ValueError(
                    "This sandbox is being stopped after inactivity. Call open_project again to resume it."
                )
            if self.manager.is_auto_stopped(session.project_id):
                raise ValueError(
                    "This sandbox was stopped after inactivity. Call open_project again to restart the same sandbox."
                )
            self.manager.touch_project(session.project_id)
        return session

    async def revoke(self, token: str) -> None:
        self.sessions.pop(token, None)
        self.manager.store.delete_workspace_session(token)


def create_server(
    database_url: str,
    manager: DaytonaManager | None = None,
    github_app: GitHubApp | None = None,
    nexus_api: SaviraNexusAPI | None = None,
) -> tuple[FastMCP, ProjectStore, WorkspaceRuntime]:
    store = manager.store if manager else ProjectStore(database_url)
    daytona = manager or DaytonaManager(store)
    runtime = WorkspaceRuntime(daytona)
    nexus = nexus_api or SaviraNexusAPI()
    project_open_locks: dict[str, asyncio.Lock] = {}
    github = github_app or GitHubApp()
    edits = FileEditStore()
    terminal = DaytonaTerminal(store)
    advanced_cleanup = None
    advanced_has_active_ptys = lambda _sessions: False

    def project_has_active_work(project_id: str) -> bool:
        workspace_sessions = {
            token for token, session in runtime.sessions.items()
            if session.project_id == project_id
        }
        return (
            terminal.has_active_commands(project_id)
            or advanced_has_active_ptys(workspace_sessions)
        )

    @fastmcp_lifespan
    async def lifespan(_server):
        idle_monitor_task = None
        try:
            daytona.apply_idle_policy()
            if daytona.idle_timeout_minutes > 0:
                idle_monitor_task = asyncio.create_task(
                    daytona.monitor_idle_sandboxes(project_has_active_work)
                )
            yield {}
        finally:
            if idle_monitor_task is not None:
                idle_monitor_task.cancel()
                await asyncio.gather(idle_monitor_task, return_exceptions=True)
            try:
                if advanced_cleanup:
                    await advanced_cleanup()
            finally:
                try:
                    await nexus.close()
                finally:
                    await daytona.close()

    mcp = FastMCP("Savira Nexus MCP", lifespan=lifespan)

    @mcp.resource(_FILE_DIFF_URI, name="Daytona file diff review",
                  description="Review, accept, reject, and revert Daytona workspace edits.",
                  mime_type="text/html;profile=mcp-app", app=_RESOURCE_APP)
    def file_diff_ui() -> str:
        return (Path(__file__).resolve().parent / "mcp_resources" / "file_diff.html").read_text(encoding="utf-8")

    @mcp.resource(_TERMINAL_URI, name="Daytona command monitor",
                  description="View live command output and stop processes running in Daytona.",
                  mime_type="text/html;profile=mcp-app", app=_RESOURCE_APP)
    def terminal_ui() -> str:
        return (Path(__file__).resolve().parent / "mcp_resources" / "terminal_manager.html").read_text(encoding="utf-8")

    @mcp.tool
    def list_projects() -> list[dict[str, Any]]:
        """List configured projects and their persistent Daytona sandbox IDs.

When to use: List configured projects and their persistent Daytona sandbox IDs.

Arguments: This tool takes no caller-supplied arguments.

Returns: list[dict[str, Any]]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Operational guidance: use the returned identifiers and status fields to drive the next step. If the tool reports a limitation or failure, explain it accurately and do not claim the requested action succeeded."""
        return store.list_projects()

    @mcp.tool
    def create_project(project_id: str, name: str, repo_url: str | None = None,
                       default_branch: str = "main") -> dict[str, Any]:
        """Register a project. Its Daytona sandbox is created only by open_project.

When to use: Register a project. Its Daytona sandbox is created only by open_project.

Arguments:
- project_id (str; required): Stable ID of the registered project. Use the exact ID from list_projects; it selects that project's persistent sandbox.
- name (str; required): Name or identifier of the Daytona resource. Use the exact name returned by its corresponding create/list tool.
- repo_url (str | None; optional; default=None): GitHub repository URL registered to the project. The server validates and scopes GitHub App access to this repository.
- default_branch (str; optional; default='main'): Branch to use when initializing a repository/project, commonly 'main'.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Workflow: registration does not create a sandbox. Call open_project after registration to create/reuse the persistent Daytona sandbox and obtain a workspace_session."""
        if (not project_id or len(project_id) > 80
                or not project_id[0].isalnum()
                or any(not (char.isalnum() or char in "._-") for char in project_id)):
            raise ValueError("project_id must start with a letter or number and contain only letters, numbers, dot, underscore, or dash (max 80)")
        if not name.strip() or len(name) > 200:
            raise ValueError("name must contain 1 to 200 characters")
        validate_git_branch(default_branch)
        if repo_url:
            parse_github_repository(repo_url)
        return store.create_project(
            project_id,
            name,
            repo_url,
            default_branch,
            idle_timeout_minutes=daytona.idle_timeout_minutes,
            auto_shutdown=daytona.idle_timeout_minutes > 0,
        )

    async def ensure_repository_checkout(session: OpenWorkspace, project: dict[str, Any]) -> dict[str, Any]:
        if not project or not project.get("repo_url"):
            raise ValueError("This project has no registered repository. Create it with repo_url first.")
        repo = parse_github_repository(project["repo_url"])

        async def verify_checkout(path: str):
            status = await session.sandbox.git.status(path)
            origin = await session.sandbox.git.remote_get(path, "origin")
            if not origin or parse_github_repository(origin) != repo:
                raise ValueError("The checkout origin does not match the registered repository.")
            return status

        cloned_now = False
        clone_path = session.path
        try:
            status = await verify_checkout(clone_path)
        except Exception:  # noqa: BLE001 - verify by probing Git; preserve any existing workspace content
            entries = await session.sandbox.fs.list_files(session.path)
            if entries:
                clone_path = session.path.rstrip("/") + "/repository"
                repo_entry = next((entry for entry in entries
                                   if str(getattr(entry, "path", "")).rstrip("/") == clone_path), None)
                if repo_entry is not None and not getattr(repo_entry, "is_dir", False):
                    raise RuntimeError("Cannot clone repository: a file named 'repository' already exists in the workspace.")
                if repo_entry is None:
                    await session.sandbox.fs.create_folder(clone_path, "755")
                nested_entries = await session.sandbox.fs.list_files(clone_path)
                if nested_entries:
                    try:
                        status = await verify_checkout(clone_path)
                    except Exception:  # noqa: BLE001 - never overwrite files in a nested destination
                        names = [str(getattr(entry, "name", "")) for entry in nested_entries[:12]]
                        visible_names = ", ".join(name for name in names if name) or "existing files"
                        raise RuntimeError(
                            "The repository destination already contains files but is not a checkout of the "
                            f"registered repository ({visible_names}). No files were changed."
                        ) from None
                    session.path = clone_path
                    store.set_workspace_path(session.project_id, clone_path)
                    store.mark_repository_initialized(session.project_id)
                    store.update_current_branch(session.project_id, getattr(status, "current_branch", project["default_branch"]))
                    return {"url": f"https://github.com/{repo}.git",
                            "branch": getattr(status, "current_branch", project["default_branch"]),
                            "verified": True, "cloned_now": False,
                            "workspace_path": clone_path}

            configured_fields = {
                "GITHUB_APP_ID": bool(github.app_id),
                "GITHUB_INSTALLATION_ID": bool(github.installation_id),
                "GITHUB_APP_PRIVATE_KEY": bool(github.private_key),
                "GITHUB_ALLOWED_REPOSITORIES": bool(github.allowed_repositories),
            }
            if not github.configured and any(configured_fields.values()):
                missing = [name for name, present in configured_fields.items() if not present]
                raise RuntimeError(
                    "GitHub App configuration is incomplete in this running MCP process; "
                    f"missing: {', '.join(missing)}. Restart or redeploy after setting these variables."
                )

            credentials = {}
            if github.configured:
                credentials = {"username": "x-access-token", "password": await github.repo_token(repo)}
            try:
                await session.sandbox.git.clone(
                    url=f"https://github.com/{repo}.git", path=clone_path,
                    branch=project["default_branch"], **credentials,
                )
            except Exception as exc:  # noqa: BLE001 - redact credentials while retaining useful provider diagnostics
                details = str(exc)
                for secret in (credentials.get("password"), credentials.get("username")):
                    if secret:
                        details = details.replace(secret, "[REDACTED]")
                details = details.replace(project["repo_url"], f"https://github.com/{repo}.git")
                if "could not read Username" in details and not credentials:
                    details += (
                        " Configure GITHUB_PERSONAL_ACCESS_TOKEN (or GITHUB_TOKEN/GH_TOKEN) "
                        "with access to this repository, or configure all four GitHub App variables."
                    )
                raise RuntimeError(f"Daytona repository clone failed: {details[:800]}") from None

            try:
                status = await verify_checkout(clone_path)
            except Exception as exc:  # noqa: BLE001 - a successful clone response is not proof of a usable checkout
                raise RuntimeError(
                    "Daytona returned from clone, but the repository checkout could not be verified "
                    f"({type(exc).__name__}). Check the Daytona sandbox logs and workspace path."
                ) from None
            cloned_now = True

        if clone_path != session.path:
            session.path = clone_path
            store.set_workspace_path(session.project_id, clone_path)
            store.update_workspace_sessions_path(session.project_id, session.sandbox.id, clone_path)
        store.mark_repository_initialized(session.project_id)
        store.update_current_branch(session.project_id, getattr(status, "current_branch", project["default_branch"]))
        return {
            "url": f"https://github.com/{repo}.git",
            "branch": getattr(status, "current_branch", project["default_branch"]),
            "verified": True,
            "cloned_now": cloned_now,
            "workspace_path": clone_path,
        }

    @mcp.tool
    async def open_project(project_id: str) -> dict[str, Any]:
        """Open/create the project's persistent Daytona sandbox; returns session token.

When to use: Open/create the project's persistent Daytona sandbox; returns session token.

Arguments:
- project_id (str; required): Stable ID of the registered project. Use the exact ID from list_projects; it selects that project's persistent sandbox.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Workflow: call list_projects first if the project ID is unknown. This opens or reuses the persistent sandbox, verifies/clones its registered repository when configured, and returns the workspace_session required by project-scoped tools."""
        lock = project_open_locks.setdefault(project_id, asyncio.Lock())
        async with lock:
            project_record = store.get_project(project_id)
            if project_record and project_record.get("sandbox_id") and nexus.configured:
                try:
                    ownership = await nexus.get_sandbox_ownership(project_record["sandbox_id"])
                except RuntimeError as exc:
                    if "HTTP 404" not in str(exc):
                        raise
                else:
                    if ownership.get("occupied"):
                        raise ValueError(
                            "This sandbox is currently owned by another agent session. "
                            "Use nexus_start_agent_session and nexus_switch_task to select work, "
                            "or wait until its owner releases the sandbox."
                        )
            token, session = await runtime.open(project_id)
            try:
                project = store.get_project(project_id)
                repository = await ensure_repository_checkout(session, project) if project and project.get("repo_url") else None
                return {"project_id": project_id, "workspace_session": token,
                        "sandbox_id": session.sandbox.id,
                        "sandbox_state": sandbox_state_name(session.sandbox, "started"),
                        "workspace_path": session.path,
                        "repository": repository}
            except Exception:
                await runtime.revoke(token)
                raise

    @mcp.tool
    async def clone_repository(workspace_session: str) -> dict[str, Any]:
        """Clone or verify the repository registered to this project, without overwriting workspace files.

When to use: Clone or verify the repository registered to this project, without overwriting workspace files.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        session = await runtime.get(workspace_session)
        project = store.get_project(session.project_id)
        result = await ensure_repository_checkout(session, project)
        return {"project_id": session.project_id, "workspace_path": session.path, "repository": result}

    @mcp.tool
    async def check_github_repository_access(workspace_session: str) -> dict[str, Any]:
        """Check whether this running MCP can authenticate to the project's registered GitHub repository.

When to use: Check whether this running MCP can authenticate to the project's registered GitHub repository.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        session = await runtime.get(workspace_session)
        project = store.get_project(session.project_id)
        if not project or not project.get("repo_url"):
            raise ValueError("This project has no registered GitHub repository.")
        repo = parse_github_repository(project["repo_url"])
        missing = github.missing_configuration
        if missing:
            return {"repository": repo, "authenticated": False, "missing_variables": missing,
                    "auth_method": github.auth_mode_for_repository(repo),
                    "message": "GitHub credentials are missing from the running MCP process."}
        try:
            token = await github.repo_token(repo)
            owner, name = repo.split("/", 1)
            data = await github.api_request("GET", f"https://api.github.com/repos/{quote(owner)}/{quote(name)}", token)
            return {"repository": data.get("full_name", repo), "authenticated": True,
                    "private": data.get("private"), "default_branch": data.get("default_branch"),
                    "auth_method": github.auth_mode_for_repository(repo),
                    "message": "GitHub credentials successfully read this repository."}
        except Exception as exc:  # noqa: BLE001 - safe diagnostics only; tokens are never returned
            return {"repository": repo, "authenticated": False,
                    "error": str(exc)[:500], "message": "Token issuance or repository access failed."}

    @mcp.tool
    async def create_github_repository(
        workspace_session: str, name: str, private: bool = True,
        organization: str | None = None, description: str = "", auto_init: bool = True,
    ) -> dict[str, Any]:
        """Create a GitHub repository with a Personal Access Token and register it to this project.

When to use: Create a new GitHub repository for the currently open project.

Arguments:
- workspace_session (str; required): Session token returned by open_project.
- name (str; required): New repository name.
- private (bool; optional; default=True): Create a private repository unless explicitly set false.
- organization (str | None; optional): GitHub organization that should own the repository. Omit to use the PAT owner.
- description (str; optional): Repository description.
- auto_init (bool; optional; default=True): Initialize the repository with a README.

Returns: Repository URL, visibility, and project registration details.

Important behavior:
- Requires GITHUB_PERSONAL_ACCESS_TOKEN, GITHUB_TOKEN, or GH_TOKEN with repository-creation permission.
- The current project must not already have a registered GitHub repository.
- The newly created repository is registered to this project for subsequent open_project/clone_repository calls."""
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", name or ""):
            raise ValueError("name must be a valid GitHub repository name")
        if organization is not None and not re.fullmatch(r"[A-Za-z0-9_.-]{1,39}", organization):
            raise ValueError("organization must be a valid GitHub account or organization name")
        session = await runtime.get(workspace_session)
        project = store.get_project(session.project_id)
        if project and project.get("repo_url"):
            raise ValueError(
                "This project already has a registered GitHub repository. "
                "Use a separate project or update its repository registration first."
            )
        token = github.require_personal_access_token()
        endpoint = (
            f"https://api.github.com/orgs/{quote(organization)}/repos"
            if organization else "https://api.github.com/user/repos"
        )
        data = await github.api_request(
            "POST", endpoint, token,
            {
                "name": name,
                "private": bool(private),
                "description": description,
                "auto_init": bool(auto_init),
            },
        )
        full_name = data.get("full_name")
        clone_url = data.get("clone_url")
        if not full_name or not clone_url:
            raise RuntimeError("GitHub created a repository but did not return its full name and clone URL.")
        default_branch = data.get("default_branch") or "main"
        store.set_project_repository(session.project_id, clone_url, default_branch)
        return {
            "repository": full_name,
            "private": data.get("private", bool(private)),
            "url": data.get("html_url"),
            "clone_url": clone_url,
            "default_branch": default_branch,
            "registered_to_project": session.project_id,
        }

    @mcp.tool
    async def fork_github_repository(workspace_session: str, organization: str | None = None,
                                     name: str | None = None,
                                     default_branch_only: bool = False) -> dict[str, Any]:
        """Fork the registered GitHub repository using the configured GitHub App installation.

When to use: Fork the registered GitHub repository using the configured GitHub App installation.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- organization (str | None; optional; default=None): Optional GitHub account or organization that should own the fork.
- name (str | None; optional; default=None): Name or identifier of the Daytona resource. Use the exact name returned by its corresponding create/list tool.
- default_branch_only (bool; optional; default=False): When true, create a fork containing only the source repository's default branch.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        if organization is not None and not re.fullmatch(r"[A-Za-z0-9_.-]{1,39}", organization):
            raise ValueError("organization must be a valid GitHub account or organization name")
        if name is not None and not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", name):
            raise ValueError("name must be a valid GitHub repository name")
        session = await runtime.get(workspace_session)
        repo = repository_for(session)
        token = await github.repo_token(repo, create_repositories=True)
        owner, repository_name = repo.split("/", 1)
        body: dict[str, Any] = {"default_branch_only": default_branch_only}
        if organization:
            body["organization"] = organization
        if name:
            body["name"] = name
        data = await github.api_request(
            "POST", f"https://api.github.com/repos/{quote(owner)}/{quote(repository_name)}/forks",
            token, body,
        )
        return {
            "source_repository": repo,
            "fork_repository": data.get("full_name"),
            "clone_url": data.get("clone_url"),
            "html_url": data.get("html_url"),
            "status": "forking",
            "note": "GitHub creates forks asynchronously. Register the returned clone_url as a new project, then open it after GitHub finishes creating it.",
        }

    @mcp.tool
    async def start_project_sandbox(project_id: str) -> dict[str, Any]:
        """Start or create the Daytona sandbox associated with a project.

When to use: Start or create the Daytona sandbox associated with a project.

Arguments:
- project_id (str; required): Stable ID of the registered project. Use the exact ID from list_projects; it selects that project's persistent sandbox.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Operational guidance: use the returned identifiers and status fields to drive the next step. If the tool reports a limitation or failure, explain it accurately and do not claim the requested action succeeded."""
        return await daytona.start_project(project_id)

    @mcp.tool
    async def stop_project_sandbox(project_id: str) -> dict[str, Any]:
        """Stop the project's Daytona sandbox. Daytona retains its filesystem.

When to use: Stop the project's Daytona sandbox. Daytona retains its filesystem.

Arguments:
- project_id (str; required): Stable ID of the registered project. Use the exact ID from list_projects; it selects that project's persistent sandbox.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Side effects: this operation changes or controls remote workspace/GitHub state. Verify the target and scope before calling; do not broaden the requested operation."""
        return await daytona.stop_project(project_id)

    @mcp.tool
    async def restart_project_sandbox(project_id: str) -> dict[str, Any]:
        """Restart the project's Daytona sandbox.

When to use: Restart the project's Daytona sandbox.

Arguments:
- project_id (str; required): Stable ID of the registered project. Use the exact ID from list_projects; it selects that project's persistent sandbox.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Operational guidance: use the returned identifiers and status fields to drive the next step. If the tool reports a limitation or failure, explain it accurately and do not claim the requested action succeeded."""
        return await daytona.restart_project(project_id)

    @mcp.tool
    async def list_directory(workspace_session: str, path: str = ".") -> list[dict[str, Any]]:
        """List entries in a project directory inside Daytona.

When to use: List entries in a project directory inside Daytona.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- path (str; optional; default='.'): Path relative to the project workspace root unless the tool explicitly documents another base. Use '.' for the workspace root.

Returns: list[dict[str, Any]]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        s = await runtime.get(workspace_session)
        return await SandboxWorkspace(s.sandbox, s.path).list_directory(path)

    @mcp.tool
    async def get_file_info(workspace_session: str, path: str) -> dict[str, Any]:
        """Get metadata for a file or directory in Daytona.

When to use: Get metadata for a file or directory in Daytona.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- path (str; required): Path relative to the project workspace root unless the tool explicitly documents another base. Use '.' for the workspace root.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        s = await runtime.get(workspace_session)
        return await SandboxWorkspace(s.sandbox, s.path).get_file_info(path)

    @mcp.tool
    async def delete_file(workspace_session: str, path: str, recursive: bool = False) -> dict[str, Any]:
        """Delete an item inside the Daytona project workspace, optionally recursively.

When to use: Delete an item inside the Daytona project workspace, optionally recursively.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- path (str; required): Path relative to the project workspace root unless the tool explicitly documents another base. Use '.' for the workspace root.
- recursive (bool; optional; default=False): When true, apply the operation recursively to a directory and its descendants. Use only when the user explicitly intends the full subtree.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Side effects: this operation changes or controls remote workspace/GitHub state. Verify the target and scope before calling; do not broaden the requested operation."""
        s = await runtime.get(workspace_session)
        return await SandboxWorkspace(s.sandbox, s.path).delete_file(path, recursive)

    @mcp.tool
    async def read_file(workspace_session: str, path: str, start_line: int | None = None,
                        end_line: int | None = None, max_bytes: int = 2_000_000) -> dict[str, Any]:
        """Read UTF-8 text or selected 1-based lines from a Daytona project file.

When to use: Read UTF-8 text or selected 1-based lines from a Daytona project file.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- path (str; required): Path relative to the project workspace root unless the tool explicitly documents another base. Use '.' for the workspace root.
- start_line (int | None; optional; default=None): Inclusive, 1-based starting line number. Use together with end_line to read or replace a specific line range.
- end_line (int | None; optional; default=None): Inclusive, 1-based ending line number. Must be greater than or equal to start_line.
- max_bytes (int; optional; default=2000000): Maximum number of bytes to return in this response. Increase only when more output is genuinely needed.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        s = await runtime.get(workspace_session)
        return await SandboxWorkspace(s.sandbox, s.path).read_file(path, start_line, end_line, max_bytes)

    @mcp.tool
    async def write_file(workspace_session: str, path: str, content: str,
                         mode: str = "overwrite") -> dict[str, Any]:
        """Write or append UTF-8 text inside the Daytona project.

When to use: Write or append UTF-8 text inside the Daytona project.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- path (str; required): Path relative to the project workspace root unless the tool explicitly documents another base. Use '.' for the workspace root.
- content (str; required): Text or payload to write/send. For file writes this is the complete content unless mode says append.
- mode (str; optional; default='overwrite'): Operation mode controlling whether content is overwritten/appended or how a change is applied. Use only documented values.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Side effects: this operation changes or controls remote workspace/GitHub state. Verify the target and scope before calling; do not broaden the requested operation."""
        s = await runtime.get(workspace_session)
        return await SandboxWorkspace(s.sandbox, s.path).write_file(path, content, mode)

    @mcp.tool
    async def create_directory(workspace_session: str, path: str) -> dict[str, Any]:
        """Create a directory under the Daytona project workspace.

When to use: Create a directory under the Daytona project workspace.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- path (str; required): Path relative to the project workspace root unless the tool explicitly documents another base. Use '.' for the workspace root.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        s = await runtime.get(workspace_session)
        return await SandboxWorkspace(s.sandbox, s.path).create_directory(path)

    @mcp.tool
    async def replace_text(workspace_session: str, path: str, old_text: str, new_text: str,
                           replace_all: bool = False) -> dict[str, Any]:
        """Replace an exact text block in a file without rewriting it manually.

When to use: Replace an exact text block in a file without rewriting it manually.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- path (str; required): Path relative to the project workspace root unless the tool explicitly documents another base. Use '.' for the workspace root.
- old_text (str; required): Exact existing text to find. Include enough surrounding context to make the match unambiguous.
- new_text (str; required): Text to substitute for old_text. Use replace_all only when every occurrence should change.
- replace_all (bool; optional; default=False): Input value for replace all. Follow the declared type and constraints in the input schema.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        s = await runtime.get(workspace_session)
        return await SandboxWorkspace(s.sandbox, s.path).replace_text(path, old_text, new_text, replace_all)

    @mcp.tool
    async def edit_file_lines(workspace_session: str, path: str, start_line: int, end_line: int,
                              replacement: str) -> dict[str, Any]:
        """Replace an inclusive 1-based line range with new text.

When to use: Replace an inclusive 1-based line range with new text.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- path (str; required): Path relative to the project workspace root unless the tool explicitly documents another base. Use '.' for the workspace root.
- start_line (int; required): Inclusive, 1-based starting line number. Use together with end_line to read or replace a specific line range.
- end_line (int; required): Inclusive, 1-based ending line number. Must be greater than or equal to start_line.
- replacement (str; required): Replacement text for the selected content or line range.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        s = await runtime.get(workspace_session)
        return await SandboxWorkspace(s.sandbox, s.path).edit_file_lines(path, start_line, end_line, replacement)

    @mcp.tool
    async def search_files(workspace_session: str, pattern: str = "*",
                           content_pattern: str | None = None, max_results: int = 100) -> list[dict[str, Any]]:
        """Search project filenames and optionally regex-match UTF-8 file contents.

When to use: Search project filenames and optionally regex-match UTF-8 file contents.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- pattern (str; optional; default='*'): Filename glob or search pattern. If content_pattern is supplied, the tool may also interpret it as a regular expression.
- content_pattern (str | None; optional; default=None): Regular expression used to match file contents. Escape regex metacharacters when you intend literal text.
- max_results (int; optional; default=100): Input value for max results. Follow the declared type and constraints in the input schema.

Returns: list[dict[str, Any]]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        s = await runtime.get(workspace_session)
        return await SandboxWorkspace(s.sandbox, s.path).search_files(pattern, content_pattern, max_results)

    @mcp.tool(app=_TERMINAL_APP)
    async def open_terminal_session(workspace_session: str) -> ToolResult:
        """Open the live terminal panel for commands running in this Daytona project.

When to use: Open the live terminal panel for commands running in this Daytona project.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.

Returns: ToolResult. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        s = await runtime.get(workspace_session)
        await terminal.ensure_session(workspace_session, s.sandbox, s.project_id)
        payload = {"workspace_session": workspace_session, "project_id": s.project_id,
                   "sandbox_id": s.sandbox.id}
        return ToolResult(content="Daytona terminal is ready. Commands started for this workspace will appear here.",
                          structured_content=payload,
                          meta={"ui": {"resourceUri": _TERMINAL_URI}, "ui/resourceUri": _TERMINAL_URI})

    @mcp.tool(app=_TERMINAL_APP)
    async def execute_command(ctx: Context, workspace_session: str, command: str,
                              cwd: str = ".", label: str | None = None) -> ToolResult:
        """Start a shell command asynchronously in Daytona. Its live output appears in the terminal panel.

When to use: Start a shell command asynchronously in Daytona. Its live output appears in the terminal panel.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- command (str; required): Explicit shell command to run in the sandbox. Do not assume a package manager or script; inspect the project first when unsure.
- cwd (str; optional; default='.'): Working directory for the operation, relative to the project workspace root. Defaults to '.'.
- label (str | None; optional; default=None): Input value for label. Follow the declared type and constraints in the input schema.

Returns: ToolResult. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Execution pattern: command startup may return before completion. Save process_id, then poll get_process_status/get_process_output or the matching result tool until a terminal status is reported.
- Git identity: terminal commands receive GIT_USERNAME/GIT_EMAIL as Git author and committer environment values, so shell-created commits use the configured identity."""
        s = await runtime.get(workspace_session)
        if not command.strip():
            raise ValueError("command must not be empty")
        selected = SandboxWorkspace(s.sandbox, s.path)
        full_cwd = selected.validate_path(cwd)
        await ctx.report_progress(progress=0, total=1, message="Starting command in Daytona")
        git_identity = configured_git_identity()
        identity_command = git_identity_config_command(git_identity)
        identity_result = await s.sandbox.process.exec(identity_command, cwd=s.path, timeout=20)
        if getattr(identity_result, "exit_code", None) != 0:
            raise RuntimeError("Could not configure the Git author and committer identity in the Daytona sandbox.")
        result = await terminal.start(
            workspace_session, s.sandbox, full_cwd, command, label,
            project_id=s.project_id, git_identity=git_identity,
        )
        result.update({"workspace_session": workspace_session, "project_id": s.project_id,
                       "sandbox_id": s.sandbox.id})
        await ctx.report_progress(progress=1, total=1, message="Command started; live output is in the Daytona terminal panel")
        return ToolResult(content=f"Started command in Daytona: {result['label']} ({result['status']}).",
                          structured_content=result,
                          meta={"ui": {"resourceUri": _TERMINAL_URI}, "ui/resourceUri": _TERMINAL_URI})

    @mcp.tool(app=AppConfig(visibility=["app"]))
    async def list_terminal_sessions(workspace_session: str) -> dict[str, Any]:
        """List commands owned by this open Daytona workspace for the terminal app.

When to use: List commands owned by this open Daytona workspace for the terminal app.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        s = await runtime.get(workspace_session)
        await terminal.ensure_session(workspace_session, s.sandbox, s.project_id)
        return await terminal.list_commands(workspace_session, s.sandbox)

    @mcp.tool(app=AppConfig(visibility=["app"]))
    async def terminal_ui_read_output(workspace_session: str, process_id: str,
                                      stdout_offset: int = 0, stderr_offset: int = 0,
                                      max_bytes: int = 65536) -> dict[str, Any]:
        """Read new command output bytes for the live Daytona terminal panel.

When to use: Read new command output bytes for the live Daytona terminal panel.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- process_id (str; required): Process identifier returned when the command was started. It is scoped to the current MCP workspace/session.
- stdout_offset (int; optional; default=0): Byte offset into stdout from which to read. Pass the returned next offset on the next poll to avoid repeating output.
- stderr_offset (int; optional; default=0): Byte offset into stderr from which to read. Pass the returned next offset on the next poll to avoid repeating output.
- max_bytes (int; optional; default=65536): Maximum number of bytes to return in this response. Increase only when more output is genuinely needed.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        s = await runtime.get(workspace_session)
        await terminal.ensure_session(workspace_session, s.sandbox, s.project_id)
        return await terminal.read_output(
            workspace_session, process_id, s.sandbox, stdout_offset, stderr_offset, max_bytes,
        )

    @mcp.tool(app=AppConfig(visibility=["app"]))
    async def terminal_ui_stop_process(workspace_session: str, process_id: str) -> dict[str, Any]:
        """Send Ctrl+C to one running Daytona command from the terminal panel.

When to use: Send Ctrl+C to one running Daytona command from the terminal panel.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- process_id (str; required): Process identifier returned when the command was started. It is scoped to the current MCP workspace/session.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Side effects: this operation changes or controls remote workspace/GitHub state. Verify the target and scope before calling; do not broaden the requested operation."""
        s = await runtime.get(workspace_session)
        return await terminal.stop(workspace_session, process_id, s.sandbox)

    @mcp.tool
    async def get_process_status(workspace_session: str, process_id: str) -> dict[str, Any]:
        """Get the status, exact command, working directory, and exit code for a Daytona command.

When to use: Get the status, exact command, working directory, and exit code for a Daytona command.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- process_id (str; required): Process identifier returned when the command was started. It is scoped to the current MCP workspace/session.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        s = await runtime.get(workspace_session)
        await terminal.ensure_session(workspace_session, s.sandbox, s.project_id)
        return await terminal.status(workspace_session, process_id, s.sandbox)

    @mcp.tool
    async def get_process_output(workspace_session: str, process_id: str,
                                 stdout_offset: int = 0, stderr_offset: int = 0,
                                 max_bytes: int = 65536) -> dict[str, Any]:
        """Fetch incremental stdout and stderr output for a Daytona command.

When to use: Fetch incremental stdout and stderr output for a Daytona command.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- process_id (str; required): Process identifier returned when the command was started. It is scoped to the current MCP workspace/session.
- stdout_offset (int; optional; default=0): Byte offset into stdout from which to read. Pass the returned next offset on the next poll to avoid repeating output.
- stderr_offset (int; optional; default=0): Byte offset into stderr from which to read. Pass the returned next offset on the next poll to avoid repeating output.
- max_bytes (int; optional; default=65536): Maximum number of bytes to return in this response. Increase only when more output is genuinely needed.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        s = await runtime.get(workspace_session)
        await terminal.ensure_session(workspace_session, s.sandbox, s.project_id)
        return await terminal.read_output(
            workspace_session, process_id, s.sandbox, stdout_offset, stderr_offset, max_bytes,
        )

    @mcp.tool
    async def terminate_process(workspace_session: str, process_id: str) -> dict[str, Any]:
        """Interrupt one running command in the current Daytona workspace.

When to use: Interrupt one running command in the current Daytona workspace.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- process_id (str; required): Process identifier returned when the command was started. It is scoped to the current MCP workspace/session.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Side effects: this operation changes or controls remote workspace/GitHub state. Verify the target and scope before calling; do not broaden the requested operation."""
        s = await runtime.get(workspace_session)
        return await terminal.stop(workspace_session, process_id, s.sandbox)

    @mcp.tool
    async def get_process_result(workspace_session: str, process_id: str,
                                 tail_chars: int = 65536) -> dict[str, Any]:
        """Get final status and bounded output tails for a Daytona command.

When to use: Get final status and bounded output tails for a Daytona command.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- process_id (str; required): Process identifier returned when the command was started. It is scoped to the current MCP workspace/session.
- tail_chars (int; optional; default=65536): Maximum number of trailing characters to include from captured process output.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        s = await runtime.get(workspace_session)
        await terminal.ensure_session(workspace_session, s.sandbox, s.project_id)
        return await terminal.result(workspace_session, process_id, s.sandbox, tail_chars)

    @mcp.tool(app=_FILE_APP)
    async def propose_file_edit(workspace_session: str, file_path: str, proposed_content: str) -> ToolResult:
        """Show an existing file's proposed replacement as a diff; the file stays unchanged until accepted.

When to use: Show an existing file's proposed replacement as a diff; the file stays unchanged until accepted.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- file_path (str; required): Path of the file to edit, relative to the project workspace root.
- proposed_content (str; required): Complete proposed replacement content for the target file. The existing file remains unchanged until the proposal is accepted.

Returns: ToolResult. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Review pattern: proposing changes does not modify the files. Inspect the returned diff, then call the corresponding accept tool only when the change is approved."""
        s = await runtime.get(workspace_session)
        view = await edits.propose_one(workspace_session, SandboxWorkspace(s.sandbox, s.path), file_path, proposed_content)
        return ToolResult(content=f"Pending edit for {view['path']}. Review the diff and accept or reject it.",
                          structured_content={**view, "workspace_session": workspace_session},
                          meta={"ui": {"resourceUri": _FILE_DIFF_URI}, "ui/resourceUri": _FILE_DIFF_URI})

    @mcp.tool(app=_FILE_APP)
    async def propose_file_changes(workspace_session: str, changes: list[dict[str, Any]]) -> ToolResult:
        """Prepare create, modify, or delete changes for up to 100 files without applying them.

When to use: Prepare create, modify, or delete changes for up to 100 files without applying them.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- changes (list[dict[str, Any]]; required): List of per-file change objects. Follow the exact object schema in the tool's input schema; include only intended paths and operations.

Returns: ToolResult. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Review pattern: proposing changes does not modify the files. Inspect the returned diff, then call the corresponding accept tool only when the change is approved."""
        s = await runtime.get(workspace_session)
        view = await edits.propose_many(workspace_session, SandboxWorkspace(s.sandbox, s.path), changes)
        return ToolResult(content=f"Pending change set with {len(view['files'])} files. Review each diff before accepting.",
                          structured_content={**view, "workspace_session": workspace_session},
                          meta={"ui": {"resourceUri": _FILE_DIFF_URI}, "ui/resourceUri": _FILE_DIFF_URI})

    @mcp.tool(app=_FILE_APP)
    async def apply_file_changes(workspace_session: str, changes: list[dict[str, Any]]) -> ToolResult:
        """Apply a multi-file change set immediately and open the diff panel with safe revert controls.

When to use: Apply a multi-file change set immediately and open the diff panel with safe revert controls.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- changes (list[dict[str, Any]]; required): List of per-file change objects. Follow the exact object schema in the tool's input schema; include only intended paths and operations.

Returns: ToolResult. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Side effects: this operation changes or controls remote workspace/GitHub state. Verify the target and scope before calling; do not broaden the requested operation.
- Review pattern: this applies changes. Prefer the propose/review/accept workflow when user review is expected; use immediate apply only when authorized."""
        s = await runtime.get(workspace_session)
        workspace = SandboxWorkspace(s.sandbox, s.path)
        view = await edits.propose_many(workspace_session, workspace, changes)
        change_set_id = view["change_set_id"]
        applied = await edits.resolve_all(workspace_session, workspace, change_set_id, accept=True)
        applied["mode"] = "undo"
        return ToolResult(content=f"Applied {applied['summary']['accepted']} file changes. Review the diff or revert them.",
                          structured_content={**applied, "workspace_session": workspace_session},
                          meta={"ui": {"resourceUri": _FILE_DIFF_URI}, "ui/resourceUri": _FILE_DIFF_URI})

    @mcp.tool(app=_FILE_APP)
    async def get_file_change_set(workspace_session: str, change_set_id: str) -> ToolResult:
        """Retrieve all proposed file changes and their current resolution states.

When to use: Retrieve all proposed file changes and their current resolution states.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- change_set_id (str; required): Identifier returned by propose_file_changes/apply_file_changes. Use it to inspect, accept, reject, or revert that exact batch.

Returns: ToolResult. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        await runtime.get(workspace_session)
        view = edits.get_set(workspace_session, change_set_id)
        return ToolResult(content="Retrieved change set.", structured_content={**view, "workspace_session": workspace_session},
                          meta={"ui": {"resourceUri": _FILE_DIFF_URI}, "ui/resourceUri": _FILE_DIFF_URI})

    @mcp.tool(app=AppConfig(visibility=["app"]))
    async def accept_file_edit(workspace_session: str, change_id: str) -> dict[str, Any]:
        """Apply one pending file edit after verifying the source file has not changed.

When to use: Apply one pending file edit after verifying the source file has not changed.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- change_id (str; required): Identifier returned by propose_file_edit or a change-set operation. It identifies one specific file change.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Review pattern: this applies changes. Prefer the propose/review/accept workflow when user review is expected; use immediate apply only when authorized."""
        s = await runtime.get(workspace_session)
        return await edits.accept(workspace_session, SandboxWorkspace(s.sandbox, s.path), change_id)

    @mcp.tool(app=AppConfig(visibility=["app"]))
    async def reject_file_edit(workspace_session: str, change_id: str) -> dict[str, Any]:
        """Reject one pending file edit without changing the project file.

When to use: Reject one pending file edit without changing the project file.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- change_id (str; required): Identifier returned by propose_file_edit or a change-set operation. It identifies one specific file change.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Side effects: this operation changes or controls remote workspace/GitHub state. Verify the target and scope before calling; do not broaden the requested operation."""
        await runtime.get(workspace_session)
        return edits.reject(workspace_session, change_id)

    @mcp.tool(app=AppConfig(visibility=["app"]))
    async def revert_file_edit(workspace_session: str, change_id: str) -> dict[str, Any]:
        """Safely undo one accepted file edit if its applied content is still present.

When to use: Safely undo one accepted file edit if its applied content is still present.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- change_id (str; required): Identifier returned by propose_file_edit or a change-set operation. It identifies one specific file change.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Side effects: this operation changes or controls remote workspace/GitHub state. Verify the target and scope before calling; do not broaden the requested operation."""
        s = await runtime.get(workspace_session)
        return await edits.revert(workspace_session, SandboxWorkspace(s.sandbox, s.path), change_id)

    @mcp.tool(app=AppConfig(visibility=["app"]))
    async def accept_all_file_changes(workspace_session: str, change_set_id: str) -> dict[str, Any]:
        """Accept each pending change in a multi-file change set.

When to use: Accept each pending change in a multi-file change set.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- change_set_id (str; required): Identifier returned by propose_file_changes/apply_file_changes. Use it to inspect, accept, reject, or revert that exact batch.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Review pattern: this applies changes. Prefer the propose/review/accept workflow when user review is expected; use immediate apply only when authorized."""
        s = await runtime.get(workspace_session)
        return await edits.resolve_all(workspace_session, SandboxWorkspace(s.sandbox, s.path), change_set_id, True)

    @mcp.tool(app=AppConfig(visibility=["app"]))
    async def reject_all_file_changes(workspace_session: str, change_set_id: str) -> dict[str, Any]:
        """Reject each pending change in a multi-file change set.

When to use: Reject each pending change in a multi-file change set.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- change_set_id (str; required): Identifier returned by propose_file_changes/apply_file_changes. Use it to inspect, accept, reject, or revert that exact batch.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Side effects: this operation changes or controls remote workspace/GitHub state. Verify the target and scope before calling; do not broaden the requested operation."""
        s = await runtime.get(workspace_session)
        return await edits.resolve_all(workspace_session, SandboxWorkspace(s.sandbox, s.path), change_set_id, False)

    @mcp.tool(app=AppConfig(visibility=["app"]))
    async def revert_all_file_changes(workspace_session: str, change_set_id: str) -> dict[str, Any]:
        """Safely undo accepted changes in a multi-file change set.

When to use: Safely undo accepted changes in a multi-file change set.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- change_set_id (str; required): Identifier returned by propose_file_changes/apply_file_changes. Use it to inspect, accept, reject, or revert that exact batch.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Side effects: this operation changes or controls remote workspace/GitHub state. Verify the target and scope before calling; do not broaden the requested operation."""
        s = await runtime.get(workspace_session)
        return await edits.revert_all(workspace_session, SandboxWorkspace(s.sandbox, s.path), change_set_id)

    @mcp.tool(app=_FILE_APP)
    async def get_file_diff(workspace_session: str, change_id: str) -> ToolResult:
        """Retrieve one proposed file change and render its diff review panel.

When to use: Retrieve one proposed file change and render its diff review panel.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- change_id (str; required): Identifier returned by propose_file_edit or a change-set operation. It identifies one specific file change.

Returns: ToolResult. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        await runtime.get(workspace_session)
        view = edits.get(workspace_session, change_id)
        return ToolResult(content=f"Retrieved diff for {view['path']}.",
                          structured_content={**view, "workspace_session": workspace_session},
                          meta={"ui": {"resourceUri": _FILE_DIFF_URI}, "ui/resourceUri": _FILE_DIFF_URI})

    @mcp.prompt
    def daytona_workspace_workflow() -> str:
        """Guide agents to review code changes and show Daytona command output."""
        return ("Use the Daytona workspace session returned by open_project. For code changes, "
                "prefer propose_file_edit or propose_file_changes so the user can review a diff before applying. "
                "Use apply_file_changes only when the user requested immediate application; the diff panel can revert it. "
                "Run tests and scripts with execute_command. It starts asynchronously and opens the Daytona terminal panel; "
                "use get_process_status and get_process_output to collect final evidence. All commands run inside Daytona.")

    def repository_for(s: OpenWorkspace) -> str:
        project = store.get_project(s.project_id)
        if not project or not project.get("repo_url"):
            raise ValueError("This project has no GitHub repository. Register it with create_project(repo_url=...).")
        repository = parse_github_repository(project["repo_url"])
        github.authorize_repository(repository)
        return repository

    async def verify_origin(s: OpenWorkspace, repository: str) -> None:
        origin = await s.sandbox.git.remote_get(s.path, "origin")
        if not origin:
            raise ValueError("The sandbox checkout has no origin remote.")
        actual_repository = parse_github_repository(origin)
        if actual_repository != repository:
            raise ValueError("The checkout origin does not match the registered project repository; refusing to send a GitHub token.")

    @mcp.tool
    async def create_git_branch(workspace_session: str, branch: str) -> dict[str, str]:
        """Create and check out a new branch in the project's GitHub checkout.

When to use: Create and check out a new branch in the project's GitHub checkout.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- branch (str; required): Git branch name. Must be a valid branch; omit only when the tool documents that it uses the current branch.

Returns: dict[str, str]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        validate_git_branch(branch)
        s = await runtime.get(workspace_session)
        repository_for(s)
        await s.sandbox.git.create_branch(s.path, branch)
        return {"repository": repository_for(s), "branch": branch}

    @mcp.tool
    async def commit_and_push(workspace_session: str, files: list[str], message: str) -> dict[str, str]:
        """Commit selected changed paths and push the current branch to the scoped GitHub repository.

When to use: Commit selected changed paths and push the current branch to the scoped GitHub repository.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- files (list[str]; required): Explicit list of file paths to include. Prefer exact paths; destructive or Git operations must never be broadened to unrelated files.
- message (str; required): Human-readable message or content. For commits, use a concise imperative summary; for chat/task tools, provide the actual message to deliver.
- Git identity: author name and email are read from the MCP deployment environment variables GIT_USERNAME and GIT_EMAIL; never pass or invent author details in tool arguments.

Returns: dict[str, str]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Side effects: this operation changes or controls remote workspace/GitHub state. Verify the target and scope before calling; do not broaden the requested operation.
- GitHub pattern: the repository is taken from the project registration and origin is verified before credentials are used. Commits use GIT_USERNAME and GIT_EMAIL; pushes use GH_TOKEN so the personal account is the pusher. commit_and_push stages only explicitly selected files; push_branch pushes existing commits."""
        if not message.strip():
            raise ValueError("files and commit message are required")
        author_name, author_email = configured_git_identity()
        s = await runtime.get(workspace_session)
        repo = repository_for(s)
        await verify_origin(s, repo)
        workspace = SandboxWorkspace(s.sandbox, s.path)
        files = validate_commit_paths(files, workspace)
        for path in files:
            info = await workspace.get_file_info(path)
            if info.get("is_dir"):
                raise ValueError(f"Commit path must name a file, not a directory: {path}")
        initial_status = await s.sandbox.git.status(s.path)
        pre_staged = [entry.name for entry in initial_status.file_status
                      if getattr(entry.staging, "value", str(entry.staging)) != "Unmodified"]
        if pre_staged:
            raise ValueError("Refusing to commit because the repository already has staged changes; inspect or unstage them first.")
        token = github.require_user_token(repo)
        identity_command = git_identity_config_command((author_name, author_email))
        identity_result = await s.sandbox.process.exec(identity_command, cwd=s.path, timeout=20)
        if getattr(identity_result, "exit_code", None) != 0:
            raise RuntimeError("Could not configure the Git author and committer identity in the Daytona sandbox.")
        await s.sandbox.git.add(s.path, files)
        staged_status = await s.sandbox.git.status(s.path)
        selected = {path.casefold() for path in files}
        staged = [entry.name for entry in staged_status.file_status
                  if getattr(entry.staging, "value", str(entry.staging)) != "Unmodified"]
        unexpected = [path for path in staged if path.replace("\\", "/").casefold() not in selected]
        if unexpected:
            raise RuntimeError("Refusing to commit: Daytona reports staged paths outside the requested file list.")
        commit = await s.sandbox.git.commit(s.path, message, author_name, author_email)
        status = await s.sandbox.git.status(s.path)
        branch = getattr(status, "current_branch", None)
        try:
            await s.sandbox.git.push(s.path, username="x-access-token", password=token,
                                     branch=branch, set_upstream=True)
        except Exception as exc:  # noqa: BLE001 - normalize SDK failures and suppress credential details
            raise RuntimeError(f"GitHub push failed in Daytona ({type(exc).__name__}); credential details were suppressed.") from None
        return {"repository": repo, "branch": branch or "", "commit_sha": getattr(commit, "sha", "")}

    @mcp.tool
    async def push_branch(workspace_session: str, branch: str | None = None) -> dict[str, str]:
        """Push already committed changes using the user's GitHub personal token.

When to use: Push already committed changes using the user's GitHub personal token.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- branch (str | None; optional; default=None): Git branch name. Must be a valid branch; omit only when the tool documents that it uses the current branch.

Returns: dict[str, str]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Side effects: this operation changes or controls remote workspace/GitHub state. Verify the target and scope before calling; do not broaden the requested operation.
- GitHub pattern: the repository is taken from the project registration and origin is verified before credentials are used. commit_and_push stages only the explicitly selected files; push_branch pushes commits already present on the selected/current branch."""
        configured_git_identity()
        s = await runtime.get(workspace_session)
        repo = repository_for(s)
        await verify_origin(s, repo)
        status = await s.sandbox.git.status(s.path)
        current_branch = getattr(status, "current_branch", None)
        target_branch = branch or current_branch
        if not target_branch:
            raise ValueError("Could not determine the current branch; provide branch explicitly.")
        validate_git_branch(target_branch)
        token = github.require_user_token(repo)
        try:
            await s.sandbox.git.push(s.path, username="x-access-token", password=token,
                                     branch=target_branch, set_upstream=True)
        except Exception as exc:  # noqa: BLE001 - normalize SDK failures and suppress credential details
            raise RuntimeError(f"GitHub push failed in Daytona ({type(exc).__name__}); credential details were suppressed.") from None
        return {"repository": repo, "branch": target_branch, "status": "pushed"}

    @mcp.tool
    async def create_pull_request(workspace_session: str, head: str, base: str, title: str,
                                  body: str = "", draft: bool = False) -> dict[str, Any]:
        """Open a GitHub pull request from a pushed branch. This does not merge it.

When to use: Open a GitHub pull request from a pushed branch. This does not merge it.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- head (str; required): Source branch for a pull request.
- base (str; required): Target/base branch for a pull request.
- title (str; required): Short descriptive title for the task, ticket, pull request, or resource.
- body (str; optional; default=''): Input value for body. Follow the declared type and constraints in the input schema.
- draft (bool; optional; default=False): When true, create a draft pull request rather than marking it ready for review.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Identity: commits use GIT_USERNAME and GIT_EMAIL. Pull requests and merges use GH_TOKEN, so GitHub attributes those actions to the personal account that owns the token, not the GitHub App bot. The GitHub App remains available for app-scoped operations."""
        configured_git_identity()
        validate_git_branch(head)
        validate_git_branch(base)
        if head == base or not title.strip():
            raise ValueError("Provide distinct head/base branches and a non-empty title")
        s = await runtime.get(workspace_session)
        repo = repository_for(s)
        token = github.require_user_token(repo)
        owner, name = repo.split("/", 1)
        data = await github.api_request(
            "POST", f"https://api.github.com/repos/{quote(owner)}/{quote(name)}/pulls", token,
            {"head": head, "base": base, "title": title, "body": body, "draft": draft},
        )
        return {"repository": repo, "number": data.get("number"), "url": data.get("html_url"),
                "state": data.get("state"), "draft": data.get("draft", draft)}

    @mcp.tool
    async def merge_pull_request(workspace_session: str, pull_number: int,
                                 merge_method: str = "squash", expected_head_sha: str | None = None) -> dict[str, Any]:
        """Merge a GitHub pull request when explicitly requested; branch rules still apply.

When to use: Merge a GitHub pull request when explicitly requested; branch rules still apply.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- pull_number (int; required): GitHub pull-request number in the registered repository.
- merge_method (str; optional; default='squash'): GitHub merge strategy. Supported values are merge, squash, and rebase when documented by the tool.
- expected_head_sha (str | None; optional; default=None): Optional expected source-branch commit SHA; use it to prevent merging if the PR head changed since review.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Side effects: this operation changes or controls remote workspace/GitHub state. Verify the target and scope before calling; do not broaden the requested operation."""
        configured_git_identity()
        if pull_number < 1 or merge_method not in {"merge", "squash", "rebase"}:
            raise ValueError("pull_number must be positive and merge_method must be merge, squash, or rebase")
        s = await runtime.get(workspace_session)
        repo = repository_for(s)
        token = github.require_user_token(repo)
        owner, name = repo.split("/", 1)
        body: dict[str, Any] = {"merge_method": merge_method}
        if expected_head_sha:
            body["sha"] = expected_head_sha
        result = await github.api_request(
            "PUT", f"https://api.github.com/repos/{quote(owner)}/{quote(name)}/pulls/{pull_number}/merge",
            token, body,
        )
        return {"repository": repo, "pull_number": pull_number, "merged": result.get("merged", False),
                "message": result.get("message"), "sha": result.get("sha")}

    register_nexus_tools(mcp, runtime, nexus)
    advanced_cleanup, advanced_has_active_ptys = register_advanced_tools(
        mcp, daytona, runtime, terminal
    )
    return mcp, store, runtime
