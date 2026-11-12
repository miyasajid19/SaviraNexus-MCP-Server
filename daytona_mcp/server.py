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
from .daytona import DaytonaManager
from .edits import FileEditStore
from .github_app import (
    GitHubApp,
    parse_github_repository,
    validate_commit_paths,
    validate_git_branch,
)
from .nexus import SaviraNexusAPI, register_nexus_tools
from .store import ProjectStore
from .terminal import DaytonaTerminal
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
        token = secrets.token_urlsafe(24)
        session = OpenWorkspace(project_id, sandbox, path)
        self.sessions[token] = session
        return token, session

    def get(self, token: str) -> OpenWorkspace:
        try:
            return self.sessions[token]
        except KeyError as exc:
            raise ValueError("Invalid workspace_session. Call open_project to open a project.") from exc


def create_server(
    database_path: str = "./data/daytona-mcp.sqlite3",
    manager: DaytonaManager | None = None,
    github_app: GitHubApp | None = None,
    nexus_api: SaviraNexusAPI | None = None,
) -> tuple[FastMCP, ProjectStore, WorkspaceRuntime]:
    store = manager.store if manager else ProjectStore(database_path)
    daytona = manager or DaytonaManager(store)
    runtime = WorkspaceRuntime(daytona)
    nexus = nexus_api or SaviraNexusAPI()
    project_open_locks: dict[str, asyncio.Lock] = {}
    github = github_app or GitHubApp()
    edits = FileEditStore()
    terminal = DaytonaTerminal()
    advanced_cleanup = None

    @fastmcp_lifespan
    async def lifespan(_server):
        try:
            yield {}
        finally:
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
        """List configured projects and their persistent Daytona sandbox IDs."""
        return store.list_projects()

    @mcp.tool
    def create_project(project_id: str, name: str, repo_url: str | None = None,
                       default_branch: str = "main") -> dict[str, Any]:
        """Register a project. Its Daytona sandbox is created only by open_project."""
        if (not project_id or len(project_id) > 80
                or not project_id[0].isalnum()
                or any(not (char.isalnum() or char in "._-") for char in project_id)):
            raise ValueError("project_id must start with a letter or number and contain only letters, numbers, dot, underscore, or dash (max 80)")
        if not name.strip() or len(name) > 200:
            raise ValueError("name must contain 1 to 200 characters")
        validate_git_branch(default_branch)
        if repo_url:
            parse_github_repository(repo_url)
        return store.create_project(project_id, name, repo_url, default_branch)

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
                    details += " Configure all four GITHUB_* variables in the environment of this MCP deployment for private repositories."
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
        store.mark_repository_initialized(session.project_id)
        return {
            "url": f"https://github.com/{repo}.git",
            "branch": getattr(status, "current_branch", project["default_branch"]),
            "verified": True,
            "cloned_now": cloned_now,
            "workspace_path": clone_path,
        }

    @mcp.tool
    async def open_project(project_id: str) -> dict[str, Any]:
        """Open/create the project's persistent Daytona sandbox; returns session token."""
        lock = project_open_locks.setdefault(project_id, asyncio.Lock())
        async with lock:
            token, session = await runtime.open(project_id)
            try:
                project = store.get_project(project_id)
                repository = await ensure_repository_checkout(session, project) if project and project.get("repo_url") else None
                return {"project_id": project_id, "workspace_session": token,
                        "sandbox_id": session.sandbox.id,
                        "sandbox_state": str(getattr(session.sandbox, "state", "started")),
                        "workspace_path": session.path,
                        "repository": repository}
            except Exception:
                runtime.sessions.pop(token, None)
                raise

    @mcp.tool
    async def clone_repository(workspace_session: str) -> dict[str, Any]:
        """Clone or verify the repository registered to this project, without overwriting workspace files."""
        session = runtime.get(workspace_session)
        project = store.get_project(session.project_id)
        result = await ensure_repository_checkout(session, project)
        return {"project_id": session.project_id, "workspace_path": session.path, "repository": result}

    @mcp.tool
    async def check_github_repository_access(workspace_session: str) -> dict[str, Any]:
        """Check whether this running MCP can authenticate to the project's registered GitHub repository."""
        session = runtime.get(workspace_session)
        project = store.get_project(session.project_id)
        if not project or not project.get("repo_url"):
            raise ValueError("This project has no registered GitHub repository.")
        repo = parse_github_repository(project["repo_url"])
        config_fields = {
            "GITHUB_APP_ID": bool(github.app_id),
            "GITHUB_INSTALLATION_ID": bool(github.installation_id),
            "GITHUB_APP_PRIVATE_KEY": bool(github.private_key),
            "GITHUB_ALLOWED_REPOSITORIES": bool(github.allowed_repositories),
        }
        missing = [key for key, present in config_fields.items() if not present]
        if missing:
            return {"repository": repo, "authenticated": False, "missing_variables": missing,
                    "message": "These variables are missing from the running MCP process."}
        try:
            token = await github.repo_token(repo)
            owner, name = repo.split("/", 1)
            data = await github.api_request("GET", f"https://api.github.com/repos/{quote(owner)}/{quote(name)}", token)
            return {"repository": data.get("full_name", repo), "authenticated": True,
                    "private": data.get("private"), "default_branch": data.get("default_branch"),
                    "message": "GitHub App installation token successfully read this repository."}
        except Exception as exc:  # noqa: BLE001 - safe diagnostics only; tokens are never returned
            return {"repository": repo, "authenticated": False,
                    "error": str(exc)[:500], "message": "Token issuance or repository access failed."}

    @mcp.tool
    async def fork_github_repository(workspace_session: str, organization: str | None = None,
                                     name: str | None = None,
                                     default_branch_only: bool = False) -> dict[str, Any]:
        """Fork the registered GitHub repository using the configured GitHub App installation."""
        if organization is not None and not re.fullmatch(r"[A-Za-z0-9_.-]{1,39}", organization):
            raise ValueError("organization must be a valid GitHub account or organization name")
        if name is not None and not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", name):
            raise ValueError("name must be a valid GitHub repository name")
        session = runtime.get(workspace_session)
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
        """Start or create the Daytona sandbox associated with a project."""
        return await daytona.start_project(project_id)

    @mcp.tool
    async def stop_project_sandbox(project_id: str) -> dict[str, Any]:
        """Stop the project's Daytona sandbox. Daytona retains its filesystem."""
        return await daytona.stop_project(project_id)

    @mcp.tool
    async def restart_project_sandbox(project_id: str) -> dict[str, Any]:
        """Restart the project's Daytona sandbox."""
        return await daytona.restart_project(project_id)

    @mcp.tool
    async def list_directory(workspace_session: str, path: str = ".") -> list[dict[str, Any]]:
        """List entries in a project directory inside Daytona."""
        s = runtime.get(workspace_session)
        return await SandboxWorkspace(s.sandbox, s.path).list_directory(path)

    @mcp.tool
    async def get_file_info(workspace_session: str, path: str) -> dict[str, Any]:
        """Get metadata for a file or directory in Daytona."""
        s = runtime.get(workspace_session)
        return await SandboxWorkspace(s.sandbox, s.path).get_file_info(path)

    @mcp.tool
    async def delete_file(workspace_session: str, path: str, recursive: bool = False) -> dict[str, Any]:
        """Delete an item inside the Daytona project workspace, optionally recursively."""
        s = runtime.get(workspace_session)
        return await SandboxWorkspace(s.sandbox, s.path).delete_file(path, recursive)

    @mcp.tool
    async def read_file(workspace_session: str, path: str, start_line: int | None = None,
                        end_line: int | None = None, max_bytes: int = 2_000_000) -> dict[str, Any]:
        """Read UTF-8 text or selected 1-based lines from a Daytona project file."""
        s = runtime.get(workspace_session)
        return await SandboxWorkspace(s.sandbox, s.path).read_file(path, start_line, end_line, max_bytes)

    @mcp.tool
    async def write_file(workspace_session: str, path: str, content: str,
                         mode: str = "overwrite") -> dict[str, Any]:
        """Write or append UTF-8 text inside the Daytona project."""
        s = runtime.get(workspace_session)
        return await SandboxWorkspace(s.sandbox, s.path).write_file(path, content, mode)

    @mcp.tool
    async def create_directory(workspace_session: str, path: str) -> dict[str, Any]:
        """Create a directory under the Daytona project workspace."""
        s = runtime.get(workspace_session)
        return await SandboxWorkspace(s.sandbox, s.path).create_directory(path)

    @mcp.tool
    async def replace_text(workspace_session: str, path: str, old_text: str, new_text: str,
                           replace_all: bool = False) -> dict[str, Any]:
        """Replace an exact text block in a file without rewriting it manually."""
        s = runtime.get(workspace_session)
        return await SandboxWorkspace(s.sandbox, s.path).replace_text(path, old_text, new_text, replace_all)

    @mcp.tool
    async def edit_file_lines(workspace_session: str, path: str, start_line: int, end_line: int,
                              replacement: str) -> dict[str, Any]:
        """Replace an inclusive 1-based line range with new text."""
        s = runtime.get(workspace_session)
        return await SandboxWorkspace(s.sandbox, s.path).edit_file_lines(path, start_line, end_line, replacement)

    @mcp.tool
    async def search_files(workspace_session: str, pattern: str = "*",
                           content_pattern: str | None = None, max_results: int = 100) -> list[dict[str, Any]]:
        """Search project filenames and optionally regex-match UTF-8 file contents."""
        s = runtime.get(workspace_session)
        return await SandboxWorkspace(s.sandbox, s.path).search_files(pattern, content_pattern, max_results)

    @mcp.tool(app=_TERMINAL_APP)
    async def open_terminal_session(workspace_session: str) -> ToolResult:
        """Open the live terminal panel for commands running in this Daytona project."""
        s = runtime.get(workspace_session)
        await terminal.ensure_session(workspace_session, s.sandbox)
        payload = {"workspace_session": workspace_session, "project_id": s.project_id,
                   "sandbox_id": s.sandbox.id}
        return ToolResult(content="Daytona terminal is ready. Commands started for this workspace will appear here.",
                          structured_content=payload,
                          meta={"ui": {"resourceUri": _TERMINAL_URI}, "ui/resourceUri": _TERMINAL_URI})

    @mcp.tool(app=_TERMINAL_APP)
    async def execute_command(ctx: Context, workspace_session: str, command: str,
                              cwd: str = ".", label: str | None = None) -> ToolResult:
        """Start a shell command asynchronously in Daytona. Its live output appears in the terminal panel."""
        s = runtime.get(workspace_session)
        if not command.strip():
            raise ValueError("command must not be empty")
        selected = SandboxWorkspace(s.sandbox, s.path)
        full_cwd = selected.validate_path(cwd)
        await ctx.report_progress(progress=0, total=1, message="Starting command in Daytona")
        result = await terminal.start(workspace_session, s.sandbox, full_cwd, command, label)
        result.update({"workspace_session": workspace_session, "project_id": s.project_id,
                       "sandbox_id": s.sandbox.id})
        await ctx.report_progress(progress=1, total=1, message="Command started; live output is in the Daytona terminal panel")
        return ToolResult(content=f"Started command in Daytona: {result['label']} ({result['status']}).",
                          structured_content=result,
                          meta={"ui": {"resourceUri": _TERMINAL_URI}, "ui/resourceUri": _TERMINAL_URI})

    @mcp.tool(app=AppConfig(visibility=["app"]))
    async def list_terminal_sessions(workspace_session: str) -> dict[str, Any]:
        """List commands owned by this open Daytona workspace for the terminal app."""
        if workspace_session not in runtime.sessions:
            return {
                "processes": [],
                "status": "stale_session",
                "message": "This terminal panel belongs to an earlier server session. Open the project again.",
            }
        return terminal.list_commands(workspace_session)

    @mcp.tool(app=AppConfig(visibility=["app"]))
    async def terminal_ui_read_output(workspace_session: str, process_id: str,
                                      stdout_offset: int = 0, stderr_offset: int = 0,
                                      max_bytes: int = 65536) -> dict[str, Any]:
        """Read new command output bytes for the live Daytona terminal panel."""
        runtime.get(workspace_session)
        return terminal.read_output(workspace_session, process_id, stdout_offset, stderr_offset, max_bytes)

    @mcp.tool(app=AppConfig(visibility=["app"]))
    async def terminal_ui_stop_process(workspace_session: str, process_id: str) -> dict[str, Any]:
        """Send Ctrl+C to one running Daytona command from the terminal panel."""
        s = runtime.get(workspace_session)
        return await terminal.stop(workspace_session, process_id, s.sandbox)

    @mcp.tool
    async def get_process_status(workspace_session: str, process_id: str) -> dict[str, Any]:
        """Get the status, exact command, working directory, and exit code for a Daytona command."""
        runtime.get(workspace_session)
        return terminal.status(workspace_session, process_id)

    @mcp.tool
    async def get_process_output(workspace_session: str, process_id: str,
                                 stdout_offset: int = 0, stderr_offset: int = 0,
                                 max_bytes: int = 65536) -> dict[str, Any]:
        """Fetch incremental stdout and stderr output for a Daytona command."""
        runtime.get(workspace_session)
        return terminal.read_output(workspace_session, process_id, stdout_offset, stderr_offset, max_bytes)

    @mcp.tool
    async def terminate_process(workspace_session: str, process_id: str) -> dict[str, Any]:
        """Interrupt one running command in the current Daytona workspace."""
        s = runtime.get(workspace_session)
        return await terminal.stop(workspace_session, process_id, s.sandbox)

    @mcp.tool
    async def get_process_result(workspace_session: str, process_id: str,
                                 tail_chars: int = 65536) -> dict[str, Any]:
        """Get final status and bounded output tails for a Daytona command."""
        runtime.get(workspace_session)
        return terminal.result(workspace_session, process_id, tail_chars)

    @mcp.tool(app=_FILE_APP)
    async def propose_file_edit(workspace_session: str, file_path: str, proposed_content: str) -> ToolResult:
        """Show an existing file's proposed replacement as a diff; the file stays unchanged until accepted."""
        s = runtime.get(workspace_session)
        view = await edits.propose_one(workspace_session, SandboxWorkspace(s.sandbox, s.path), file_path, proposed_content)
        return ToolResult(content=f"Pending edit for {view['path']}. Review the diff and accept or reject it.",
                          structured_content={**view, "workspace_session": workspace_session},
                          meta={"ui": {"resourceUri": _FILE_DIFF_URI}, "ui/resourceUri": _FILE_DIFF_URI})

    @mcp.tool(app=_FILE_APP)
    async def propose_file_changes(workspace_session: str, changes: list[dict[str, Any]]) -> ToolResult:
        """Prepare create, modify, or delete changes for up to 100 files without applying them."""
        s = runtime.get(workspace_session)
        view = await edits.propose_many(workspace_session, SandboxWorkspace(s.sandbox, s.path), changes)
        return ToolResult(content=f"Pending change set with {len(view['files'])} files. Review each diff before accepting.",
                          structured_content={**view, "workspace_session": workspace_session},
                          meta={"ui": {"resourceUri": _FILE_DIFF_URI}, "ui/resourceUri": _FILE_DIFF_URI})

    @mcp.tool(app=_FILE_APP)
    async def apply_file_changes(workspace_session: str, changes: list[dict[str, Any]]) -> ToolResult:
        """Apply a multi-file change set immediately and open the diff panel with safe revert controls."""
        s = runtime.get(workspace_session)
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
        """Retrieve all proposed file changes and their current resolution states."""
        runtime.get(workspace_session)
        view = edits.get_set(workspace_session, change_set_id)
        return ToolResult(content="Retrieved change set.", structured_content={**view, "workspace_session": workspace_session},
                          meta={"ui": {"resourceUri": _FILE_DIFF_URI}, "ui/resourceUri": _FILE_DIFF_URI})

    @mcp.tool(app=AppConfig(visibility=["app"]))
    async def accept_file_edit(workspace_session: str, change_id: str) -> dict[str, Any]:
        """Apply one pending file edit after verifying the source file has not changed."""
        s = runtime.get(workspace_session)
        return await edits.accept(workspace_session, SandboxWorkspace(s.sandbox, s.path), change_id)

    @mcp.tool(app=AppConfig(visibility=["app"]))
    async def reject_file_edit(workspace_session: str, change_id: str) -> dict[str, Any]:
        """Reject one pending file edit without changing the project file."""
        runtime.get(workspace_session)
        return edits.reject(workspace_session, change_id)

    @mcp.tool(app=AppConfig(visibility=["app"]))
    async def revert_file_edit(workspace_session: str, change_id: str) -> dict[str, Any]:
        """Safely undo one accepted file edit if its applied content is still present."""
        s = runtime.get(workspace_session)
        return await edits.revert(workspace_session, SandboxWorkspace(s.sandbox, s.path), change_id)

    @mcp.tool(app=AppConfig(visibility=["app"]))
    async def accept_all_file_changes(workspace_session: str, change_set_id: str) -> dict[str, Any]:
        """Accept each pending change in a multi-file change set."""
        s = runtime.get(workspace_session)
        return await edits.resolve_all(workspace_session, SandboxWorkspace(s.sandbox, s.path), change_set_id, True)

    @mcp.tool(app=AppConfig(visibility=["app"]))
    async def reject_all_file_changes(workspace_session: str, change_set_id: str) -> dict[str, Any]:
        """Reject each pending change in a multi-file change set."""
        s = runtime.get(workspace_session)
        return await edits.resolve_all(workspace_session, SandboxWorkspace(s.sandbox, s.path), change_set_id, False)

    @mcp.tool(app=AppConfig(visibility=["app"]))
    async def revert_all_file_changes(workspace_session: str, change_set_id: str) -> dict[str, Any]:
        """Safely undo accepted changes in a multi-file change set."""
        s = runtime.get(workspace_session)
        return await edits.revert_all(workspace_session, SandboxWorkspace(s.sandbox, s.path), change_set_id)

    @mcp.tool(app=_FILE_APP)
    async def get_file_diff(workspace_session: str, change_id: str) -> ToolResult:
        """Retrieve one proposed file change and render its diff review panel."""
        runtime.get(workspace_session)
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
        """Create and check out a new branch in the project's GitHub checkout."""
        validate_git_branch(branch)
        s = runtime.get(workspace_session)
        repository_for(s)
        await s.sandbox.git.create_branch(s.path, branch)
        return {"repository": repository_for(s), "branch": branch}

    @mcp.tool
    async def commit_and_push(workspace_session: str, files: list[str], message: str,
                              author_name: str, author_email: str) -> dict[str, str]:
        """Commit selected changed paths and push the current branch to the scoped GitHub repository."""
        if not message.strip() or not author_name.strip() or not author_email.strip():
            raise ValueError("files, commit message, author_name, and author_email are required")
        s = runtime.get(workspace_session)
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
        token = await github.repo_token(repo, write_contents=True)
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
        """Push already committed changes using a short-lived GitHub App token."""
        s = runtime.get(workspace_session)
        repo = repository_for(s)
        await verify_origin(s, repo)
        status = await s.sandbox.git.status(s.path)
        current_branch = getattr(status, "current_branch", None)
        target_branch = branch or current_branch
        if not target_branch:
            raise ValueError("Could not determine the current branch; provide branch explicitly.")
        validate_git_branch(target_branch)
        token = await github.repo_token(repo, write_contents=True)
        try:
            await s.sandbox.git.push(s.path, username="x-access-token", password=token,
                                     branch=target_branch, set_upstream=True)
        except Exception as exc:  # noqa: BLE001 - normalize SDK failures and suppress credential details
            raise RuntimeError(f"GitHub push failed in Daytona ({type(exc).__name__}); credential details were suppressed.") from None
        return {"repository": repo, "branch": target_branch, "status": "pushed"}

    @mcp.tool
    async def create_pull_request(workspace_session: str, head: str, base: str, title: str,
                                  body: str = "", draft: bool = False) -> dict[str, Any]:
        """Open a GitHub pull request from a pushed branch. This does not merge it."""
        validate_git_branch(head)
        validate_git_branch(base)
        if head == base or not title.strip():
            raise ValueError("Provide distinct head/base branches and a non-empty title")
        s = runtime.get(workspace_session)
        repo = repository_for(s)
        token = await github.repo_token(repo, write_pull_requests=True)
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
        """Merge a GitHub pull request when explicitly requested; branch rules still apply."""
        if pull_number < 1 or merge_method not in {"merge", "squash", "rebase"}:
            raise ValueError("pull_number must be positive and merge_method must be merge, squash, or rebase")
        s = runtime.get(workspace_session)
        repo = repository_for(s)
        token = await github.repo_token(repo, write_contents=True)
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
    advanced_cleanup = register_advanced_tools(mcp, daytona, runtime, terminal)
    return mcp, store, runtime
