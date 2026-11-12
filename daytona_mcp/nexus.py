from __future__ import annotations

import json
import os
from pathlib import PurePosixPath
from typing import Any, Literal
from urllib.parse import quote

import httpx
from redis.asyncio import Redis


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
        self.base_url = (base_url or os.getenv("SAVIRA_NEXUS_API_URL", "")).rstrip("/")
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
                "Savira Nexus integration is not configured. Set SAVIRA_NEXUS_API_URL "
                "and SAVIRA_NEXUS_MCP_TOKEN in the Savira Nexus MCP server environment."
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

    async def poll_task_inbox(
        self, *, task_id: str, sandbox_external_id: str, limit: int = 20
    ) -> list[dict[str, Any]]:
        """Atomically consume pending messages from this task's durable Redis queue."""
        if not self.redis_url:
            raise RuntimeError(
                "Task inbox queue is not configured. Set SAVIRA_NEXUS_REDIS_URL "
                "to the same Redis instance used by the Savira Nexus backend."
            )
        if self._redis is None:
            self._redis = Redis.from_url(self.redis_url, decode_responses=True)
        queue_key = (
            f"savira:nexus:sandbox:{sandbox_external_id}:task:{task_id}:inbox"
        )
        pipe = self._redis.pipeline(transaction=True)
        for _ in range(max(1, min(limit, 100))):
            pipe.lpop(queue_key)
        raw_items = await pipe.execute()
        messages = []
        for raw in raw_items:
            if raw:
                item = json.loads(raw)
                if item.get("task_id") == task_id:
                    messages.append(item)
        return messages

    async def reply_to_task_message(
        self, *, task_id: str, sandbox_external_id: str, content: str
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/api/v1/agent/tasks/{quote(task_id, safe='')}/messages",
            params={"sandbox_external_id": sandbox_external_id},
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

    @mcp.tool
    async def nexus_check_config_files(
        workspace_session: str,
        required_paths: list[str],
    ) -> dict[str, list[str]]:
        """Check whether required project config files already exist in this sandbox.

        This checks file metadata only and never reads or returns file contents.
        Call before requesting .env or config uploads. Create a file ticket only
        for paths reported as missing; after upload, check again before retrying.
        """
        session = runtime.get(workspace_session)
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

        Call once when starting a distinct unit of work. Save the returned task_id and
        use it for every ticket and status update belonging to this task.
        """
        session = runtime.get(workspace_session)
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

        The backend verifies that task_id belongs to the sandbox in workspace_session.
        The operator is notified by Savira Nexus when notification delivery is configured.
        """
        session = runtime.get(workspace_session)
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

        Poll this tool after creating a ticket. Uploaded files are never returned here;
        the response contains ticket metadata and safe text response fields only.
        """
        session = runtime.get(workspace_session)
        return await api.get_ticket(
            ticket_id=ticket_id,
            task_id=task_id,
            sandbox_external_id=session.sandbox.id,
        )

    @mcp.tool
    async def nexus_list_task_tickets(
        workspace_session: str, task_id: str
    ) -> list[dict[str, Any]]:
        """List intervention tickets belonging to this task and current Daytona sandbox."""
        session = runtime.get(workspace_session)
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

        The backend checks both task_id and the current Daytona sandbox before updating.
        """
        session = runtime.get(workspace_session)
        return await api.report_task_status(
            task_id=task_id,
            sandbox_external_id=session.sandbox.id,
            status=status,
        )

    @mcp.tool
    async def nexus_request_voice_session(
        workspace_session: str,
        task_id: str,
        reason: str = "I need human assistance.",
    ) -> dict[str, Any]:
        """Request a human voice session for this task.

        Savira Nexus notifies the operator and asks the agent to checkpoint and pause.
        The agent must report paused before the operator can connect. A dropped call
        never grants permission to resume.
        """
        session = runtime.get(workspace_session)
        return await api.request_voice_session(
            task_id=task_id,
            sandbox_external_id=session.sandbox.id,
            reason=reason,
        )

    @mcp.tool
    async def nexus_get_task_control(workspace_session: str, task_id: str) -> dict[str, Any]:
        """Poll this task's control state frequently, especially while running or during a voice session.

        If control is checkpoint_and_pause, persist a checkpoint, stop launching commands,
        wait for in-flight commands to finish or cancel them safely, and report status=paused
        only after the process is genuinely quiescent. If control is remain_paused, do not
        resume. Resume only when control is resume_after_explicit_approval; report status=running
        after restoring the checkpoint. A lost call is never permission to resume.
        """
        session = runtime.get(workspace_session)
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
        """Fetch operator messages in an active voice session. Use after_id to poll incrementally."""
        session = runtime.get(workspace_session)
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
        """Send a text response to the operator's active voice session for browser speech output."""
        session = runtime.get(workspace_session)
        return await api.send_call_message(
            call_id=call_id,
            task_id=task_id,
            sandbox_external_id=session.sandbox.id,
            content=content,
        )


    @mcp.tool
    async def nexus_claim_next_task(workspace_session: str) -> dict[str, Any] | None:
        """Claim the oldest queued Savira Nexus task assigned to this Daytona sandbox.

        Call this from an agent worker polling loop. A returned task is marked running;
        execute its description in the returned sandbox workspace and report completed
        or failed with nexus_report_task_status.
        """
        session = runtime.get(workspace_session)
        return await api._request(
            "POST",
            "/api/v1/agent/tasks/claim",
            params={"sandbox_external_id": session.sandbox.id},
        )


    @mcp.tool
    async def nexus_check_task_inbox(
        workspace_session: str, task_id: str, limit: int = 20
    ) -> list[dict[str, Any]]:
        """Consume messages sent by the operator to this running task.

        Call at safe checkpoints during long-running work. Messages are atomically
        consumed from this task's sandbox-scoped durable Redis queue. Returned
        messages are removed from the pending queue and should be processed promptly.
        """
        session = runtime.get(workspace_session)
        return await api.poll_task_inbox(
            task_id=task_id,
            sandbox_external_id=session.sandbox.id,
            limit=limit,
        )

    @mcp.tool
    async def nexus_reply_to_task_message(
        workspace_session: str, task_id: str, content: str
    ) -> dict[str, Any]:
        """Reply to the operator in this task's dashboard conversation."""
        session = runtime.get(workspace_session)
        return await api.reply_to_task_message(
            task_id=task_id,
            sandbox_external_id=session.sandbox.id,
            content=content,
        )
