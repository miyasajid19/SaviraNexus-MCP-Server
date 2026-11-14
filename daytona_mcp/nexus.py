from __future__ import annotations

import os
from pathlib import PurePosixPath
from typing import Any, Literal
from urllib.parse import quote, urlsplit
from uuid import uuid4

import httpx
from redis.asyncio import Redis


def _normalize_api_base_url(value: str | None) -> str:
    """Normalize a configured backend URL and reject malformed endpoints early."""
    normalized = (value or "").strip().strip("\\\"'")
    if not normalized:
        return ""
    if "://" not in normalized:
        normalized = f"https://{normalized}"
    parsed = urlsplit(normalized)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(
            "SAVIRA_NEXUS_API_URL must be an absolute HTTP(S) URL, "
            "for example https://saviranexus-api.onrender.com."
        )
    return normalized.rstrip("/")



def _validate_required_config_path(path: str) -> str:
    if not isinstance(path, str) or not path or "\x00" in path or "\\" in path:
        raise ValueError("Configuration paths must be non-empty relative POSIX paths.")
    candidate = PurePosixPath(path)
    if candidate.is_absolute() or any(part in {"", ".", ".."} for part in path.split("/")):
        raise ValueError("Configuration paths must stay inside the project workspace.")
    if any(part.casefold() == ".git" for part in candidate.parts):
        raise ValueError("Git metadata cannot be used as a configuration path.")
    return str(candidate)


async def check_required_config_files(
    sandbox: Any, workspace_path: str, required_paths: list[str]
) -> dict[str, list[str]]:
    """Check config-file presence using metadata only; never read file contents."""
    if not required_paths:
        raise ValueError("Provide at least one required configuration path.")
    normalized = list(dict.fromkeys(_validate_required_config_path(item) for item in required_paths))
    entries = await sandbox.fs.list_files(workspace_path, depth=10)
    root = workspace_path.rstrip("/") + "/"
    found = {
        str(getattr(entry, "path", "")).removeprefix(root).rstrip("/")
        for entry in entries
        if not bool(getattr(entry, "is_dir", False))
    }
    return {
        "present": [path for path in normalized if path in found],
        "missing": [path for path in normalized if path not in found],
    }


class SaviraNexusAPI:
    """Small authenticated HTTP client for the Savira Nexus Backend."""

    def __init__(
        self,
        base_url: str | None = None,
        token: str | None = None,
        http_client: httpx.AsyncClient | None = None,
    ):
        raw_base_url = base_url if base_url is not None else os.getenv("SAVIRA_NEXUS_API_URL", "")
        self.base_url = _normalize_api_base_url(raw_base_url)
        self.token = token if token is not None else os.getenv("SAVIRA_NEXUS_MCP_TOKEN", "")
        self._http = http_client
        self._owns_http = http_client is None
        self.redis_url = (
            os.getenv("SAVIRA_NEXUS_REDIS_URL")
            or os.getenv("SAVIRA_REDIS_URL")
            or os.getenv("REDIS_URL")
            or ""
        )
        self._redis: Redis | None = None
    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.token)

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        if not self.configured:
            raise RuntimeError(
                "Savira Nexus integration is not configured. Set SAVIRA_NEXUS_API_URL in the Daytona MCP/FastMCP gateway deployment "
                "and SAVIRA_NEXUS_MCP_TOKEN in the Daytona MCP/FastMCP gateway deployment environment."
            )
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=httpx.Timeout(20.0))
        response = await self._http.request(
            method,
            f"{self.base_url}{path}",
            params=params,
            json=payload,
            headers={"X-Savira-Nexus-MCP-Token": self.token},
        )
        if response.is_error:
            try:
                detail = response.json().get("detail", response.text)
            except ValueError:
                detail = response.text
            raise RuntimeError(f"Savira Nexus Backend returned HTTP {response.status_code}: {detail}")
        if response.status_code == 204:
            return None
        return response.json()

    async def register_task(
        self,
        *,
        title: str,
        description: str | None,
        agent_id: str | None,
        sandbox_external_id: str,
        sandbox_display_name: str,
        sandbox_workspace_path: str,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/api/v1/agent/tasks",
            payload={
                "title": title,
                "description": description,
                "agent_id": agent_id,
                "sandbox_provider": "daytona",
                "sandbox_external_id": sandbox_external_id,
                "sandbox_display_name": sandbox_display_name,
                "sandbox_workspace_path": sandbox_workspace_path,
            },
        )

    async def create_ticket(
        self,
        *,
        task_id: str,
        sandbox_external_id: str,
        title: str,
        description: str,
        category: str,
        priority: str,
        requested_response_type: str,
        destination_path: str | None,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/api/v1/agent/tickets",
            payload={
                "task_id": task_id,
                "sandbox_external_id": sandbox_external_id,
                "title": title,
                "description": description,
                "category": category,
                "priority": priority,
                "requested_response_type": requested_response_type,
                "destination_path": destination_path,
            },
        )

    async def get_ticket(
        self, *, ticket_id: str, task_id: str, sandbox_external_id: str
    ) -> dict[str, Any]:
        return await self._request(
            "GET",
            f"/api/v1/agent/tickets/{quote(ticket_id, safe='')}",
            params={"task_id": task_id, "sandbox_external_id": sandbox_external_id},
        )

    async def list_tickets(
        self, *, task_id: str, sandbox_external_id: str
    ) -> list[dict[str, Any]]:
        return await self._request(
            "GET",
            f"/api/v1/agent/tasks/{quote(task_id, safe='')}/tickets",
            params={"sandbox_external_id": sandbox_external_id},
        )

    async def report_task_status(
        self, *, task_id: str, sandbox_external_id: str, status: str
    ) -> dict[str, Any]:
        return await self._request(
            "PATCH",
            f"/api/v1/agent/tasks/{quote(task_id, safe='')}/status",
            payload={
                "task_id": task_id,
                "sandbox_external_id": sandbox_external_id,
                "status": status,
            },
        )

    async def get_task_control(
        self, *, task_id: str, sandbox_external_id: str
    ) -> dict[str, Any]:
        return await self._request(
            "GET",
            f"/api/v1/agent/tasks/{quote(task_id, safe='')}/control",
            params={"sandbox_external_id": sandbox_external_id},
        )

    async def request_voice_session(
        self, *, task_id: str, sandbox_external_id: str, reason: str
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/api/v1/agent/calls",
            payload={
                "task_id": task_id,
                "sandbox_external_id": sandbox_external_id,
                "reason": reason,
            },
        )

    async def list_call_messages(
        self,
        *,
        call_id: str,
        task_id: str,
        sandbox_external_id: str,
        after_id: str | None = None,
    ) -> list[dict[str, Any]]:
        params = {"task_id": task_id, "sandbox_external_id": sandbox_external_id}
        if after_id:
            params["after_id"] = after_id
        return await self._request(
            "GET",
            f"/api/v1/agent/calls/{quote(call_id, safe='')}/messages",
            params=params,
        )

    async def send_call_message(
        self, *, call_id: str, task_id: str, sandbox_external_id: str, content: str
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/api/v1/agent/calls/{quote(call_id, safe='')}/messages",
            params={"task_id": task_id, "sandbox_external_id": sandbox_external_id},
            payload={"content": content},
        )

    async def start_agent_session(
        self, *, agent_id: str, agent_session_id: str | None = None
    ) -> dict[str, Any]:
        session_id = agent_session_id or str(uuid4())
        return await self._request(
            "POST",
            "/api/v1/agent/sessions/start",
            payload={"agent_id": agent_id, "agent_session_id": session_id},
        )

    async def switch_agent_task(
        self, *, agent_id: str, agent_session_id: str, task_id: str,
        sandbox_external_id: str, take_over: bool = False,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/api/v1/agent/sessions/switch",
            payload={
                "agent_id": agent_id,
                "agent_session_id": agent_session_id,
                "task_id": task_id,
                "sandbox_external_id": sandbox_external_id,
                "take_over": take_over,
            },
        )

    async def get_sandbox_ownership(self, sandbox_external_id: str) -> dict[str, Any]:
        return await self._request(
            "GET",
            f"/api/v1/agent/sandboxes/{quote(sandbox_external_id, safe='')}/ownership",
        )

    async def release_agent_sandbox(
        self, *, agent_id: str, agent_session_id: str, sandbox_external_id: str
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/api/v1/agent/sessions/release-sandbox",
            payload={
                "agent_id": agent_id,
                "agent_session_id": agent_session_id,
                "sandbox_external_id": sandbox_external_id,
            },
        )

    async def poll_task_inbox(
        self, *, task_id: str, sandbox_external_id: str,
        agent_session_id: str, limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Consume only the active task's inbox; the backend validates session ownership."""
        return await self._request(
            "GET",
            f"/api/v1/agent/tasks/{quote(task_id, safe='')}/inbox",
            params={
                "sandbox_external_id": sandbox_external_id,
                "agent_session_id": agent_session_id,
                "limit": str(max(1, min(limit, 100))),
            },
        )

    async def reply_to_task_message(
        self, *, task_id: str, sandbox_external_id: str,
        agent_session_id: str, content: str,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/api/v1/agent/tasks/{quote(task_id, safe='')}/messages",
            params={
                "sandbox_external_id": sandbox_external_id,
                "agent_session_id": agent_session_id,
            },
            payload={"content": content},
        )

    async def close(self) -> None:
        if self._owns_http and self._http is not None:
            await self._http.aclose()
            self._http = None
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None


def register_nexus_tools(mcp: Any, runtime: Any, api: SaviraNexusAPI) -> None:
    """Register agent-facing Savira Nexus tools on the Daytona-backed MCP server."""

    def project_for_sandbox(sandbox_external_id: str) -> dict[str, Any] | None:
        return next(
            (item for item in runtime.manager.store.list_projects()
             if item.get("sandbox_id") == sandbox_external_id),
            None,
        )

    def revoke_project_workspace_sessions(project_id: str) -> None:
        for token, opened in list(runtime.sessions.items()):
            if opened.project_id == project_id:
                runtime.sessions.pop(token, None)

    @mcp.tool
    async def nexus_start_agent_session(
        agent_id: str, agent_session_id: str | None = None
    ) -> dict[str, Any]:
        """Start a new chat-scoped agent session and show available sandboxes and queued tasks.

When to use: Call automatically at the beginning of every new chat before opening a project or starting work. Show the returned sandboxes and tasks to the user and ask which sandbox/task to use, or whether to create a new task with an isolated sandbox. Do not begin work until the user chooses. If agent_session_id is omitted, the server creates one; reuse the returned ID for all later task operations in this chat.

Arguments:
- agent_id (str; required): Stable identifier/name for this agent.
- agent_session_id (str | None; optional): Existing chat session ID to restore. Omit for a new chat.

Returns: Agent session ID, current task (if restored), available sandboxes, and tasks with ownership information."""
        result = await api.start_agent_session(
            agent_id=agent_id, agent_session_id=agent_session_id
        )
        local_projects = runtime.manager.store.list_projects()
        local_by_sandbox = {
            item.get("sandbox_id"): item for item in local_projects if item.get("sandbox_id")
        }
        result["sandboxes"] = [
            {
                **item,
                "daytona_project_id": (
                    local_by_sandbox.get(item["external_id"], {}).get("project_id")
                    if item["external_id"] in local_by_sandbox else None
                ),
                "available_in_this_mcp": item["external_id"] in local_by_sandbox,
            }
            for item in result.get("sandboxes", [])
        ]
        if result.get("active_task"):
            active = result["active_task"]
            active_sandbox = next(
                (item for item in result["sandboxes"] if item["id"] == active.get("sandbox_id")),
                None,
            )
            if active_sandbox and active_sandbox.get("daytona_project_id"):
                token, opened = await runtime.open(active_sandbox["daytona_project_id"])
                result["workspace"] = {
                    "workspace_session": token,
                    "project_id": opened.project_id,
                    "sandbox_id": opened.sandbox.id,
                    "workspace_path": opened.path,
                }
        return result

    @mcp.tool
    async def nexus_switch_task(
        agent_id: str,
        agent_session_id: str,
        task_id: str,
        sandbox_external_id: str,
        take_over: bool = False,
    ) -> dict[str, Any]:
        """Switch this chat's active task. The previous task is paused and its inbox is no longer polled. Sandbox ownership is retained across task switches; this does not release the previous sandbox.

When to use: After the user chooses a task, or explicitly asks to switch to another task. This is the only supported way to change the active task. Never switch merely because another task appears in the queue. The previous task is paused; from then on consume messages only from the newly selected task. If the sandbox is owned by another agent session, do not use take_over to bypass the lock. Ask the owner to finish/release it, or ask the user to arrange an explicit release first.

Arguments:
- agent_id (str; required): Stable agent identifier used when starting this chat session.
- agent_session_id (str; required): Exact ID returned by nexus_start_agent_session.
- task_id (str; required): Task the user selected.
- sandbox_external_id (str; required): Registered Daytona sandbox external ID assigned to the selected task.
- take_over (bool; optional): Deprecated compatibility field. It never bypasses sandbox ownership; the current owner must release the sandbox first.

Returns: Active task details, previous paused task, and a fresh workspace_session for the selected sandbox."""
        project = project_for_sandbox(sandbox_external_id)
        if project is None:
            raise ValueError(
                "This sandbox is not mapped to a project in this Daytona MCP instance. "
                "Call list_projects and select a sandbox managed by this instance."
            )
        result = await api.switch_agent_task(
            agent_id=agent_id,
            agent_session_id=agent_session_id,
            task_id=task_id,
            sandbox_external_id=sandbox_external_id,
            take_over=take_over,
        )
        token, opened = await runtime.open(project["project_id"])
        result["workspace"] = {
            "workspace_session": token,
            "project_id": opened.project_id,
            "sandbox_id": opened.sandbox.id,
            "workspace_path": opened.path,
        }
        return result

    @mcp.tool
    async def nexus_release_sandbox(
        agent_id: str, agent_session_id: str, sandbox_external_id: str
    ) -> dict[str, Any]:
        """Release a sandbox this agent session owns, making it available for another agent.

When to use: Only when the agent has finished all work in this sandbox, or the user explicitly tells the agent to release it. Pausing or switching tasks alone does not release ownership. An explicit release checkpoints any unfinished active task as paused, clears this session's active-task pointer for the sandbox, and preserves the sandbox filesystem.

Arguments:
- agent_id (str; required): Stable agent identifier.
- agent_session_id (str; required): Exact session ID returned by nexus_start_agent_session.
- sandbox_external_id (str; required): Registered Daytona sandbox ID being released.

Returns: Confirmation that ownership was released while the filesystem was preserved."""
        result = await api.release_agent_sandbox(
            agent_id=agent_id,
            agent_session_id=agent_session_id,
            sandbox_external_id=sandbox_external_id,
        )
        project = project_for_sandbox(sandbox_external_id)
        if project is not None:
            revoke_project_workspace_sessions(project["project_id"])
        return result

    @mcp.tool
    async def nexus_check_config_files(
        workspace_session: str,
        required_paths: list[str],
    ) -> dict[str, list[str]]:
        """Check whether required project config files already exist in this sandbox.

When to use: Check whether required project config files already exist in this sandbox.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- required_paths (list[str]; required): List of required project-relative file paths to check for existence.

Returns: dict[str, list[str]]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an ephemeral MCP-session capability, not a project ID or sandbox ID; if invalid/stale, call open_project again.
- Savira Nexus workflow: use the task_id associated with this workspace. Ticket, inbox, and voice-message tools operate on that task's operator-intervention channel; poll control/message tools when waiting for a human."""
        session = await runtime.get(workspace_session)
        return await check_required_config_files(
            session.sandbox, session.path, required_paths
        )

    @mcp.tool
    async def nexus_register_task(
        workspace_session: str,
        title: str,
        description: str | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        """Register the current agent task in Savira Nexus and bind it to this exact Daytona sandbox.

When to use: Register the current agent task in Savira Nexus and bind it to this exact Daytona sandbox.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- title (str; required): Short descriptive title for the task, ticket, pull request, or resource.
- description (str | None; optional; default=None): Additional human-readable context explaining the requested task/resource.
- agent_id (str | None; optional; default=None): Optional identifier of the agent registering or owning the task.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an ephemeral MCP-session capability, not a project ID or sandbox ID; if invalid/stale, call open_project again.
- Savira Nexus workflow: use the task_id associated with this workspace. Ticket, inbox, and voice-message tools operate on that task's operator-intervention channel; poll control/message tools when waiting for a human."""
        session = await runtime.get(workspace_session, touch_activity=False)
        return await api.register_task(
            title=title,
            description=description,
            agent_id=agent_id,
            sandbox_external_id=session.sandbox.id,
            sandbox_display_name=f"{session.project_id} sandbox",
            sandbox_workspace_path=session.path,
        )

    @mcp.tool
    async def nexus_create_ticket(
        workspace_session: str,
        task_id: str,
        title: str,
        description: str,
        category: Literal[
            "configuration_file", "secret_required", "file_upload", "human_decision",
            "voice_requested", "technical_assistance", "general"
        ] = "general",
        priority: Literal["low", "normal", "high", "urgent"] = "normal",
        requested_response_type: Literal["text", "file", "voice", "approval"] = "text",
        destination_path: str | None = None,
    ) -> dict[str, Any]:
        """Create a human-intervention ticket in Savira Nexus for this task and sandbox.

When to use: Create a human-intervention ticket in Savira Nexus for this task and sandbox.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- task_id (str; required): Savira Nexus task identifier associated with this running agent task.
- title (str; required): Short descriptive title for the task, ticket, pull request, or resource.
- description (str; required): Additional human-readable context explaining the requested task/resource.
- category (Literal['configuration_file', 'secret_required', 'file_upload', 'human_decision', 'voice_requested', 'technical_assistance', 'general']; optional; default='general'): Ticket category describing the kind of human intervention required.
- priority (Literal['low', 'normal', 'high', 'urgent']; optional; default='normal'): Urgency level for the intervention/task. Use the declared enum values.
- requested_response_type (Literal['text', 'file', 'voice', 'approval']; optional; default='text'): Expected operator response format, such as text, file, voice, or approval.
- destination_path (str | None; optional; default=None): Optional destination path where an operator-provided file should be placed.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an ephemeral MCP-session capability, not a project ID or sandbox ID; if invalid/stale, call open_project again.
- Savira Nexus workflow: use the task_id associated with this workspace. Ticket, inbox, and voice-message tools operate on that task's operator-intervention channel; poll control/message tools when waiting for a human."""
        session = await runtime.get(workspace_session, touch_activity=False)
        return await api.create_ticket(
            task_id=task_id,
            sandbox_external_id=session.sandbox.id,
            title=title,
            description=description,
            category=category,
            priority=priority,
            requested_response_type=requested_response_type,
            destination_path=destination_path,
        )

    @mcp.tool
    async def nexus_get_ticket(
        workspace_session: str, task_id: str, ticket_id: str
    ) -> dict[str, Any]:
        """Check a human-intervention ticket and retrieve any text response from the operator.

When to use: Check a human-intervention ticket and retrieve any text response from the operator.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- task_id (str; required): Savira Nexus task identifier associated with this running agent task.
- ticket_id (str; required): Input value for ticket id. Follow the declared type and constraints in the input schema.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an ephemeral MCP-session capability, not a project ID or sandbox ID; if invalid/stale, call open_project again.
- Savira Nexus workflow: use the task_id associated with this workspace. Ticket, inbox, and voice-message tools operate on that task's operator-intervention channel; poll control/message tools when waiting for a human."""
        session = await runtime.get(workspace_session, touch_activity=False)
        return await api.get_ticket(
            ticket_id=ticket_id,
            task_id=task_id,
            sandbox_external_id=session.sandbox.id,
        )

    @mcp.tool
    async def nexus_list_task_tickets(
        workspace_session: str, task_id: str
    ) -> list[dict[str, Any]]:
        """List intervention tickets belonging to this task and current Daytona sandbox.

When to use: List intervention tickets belonging to this task and current Daytona sandbox.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- task_id (str; required): Savira Nexus task identifier associated with this running agent task.

Returns: list[dict[str, Any]]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an ephemeral MCP-session capability, not a project ID or sandbox ID; if invalid/stale, call open_project again.
- Savira Nexus workflow: use the task_id associated with this workspace. Ticket, inbox, and voice-message tools operate on that task's operator-intervention channel; poll control/message tools when waiting for a human."""
        session = await runtime.get(workspace_session, touch_activity=False)
        return await api.list_tickets(
            task_id=task_id,
            sandbox_external_id=session.sandbox.id,
        )

    @mcp.tool
    async def nexus_report_task_status(
        workspace_session: str,
        task_id: str,
        status: Literal[
            "created", "running", "waiting_for_human", "waiting_for_approval",
            "pause_requested", "paused", "resume_requested", "completed", "failed", "cancelled"
        ],
    ) -> dict[str, Any]:
        """Report the current state of this task to Savira Nexus.

When to use: Report the current state of this task to Savira Nexus.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- task_id (str; required): Savira Nexus task identifier associated with this running agent task.
- status (Literal['created', 'running', 'waiting_for_human', 'waiting_for_approval', 'pause_requested', 'paused', 'resume_requested', 'completed', 'failed', 'cancelled']; required): New task lifecycle state. Use only one of the allowed state values from the input schema.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an ephemeral MCP-session capability, not a project ID or sandbox ID; if invalid/stale, call open_project again.
- Savira Nexus workflow: use the task_id associated with this workspace. Ticket, inbox, and voice-message tools operate on that task's operator-intervention channel; poll control/message tools when waiting for a human."""
        session = await runtime.get(workspace_session, touch_activity=False)
        result = await api.report_task_status(
            task_id=task_id,
            sandbox_external_id=session.sandbox.id,
            status=status,
        )
        if status in {"completed", "failed", "cancelled"}:
            ownership = await api.get_sandbox_ownership(session.sandbox.id)
            if not ownership.get("occupied"):
                revoke_project_workspace_sessions(session.project_id)
        return result

    @mcp.tool
    async def nexus_request_voice_session(
        workspace_session: str,
        task_id: str,
        reason: str = "I need human assistance.",
    ) -> dict[str, Any]:
        """Request a human voice session for this task.

When to use: Request a human voice session for this task.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- task_id (str; required): Savira Nexus task identifier associated with this running agent task.
- reason (str; optional; default='I need human assistance.'): Human-readable reason for requesting assistance or a voice session.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an ephemeral MCP-session capability, not a project ID or sandbox ID; if invalid/stale, call open_project again.
- Savira Nexus workflow: use the task_id associated with this workspace. Ticket, inbox, and voice-message tools operate on that task's operator-intervention channel; poll control/message tools when waiting for a human."""
        session = await runtime.get(workspace_session, touch_activity=False)
        return await api.request_voice_session(
            task_id=task_id,
            sandbox_external_id=session.sandbox.id,
            reason=reason,
        )

    @mcp.tool
    async def nexus_get_task_control(workspace_session: str, task_id: str) -> dict[str, Any]:
        """Poll this task's control state frequently, especially while running or during a voice session.

When to use: Poll this task's control state frequently, especially while running or during a voice session.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- task_id (str; required): Savira Nexus task identifier associated with this running agent task.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an ephemeral MCP-session capability, not a project ID or sandbox ID; if invalid/stale, call open_project again.
- Savira Nexus workflow: use the task_id associated with this workspace. Ticket, inbox, and voice-message tools operate on that task's operator-intervention channel; poll control/message tools when waiting for a human."""
        session = await runtime.get(workspace_session, touch_activity=False)
        return await api.get_task_control(
            task_id=task_id,
            sandbox_external_id=session.sandbox.id,
        )

    @mcp.tool
    async def nexus_list_call_messages(
        workspace_session: str,
        task_id: str,
        call_id: str,
        after_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch operator messages in an active voice session. Use after_id to poll incrementally.

When to use: Fetch operator messages in an active voice session. Use after_id to poll incrementally.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- task_id (str; required): Savira Nexus task identifier associated with this running agent task.
- call_id (str; required): Identifier for the active voice/call session.
- after_id (str | None; optional; default=None): Message ID cursor; use it to retrieve only messages newer than the last message already processed.

Returns: list[dict[str, Any]]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an ephemeral MCP-session capability, not a project ID or sandbox ID; if invalid/stale, call open_project again.
- Savira Nexus workflow: use the task_id associated with this workspace. Ticket, inbox, and voice-message tools operate on that task's operator-intervention channel; poll control/message tools when waiting for a human."""
        session = await runtime.get(workspace_session, touch_activity=False)
        return await api.list_call_messages(
            call_id=call_id,
            task_id=task_id,
            sandbox_external_id=session.sandbox.id,
            after_id=after_id,
        )

    @mcp.tool
    async def nexus_send_call_message(
        workspace_session: str,
        task_id: str,
        call_id: str,
        content: str,
    ) -> dict[str, Any]:
        """Send a text response to the operator's active voice session for browser speech output.

When to use: Send a text response to the operator's active voice session for browser speech output.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- task_id (str; required): Savira Nexus task identifier associated with this running agent task.
- call_id (str; required): Identifier for the active voice/call session.
- content (str; required): Text or payload to write/send. For file writes this is the complete content unless mode says append.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an ephemeral MCP-session capability, not a project ID or sandbox ID; if invalid/stale, call open_project again.
- Savira Nexus workflow: use the task_id associated with this workspace. Ticket, inbox, and voice-message tools operate on that task's operator-intervention channel; poll control/message tools when waiting for a human."""
        session = await runtime.get(workspace_session, touch_activity=False)
        return await api.send_call_message(
            call_id=call_id,
            task_id=task_id,
            sandbox_external_id=session.sandbox.id,
            content=content,
        )


    @mcp.tool
    async def nexus_claim_next_task(workspace_session: str) -> dict[str, Any] | None:
        """Deprecated: task selection is now explicit and controlled by the user.

Do not call this tool. At the beginning of a chat call nexus_start_agent_session, show the available tasks, and wait for the user to select one. Then call nexus_switch_task. While a task is active, poll only nexus_check_task_inbox for that task. Never auto-claim another task when a new task appears.

This tool remains registered for compatibility but intentionally refuses to claim work."""
        raise RuntimeError(
            "Automatic task claiming is disabled. Call nexus_start_agent_session, "
            "ask the user to choose a task, then call nexus_switch_task. "
            "Only poll the active task's message inbox until the user explicitly switches."
        )


    @mcp.tool
    async def nexus_check_task_inbox(
        workspace_session: str, agent_session_id: str, task_id: str, limit: int = 20
    ) -> list[dict[str, Any]]:
        """Consume messages sent by the operator to this running task.

When to use: Consume messages sent by the operator to this running task.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- agent_session_id (str; required): Exact chat session ID returned by nexus_start_agent_session.
- task_id (str; required): The currently active task ID returned by nexus_switch_task.
- limit (int; optional; default=20): Maximum number of messages/records to return.

Returns: list[dict[str, Any]]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an ephemeral MCP-session capability, not a project ID or sandbox ID; if invalid/stale, call open_project again.
- Savira Nexus workflow: use the task_id associated with this workspace. Ticket, inbox, and voice-message tools operate on that task's operator-intervention channel; poll control/message tools when waiting for a human."""
        session = await runtime.get(workspace_session, touch_activity=False)
        return await api.poll_task_inbox(
            task_id=task_id,
            sandbox_external_id=session.sandbox.id,
            agent_session_id=agent_session_id,
            limit=limit,
        )

    @mcp.tool
    async def nexus_reply_to_task_message(
        workspace_session: str, agent_session_id: str, task_id: str, content: str
    ) -> dict[str, Any]:
        """Reply to the operator in this task's dashboard conversation.

When to use: Reply to the operator in this task's dashboard conversation.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- agent_session_id (str; required): Exact chat session ID returned by nexus_start_agent_session.
- task_id (str; required): The currently active task ID returned by nexus_switch_task.
- content (str; required): Message to send in the active task conversation.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an ephemeral MCP-session capability, not a project ID or sandbox ID; if invalid/stale, call open_project again.
- Savira Nexus workflow: use the task_id associated with this workspace. Ticket, inbox, and voice-message tools operate on that task's operator-intervention channel; poll control/message tools when waiting for a human."""
        session = await runtime.get(workspace_session, touch_activity=False)
        return await api.reply_to_task_message(
            task_id=task_id,
            sandbox_external_id=session.sandbox.id,
            agent_session_id=agent_session_id,
            content=content,
        )
