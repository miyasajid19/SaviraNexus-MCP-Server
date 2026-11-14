from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import shlex
import time
import tomllib
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from fastmcp import FastMCP
from fastmcp.tools.base import ToolResult
from mcp.types import ImageContent

from .daytona import normalize_daytona_target
from .workspace import SandboxWorkspace

_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
_PTY_TERMINAL_STATES = {"completed", "failed", "closed"}
logger = logging.getLogger(__name__)


def _dump(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json", exclude_none=True)
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        return {str(k): _dump(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_dump(v) for v in value]
    return str(value)


def _preview_without_token(value: Any) -> dict[str, Any]:
    data = _dump(value)
    if not isinstance(data, dict):
        return {"url": str(getattr(value, "url", ""))}
    data.pop("token", None)
    return data


def _secret_metadata(value: Any) -> dict[str, Any]:
    fields = ("id", "name", "description", "created_at", "updated_at", "placeholder", "hosts")
    return {field: _dump(getattr(value, field)) for field in fields
            if getattr(value, field, None) is not None}


@dataclass
class PtyRecord:
    workspace_session: str
    sandbox: Any
    handle: Any
    session_id: str
    output: deque[str] = field(default_factory=deque)
    output_chars: int = 0
    status: str = "running"
    error: str | None = None
    reader: asyncio.Task | None = None
    started_at: float = field(default_factory=time.time)
    last_activity_at: float = field(default_factory=time.time)


class AdvancedRuntime:
    def __init__(self):
        self.ptys: dict[str, PtyRecord] = {}
        self.previews: dict[tuple[str, int], dict[str, Any]] = {}
        self.test_runs: dict[str, dict[str, Any]] = {}
        self.lsps: dict[str, Any] = {}


def register_advanced_tools(mcp: FastMCP, manager: Any, runtime: Any,
                            terminal: Any):
    """Register Daytona capabilities backed by APIs in the installed SDK."""
    state = AdvancedRuntime()

    async def opened(workspace_session: str):
        return await runtime.get(workspace_session)

    async def client():
        return await manager.client()

    async def signed_preview(workspace_session: str, port: int):
        record = state.previews.setdefault((workspace_session, port), {"tokens": [], "created_at": time.time()})
        if len(record["tokens"]) >= 20:
            raise ValueError("Preview URL limit reached for this port; call close_port before creating another.")
        link = await (await opened(workspace_session)).sandbox.create_signed_preview_url(
            port, expires_in_seconds=3600)
        record["tokens"].append(getattr(link, "token", None))
        record["created_at"] = time.time()
        return link

    def sandbox_view(sandbox: Any) -> dict[str, Any]:
        fields = ("id", "name", "state", "desired_state", "snapshot", "target", "cpu",
                  "memory", "disk", "gpu", "gpu_type", "public", "labels", "created_at",
                  "updated_at", "last_activity_at", "recoverable", "error_reason", "volumes")
        return {key: _dump(getattr(sandbox, key, None)) for key in fields
                if getattr(sandbox, key, None) is not None}

    @mcp.tool
    async def get_sandbox_info(workspace_session: str) -> dict[str, Any]:
        """Return Daytona sandbox identity, state, resources, target, and labels.

When to use: Return Daytona sandbox identity, state, resources, target, and labels.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        return sandbox_view((await opened(workspace_session)).sandbox)

    @mcp.tool
    async def get_sandbox_state(workspace_session: str) -> dict[str, Any]:
        """Return current and desired Daytona sandbox state.

When to use: Return current and desired Daytona sandbox state.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        s = (await opened(workspace_session)).sandbox
        return {"sandbox_id": s.id, "state": str(getattr(s, "state", "unknown")),
                "desired_state": str(getattr(s, "desired_state", "unknown")),
                "recoverable": getattr(s, "recoverable", None)}

    @mcp.tool
    async def get_sandbox_resources(workspace_session: str) -> dict[str, Any]:
        """Return the resources Daytona reports for this sandbox.

When to use: Return the resources Daytona reports for this sandbox.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        s = (await opened(workspace_session)).sandbox
        return {k: _dump(getattr(s, k, None)) for k in ("cpu", "memory", "disk", "gpu", "gpu_type")}

    @mcp.tool
    async def list_sandboxes(limit: int = 50, state_filter: str | None = None) -> list[dict[str, Any]]:
        """List Daytona sandboxes visible to the configured Daytona account.

When to use: List Daytona sandboxes visible to the configured Daytona account.

Arguments:
- limit (int; optional; default=50): Maximum number of messages/records to return.
- state_filter (str | None; optional; default=None): Input value for state filter. Follow the declared type and constraints in the input schema.

Returns: list[dict[str, Any]]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Operational guidance: use the returned identifiers and status fields to drive the next step. If the tool reports a limitation or failure, explain it accurately and do not claim the requested action succeeded."""
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        from daytona import ListSandboxesQuery, SandboxState
        if state_filter:
            normalized_state = state_filter.casefold()
            valid_states = {state.value for state in SandboxState}
            if normalized_state not in valid_states:
                raise ValueError("state_filter is not a recognized Daytona sandbox state")
            states = [SandboxState(normalized_state)]
        else:
            states = None
        query = ListSandboxesQuery(limit=limit, states=states)
        result = []
        async for sandbox in (await client()).list(query):
            result.append(sandbox_view(sandbox))
            if len(result) >= limit:
                break
        return result

    @mcp.tool
    async def pause_sandbox(workspace_session: str) -> dict[str, Any]:
        """Pause the current sandbox; supported by Daytona for eligible sandbox classes.

When to use: Pause the current sandbox; supported by Daytona for eligible sandbox classes.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        s = (await opened(workspace_session)).sandbox
        await s.pause(timeout=60)
        return {"sandbox_id": s.id, "state": str(getattr(s, "state", "paused")), "operation": "pause_requested"}

    @mcp.tool
    async def resume_sandbox(workspace_session: str) -> dict[str, Any]:
        """Resume a paused or stopped sandbox and wait for Daytona to report it started.

When to use: Resume a paused or stopped sandbox and wait for Daytona to report it started.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        s = (await opened(workspace_session)).sandbox
        await s.start(timeout=60)
        await s.wait_for_sandbox_start(timeout=60)
        await s.refresh_data()
        return sandbox_view(s)

    @mcp.tool
    async def fork_sandbox(workspace_session: str, name: str | None = None) -> dict[str, Any]:
        """Fork the current sandbox into a separate Daytona sandbox.

When to use: Fork the current sandbox into a separate Daytona sandbox.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- name (str | None; optional; default=None): Name or identifier of the Daytona resource. Use the exact name returned by its corresponding create/list tool.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        if name and not _SAFE_NAME.fullmatch(name):
            raise ValueError("name must be 1-80 safe letters, numbers, dot, underscore, or dash")
        forked = await (await opened(workspace_session)).sandbox.fork(name=name, timeout=120)
        return {"sandbox": sandbox_view(forked), "project_association": "detached"}

    async def resize_sandbox_impl(workspace_session: str, cpu: int | None = None,
                                  memory_gib: int | None = None, disk_gib: int | None = None,
                                  gpu: int | None = None, gpu_type: str | None = None) -> dict[str, Any]:
        from daytona import Resources
        for label, value, maximum in (("cpu", cpu, 128), ("memory_gib", memory_gib, 1024),
                                      ("disk_gib", disk_gib, 4096), ("gpu", gpu, 8)):
            if value is not None and (isinstance(value, bool) or not 1 <= value <= maximum):
                raise ValueError(f"{label} must be between 1 and {maximum}")
        if all(v is None for v in (cpu, memory_gib, disk_gib, gpu, gpu_type)):
            raise ValueError("At least one resource setting is required")
        args = {"cpu": cpu, "memory": memory_gib, "disk": disk_gib, "gpu": gpu}
        if gpu_type:
            from daytona import GpuType
            try:
                args["gpu_type"] = GpuType(gpu_type)
            except ValueError:
                raise ValueError("gpu_type is not recognized by the installed Daytona SDK") from None
        s = (await opened(workspace_session)).sandbox
        await s.resize(Resources(**args), timeout=120)
        await s.wait_for_resize_complete(timeout=120)
        await s.refresh_data()
        return sandbox_view(s)

    @mcp.tool
    async def resize_sandbox(workspace_session: str, cpu: int | None = None,
                             memory_gib: int | None = None, disk_gib: int | None = None,
                             gpu: int | None = None, gpu_type: str | None = None) -> dict[str, Any]:
        """Resize sandbox CPU/RAM/disk/GPU using Daytona Resources; account quotas apply.

When to use: Resize sandbox CPU/RAM/disk/GPU using Daytona Resources; account quotas apply.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- cpu (int | None; optional; default=None): Requested virtual CPU count. Actual availability and quota enforcement are determined by Daytona.
- memory_gib (int | None; optional; default=None): Requested memory size in GiB. Actual availability and quota enforcement are determined by Daytona.
- disk_gib (int | None; optional; default=None): Requested disk size in GiB. Actual availability and quota enforcement are determined by Daytona.
- gpu (int | None; optional; default=None): Requested GPU count. Actual availability and quota enforcement are determined by Daytona.
- gpu_type (str | None; optional; default=None): Optional Daytona GPU type/model selector supported by the account.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        return await resize_sandbox_impl(workspace_session, cpu, memory_gib, disk_gib, gpu, gpu_type)

    async def delete_sandbox_impl(workspace_session: str, confirm_sandbox_id: str) -> dict[str, Any]:
        s = (await opened(workspace_session)).sandbox
        if confirm_sandbox_id != s.id:
            raise ValueError("Deletion refused: confirm_sandbox_id must exactly match the sandbox ID")
        related_sessions = {token for token, session in runtime.sessions.items()
                            if session.sandbox.id == s.id}
        active = []
        for token in related_sessions:
            commands = terminal.list_commands(token)["processes"] if token in terminal.sessions else []
            active.extend(cmd["process_id"] for cmd in commands
                          if cmd["status"] in {"running", "stopping"})
        active_ptys = [item.session_id for item in state.ptys.values()
                       if item.workspace_session in related_sessions and item.status not in _PTY_TERMINAL_STATES]
        if active or active_ptys:
            raise ValueError("Stop active processes and PTYs before deleting the sandbox: " +
                             ", ".join([*active, *active_ptys]))
        await s.delete(timeout=120, wait=True)
        project_id = (await opened(workspace_session)).project_id
        manager.store.clear_sandbox(project_id)
        manager.store.delete_project_workspace_sessions(project_id)
        for token, session in list(runtime.sessions.items()):
            if session.sandbox.id == s.id:
                runtime.sessions.pop(token, None)
                terminal.sessions.pop(token, None)
                terminal._session_locks.pop(token, None)
        return {"sandbox_id": s.id, "deleted": True,
                "note": "The project registration remains; opening it creates a fresh sandbox."}

    @mcp.tool
    async def delete_sandbox(workspace_session: str, confirm_sandbox_id: str) -> dict[str, Any]:
        """Permanently delete the project sandbox; confirm_sandbox_id must exactly match its ID.

When to use: Permanently delete the project sandbox; confirm_sandbox_id must exactly match its ID.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- confirm_sandbox_id (str; required): Safety confirmation: must exactly equal the target sandbox ID returned by the server. Do not guess or omit it.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Side effects: this operation changes or controls remote workspace/GitHub state. Verify the target and scope before calling; do not broaden the requested operation.
- Safety: deletion is destructive and may permanently remove sandbox data. Stop is reversible; delete only when explicitly requested and after matching the exact sandbox ID."""
        return await delete_sandbox_impl(workspace_session, confirm_sandbox_id)

    @mcp.tool
    async def create_snapshot(workspace_session: str, name: str) -> dict[str, Any]:
        """Create a named snapshot of the current sandbox using Daytona's snapshot API.

When to use: Create a named snapshot of the current sandbox using Daytona's snapshot API.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- name (str; required): Name or identifier of the Daytona resource. Use the exact name returned by its corresponding create/list tool.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        if not _SAFE_NAME.fullmatch(name):
            raise ValueError("name must be 1-80 safe letters, numbers, dot, underscore, or dash")
        s = (await opened(workspace_session)).sandbox
        await s.create_snapshot(name, timeout=300)
        snapshot = await (await client()).snapshot.get(name)
        return _dump(snapshot)

    @mcp.tool
    async def list_snapshots(page: int = 1, limit: int = 50,
                             source_sandbox_id: str | None = None) -> dict[str, Any]:
        """List Daytona snapshots, optionally filtered by source sandbox ID.

When to use: List Daytona snapshots, optionally filtered by source sandbox ID.

Arguments:
- page (int; optional; default=1): 1-based page number for paginated results.
- limit (int; optional; default=50): Maximum number of messages/records to return.
- source_sandbox_id (str | None; optional; default=None): Optional sandbox ID used to filter snapshots by their source.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Operational guidance: use the returned identifiers and status fields to drive the next step. If the tool reports a limitation or failure, explain it accurately and do not claim the requested action succeeded."""
        if page < 1 or not 1 <= limit <= 100:
            raise ValueError("page must be positive and limit between 1 and 100")
        result = await (await client()).snapshot.list(page=page, limit=limit,
                                                      source_sandbox_id=source_sandbox_id)
        return _dump(result)

    @mcp.tool
    async def get_snapshot(name: str) -> dict[str, Any]:
        """Retrieve snapshot metadata by Daytona snapshot name.

When to use: Retrieve snapshot metadata by Daytona snapshot name.

Arguments:
- name (str; required): Name or identifier of the Daytona resource. Use the exact name returned by its corresponding create/list tool.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Operational guidance: use the returned identifiers and status fields to drive the next step. If the tool reports a limitation or failure, explain it accurately and do not claim the requested action succeeded."""
        return _dump(await (await client()).snapshot.get(name))

    @mcp.tool
    async def get_snapshot_status(name: str) -> dict[str, Any]:
        """Return current snapshot metadata/state as reported by Daytona.

When to use: Return current snapshot metadata/state as reported by Daytona.

Arguments:
- name (str; required): Name or identifier of the Daytona resource. Use the exact name returned by its corresponding create/list tool.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Operational guidance: use the returned identifiers and status fields to drive the next step. If the tool reports a limitation or failure, explain it accurately and do not claim the requested action succeeded."""
        item = await (await client()).snapshot.get(name)
        return _dump(item)

    @mcp.tool
    async def restore_snapshot(workspace_session: str, name: str, confirm_snapshot_name: str,
                               new_sandbox_name: str | None = None) -> dict[str, Any]:
        """Create a new sandbox from a snapshot (SDK has no in-place restore); confirm exact name.

When to use: Create a new sandbox from a snapshot (SDK has no in-place restore); confirm exact name.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- name (str; required): Name or identifier of the Daytona resource. Use the exact name returned by its corresponding create/list tool.
- confirm_snapshot_name (str; required): Safety confirmation: must exactly equal the snapshot name being deleted/restored.
- new_sandbox_name (str | None; optional; default=None): Optional name for the newly restored sandbox. Snapshot restoration creates a new sandbox rather than overwriting the current one.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Safety: snapshot restoration creates a separate sandbox; deletion is irreversible. Supply the exact confirmation value required by the schema."""
        if name != confirm_snapshot_name:
            raise ValueError("Restore refused: confirmation must exactly match the snapshot name")
        if new_sandbox_name and not _SAFE_NAME.fullmatch(new_sandbox_name):
            raise ValueError("new_sandbox_name is not valid")
        current = await opened(workspace_session)
        snapshot = await (await client()).snapshot.get(name)
        source_id = (getattr(snapshot, "source_sandbox_id", None)
                     or getattr(snapshot, "source_sandbox", None))
        if source_id and source_id != current.sandbox.id:
            raise PermissionError("Snapshot source does not match this project's current sandbox.")
        from daytona import CreateSandboxFromSnapshotParams
        params = CreateSandboxFromSnapshotParams(snapshot=name, name=new_sandbox_name)
        restored = await (await client()).create(params, timeout=120)
        return {"snapshot": _dump(snapshot), "sandbox": sandbox_view(restored),
                "project_id": current.project_id, "project_association": "detached",
                "note": "The SDK creates a new sandbox; it does not replace the registered project sandbox."}

    @mcp.tool
    async def delete_snapshot(name: str, confirm_snapshot_name: str) -> dict[str, Any]:
        """Delete a Daytona snapshot after exact-name confirmation.

When to use: Delete a Daytona snapshot after exact-name confirmation.

Arguments:
- name (str; required): Name or identifier of the Daytona resource. Use the exact name returned by its corresponding create/list tool.
- confirm_snapshot_name (str; required): Safety confirmation: must exactly equal the snapshot name being deleted/restored.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Side effects: this operation changes or controls remote workspace/GitHub state. Verify the target and scope before calling; do not broaden the requested operation.
- Safety: snapshot restoration creates a separate sandbox; deletion is irreversible. Supply the exact confirmation value required by the schema."""
        if name != confirm_snapshot_name:
            raise ValueError("Deletion refused: confirmation must exactly match snapshot name")
        svc = (await client()).snapshot
        snapshot = await svc.get(name)
        snapshot_keys = {str(getattr(snapshot, "id", "")), str(getattr(snapshot, "name", ""))}
        users = []
        from daytona import ListSandboxesQuery
        async for sandbox in (await client()).list(ListSandboxesQuery(limit=100)):
            if str(getattr(sandbox, "snapshot", "")) in snapshot_keys:
                users.append(getattr(sandbox, "id", "unknown"))
        if users:
            raise ValueError("Cannot delete a snapshot currently referenced by sandbox(s): " + ", ".join(users))
        await svc.delete(snapshot)
        return {"name": name, "deleted": True}

    @mcp.tool
    async def create_pty(workspace_session: str, cwd: str = ".", rows: int = 30,
                         cols: int = 100, command: str | None = None) -> dict[str, Any]:
        """Create an interactive PTY in a project workspace; optional command replaces the shell.

When to use: Create an interactive PTY in a project workspace; optional command replaces the shell.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- cwd (str; optional; default='.'): Working directory for the operation, relative to the project workspace root. Defaults to '.'.
- rows (int; optional; default=30): Terminal/PTY display height in character rows.
- cols (int; optional; default=100): Terminal/PTY display width in character columns.
- command (str | None; optional; default=None): Explicit shell command to run in the sandbox. Do not assume a package manager or script; inspect the project first when unsure.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        if not 1 <= rows <= 300 or not 1 <= cols <= 500:
            raise ValueError("rows must be 1-300 and cols 1-500")
        if command is not None and len(command) > 4096:
            raise ValueError("command exceeds 4096 characters")
        s = await opened(workspace_session)
        active_for_session = sum(p.workspace_session == workspace_session and p.status not in _PTY_TERMINAL_STATES
                                 for p in state.ptys.values())
        active_global = sum(p.status not in _PTY_TERMINAL_STATES for p in state.ptys.values())
        if active_for_session >= 8 or active_global >= 64:
            raise ValueError("PTY limit reached (8 per workspace session, 64 per server instance)")
        if len(state.ptys) >= 256:
            finished = sorted((p for p in state.ptys.values() if p.status != "running"),
                              key=lambda p: p.started_at)
            if not finished:
                raise ValueError("PTY history is full; close an existing PTY before creating another")
            for old in finished[:len(state.ptys) - 255]:
                if old.reader:
                    old.reader.cancel()
                    await asyncio.gather(old.reader, return_exceptions=True)
                try:
                    await old.handle.disconnect()
                except Exception:  # noqa: BLE001 - best-effort cleanup must not block shutdown
                    logger.debug("Could not disconnect expired PTY %s", old.session_id)
                state.ptys.pop(old.session_id, None)
        path = SandboxWorkspace(s.sandbox, s.path).validate_path(cwd)
        from daytona import PtySize
        pty_id = "mcp-pty-" + secrets.token_hex(12)
        rec_holder: dict[str, PtyRecord] = {}
        pending_output: deque[str] = deque()
        pending_chars = 0
        def on_data(data: bytes):
            nonlocal pending_chars
            text = data.decode("utf-8", errors="replace")
            record = rec_holder.get("record")
            if record:
                record.last_activity_at = time.time()
                record.output.append(text)
                record.output_chars += len(text)
                while record.output_chars > 500_000 and record.output:
                    record.output_chars -= len(record.output.popleft())
            else:
                pending_output.append(text)
                pending_chars += len(text)
                while pending_chars > 500_000 and pending_output:
                    pending_chars -= len(pending_output.popleft())
        handle = await s.sandbox.process.create_pty_session(
            pty_id, on_data, cwd=path, pty_size=PtySize(rows=rows, cols=cols))
        try:
            await asyncio.wait_for(handle.wait_for_connection(), timeout=10)
        except Exception as exc:  # noqa: BLE001 - normalize Daytona transport failures for MCP clients
            try:
                await handle.kill()
            finally:
                await handle.disconnect()
            raise RuntimeError(f"PTY did not become ready ({type(exc).__name__}).") from None
        record = PtyRecord(workspace_session, s.sandbox, handle, pty_id)
        record.output = pending_output
        record.output_chars = pending_chars
        rec_holder["record"] = record
        state.ptys[pty_id] = record
        async def watch_exit() -> None:
            try:
                result = await handle.wait()
                record.status = "completed" if result.exit_code == 0 else "failed"
                record.error = result.error
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - retain watcher state across SDK transport errors
                record.status = "disconnected"
                record.error = f"PTY watcher failed ({type(exc).__name__})."
        record.reader = asyncio.create_task(watch_exit())
        if command:
            try:
                await handle.send_input(command + "\n")
            except Exception as exc:  # noqa: BLE001 - normalize SDK write failures and clean up the PTY
                state.ptys.pop(pty_id, None)
                record.reader.cancel()
                await asyncio.gather(record.reader, return_exceptions=True)
                try:
                    await handle.kill()
                finally:
                    await handle.disconnect()
                raise RuntimeError(f"Could not send initial PTY command ({type(exc).__name__}).") from None
        return {"pty_id": pty_id, "status": record.status, "cwd": path,
                "rows": rows, "cols": cols, "command": command}

    @mcp.tool
    async def send_pty_input(workspace_session: str, pty_id: str, data: str) -> dict[str, Any]:
        """Send keyboard input to an active PTY owned by this workspace session.

When to use: Send keyboard input to an active PTY owned by this workspace session.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- pty_id (str; required): Identifier returned by create_pty for an interactive terminal session.
- data (str; required): Raw keyboard/input data to send to the active PTY.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        record = state.ptys.get(pty_id)
        if not record or record.workspace_session != workspace_session:
            raise ValueError("Unknown or inaccessible pty_id")
        if len(data) > 65536:
            raise ValueError("PTY input exceeds 65536 characters")
        await opened(workspace_session)
        await record.handle.send_input(data)
        record.last_activity_at = time.time()
        return {"pty_id": pty_id, "sent_chars": len(data), "status": record.status}

    @mcp.tool
    async def get_pty_output(workspace_session: str, pty_id: str,
                             max_chars: int = 65536) -> dict[str, Any]:
        """Read buffered PTY output. Output buffer is bounded to 500,000 characters.

When to use: Read buffered PTY output. Output buffer is bounded to 500,000 characters.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- pty_id (str; required): Identifier returned by create_pty for an interactive terminal session.
- max_chars (int; optional; default=65536): Input value for max chars. Follow the declared type and constraints in the input schema.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        if not 1 <= max_chars <= 100_000:
            raise ValueError("max_chars must be between 1 and 100000")
        record = state.ptys.get(pty_id)
        if not record or record.workspace_session != workspace_session:
            raise ValueError("Unknown or inaccessible pty_id")
        await opened(workspace_session)
        record.last_activity_at = time.time()
        joined = "".join(record.output)
        text = joined[-max_chars:]
        return {"pty_id": pty_id, "status": record.status, "output": text,
                "truncated": len(joined) > len(text), "error": record.error}

    @mcp.tool
    async def resize_pty(workspace_session: str, pty_id: str, rows: int, cols: int) -> dict[str, Any]:
        """Change interactive PTY dimensions.

When to use: Change interactive PTY dimensions.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- pty_id (str; required): Identifier returned by create_pty for an interactive terminal session.
- rows (int; required): Terminal/PTY display height in character rows.
- cols (int; required): Terminal/PTY display width in character columns.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        record = state.ptys.get(pty_id)
        if not record or record.workspace_session != workspace_session:
            raise ValueError("Unknown or inaccessible pty_id")
        if not 1 <= rows <= 300 or not 1 <= cols <= 500:
            raise ValueError("rows must be 1-300 and cols 1-500")
        await opened(workspace_session)
        from daytona import PtySize
        info = await record.handle.resize(PtySize(rows=rows, cols=cols))
        record.last_activity_at = time.time()
        return {"pty_id": pty_id, "session": _dump(info)}

    @mcp.tool
    async def close_pty(workspace_session: str, pty_id: str) -> dict[str, Any]:
        """Kill and disconnect an interactive PTY created by this server.

When to use: Kill and disconnect an interactive PTY created by this server.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- pty_id (str; required): Identifier returned by create_pty for an interactive terminal session.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Side effects: this operation changes or controls remote workspace/GitHub state. Verify the target and scope before calling; do not broaden the requested operation."""
        record = state.ptys.get(pty_id)
        if not record or record.workspace_session != workspace_session:
            raise ValueError("Unknown or inaccessible pty_id")
        await opened(workspace_session)
        if record.status not in _PTY_TERMINAL_STATES:
            try:
                await record.handle.kill()
            except Exception as exc:  # noqa: BLE001 - Daytona SDK errors vary by transport/backend
                record.status = "kill_failed"
                raise RuntimeError(f"Could not stop PTY process ({type(exc).__name__}); its record was retained.") from None
        if record.reader:
            record.reader.cancel()
            await asyncio.gather(record.reader, return_exceptions=True)
        await record.handle.disconnect()
        record.status = "closed"
        state.ptys.pop(pty_id, None)
        return {"pty_id": pty_id, "closed": True}

    @mcp.tool
    async def list_active_pty_sessions(workspace_session: str) -> list[dict[str, Any]]:
        """List active PTYs created through this MCP server for a workspace session.

When to use: List active PTYs created through this MCP server for a workspace session.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.

Returns: list[dict[str, Any]]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        await opened(workspace_session)
        local = [{"pty_id": p.session_id, "status": p.status, "started_at": p.started_at,
                  "buffered_chars": p.output_chars, "source": "mcp"} for p in state.ptys.values()
                 if p.workspace_session == workspace_session and p.status not in _PTY_TERMINAL_STATES]
        remote = await (await opened(workspace_session)).sandbox.process.list_pty_sessions()
        known = {item["pty_id"] for item in local}
        local.extend({"pty_id": getattr(item, "id", None) or getattr(item, "session_id", None),
                      "status": "running" if getattr(item, "active", False) else "closed",
                      "source": "daytona"}
                     for item in remote
                     if (getattr(item, "id", None) or getattr(item, "session_id", None)) not in known)
        return local

    async def discover_ports(workspace_session: str) -> dict[str, Any]:
        s = await opened(workspace_session)
        result = await s.sandbox.process.exec("ss -ltnH", cwd=s.path, timeout=10)
        if getattr(result, "exit_code", 1) != 0:
            return {"ports": [], "available": False,
                    "error": (getattr(result, "stderr", "") or "ss command failed")[:1000]}
        ports = set()
        for line in (getattr(result, "result", "") or "").splitlines():
            fields = line.split()
            match = re.search(r":(\d+)$", fields[3]) if len(fields) > 3 else None
            if match:
                ports.add(int(match.group(1)))
        return {"ports": sorted(ports), "available": True}

    @mcp.tool
    async def list_ports(workspace_session: str) -> dict[str, Any]:
        """Discover listening TCP ports using ss inside the sandbox; unavailable tools return an error.

When to use: Discover listening TCP ports using ss inside the sandbox; unavailable tools return an error.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        return await discover_ports(workspace_session)

    @mcp.tool
    async def expose_port(workspace_session: str, port: int) -> dict[str, Any]:
        """Request the actual Daytona preview link for a listening application port.

When to use: Request the actual Daytona preview link for a listening application port.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- port (int; required): TCP port used by the application inside the sandbox (not a host-machine port).

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        if not 1 <= port <= 65535:
            raise ValueError("port must be between 1 and 65535")
        link = await signed_preview(workspace_session, port)
        return {"port": port, "preview": _preview_without_token(link), "url": getattr(link, "url", None),
                "expires_in_seconds": 3600, "status": "exposed"}

    @mcp.tool
    async def get_preview_url(workspace_session: str, port: int) -> dict[str, Any]:
        """Retrieve a fresh Daytona preview URL for the specified port.

When to use: Retrieve a fresh Daytona preview URL for the specified port.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- port (int; required): TCP port used by the application inside the sandbox (not a host-machine port).

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        if not 1 <= port <= 65535:
            raise ValueError("port must be between 1 and 65535")
        link = await signed_preview(workspace_session, port)
        return {"port": port, "preview": _preview_without_token(link),
                "url": getattr(link, "url", None), "expires_in_seconds": 3600}

    async def get_port_status_impl(workspace_session: str, port: int) -> dict[str, Any]:
        if not 1 <= port <= 65535:
            raise ValueError("port must be between 1 and 65535")
        result = await discover_ports(workspace_session)
        return {"port": port, "listening": port in result.get("ports", []),
                "discovery_available": result.get("available", False), "error": result.get("error")}

    @mcp.tool
    async def get_port_status(workspace_session: str, port: int) -> dict[str, Any]:
        """Check whether the port is currently listening inside the sandbox.

When to use: Check whether the port is currently listening inside the sandbox.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- port (int; required): TCP port used by the application inside the sandbox (not a host-machine port).

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        return await get_port_status_impl(workspace_session, port)

    @mcp.tool
    async def close_port(workspace_session: str, port: int) -> dict[str, Any]:
        """Expire the signed Daytona preview URL previously issued for a port.

When to use: Expire the signed Daytona preview URL previously issued for a port.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- port (int; required): TCP port used by the application inside the sandbox (not a host-machine port).

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Side effects: this operation changes or controls remote workspace/GitHub state. Verify the target and scope before calling; do not broaden the requested operation."""
        old = state.previews.get((workspace_session, port))
        if old is None:
            return {"port": port, "closed": False, "message": "No signed preview URL is tracked by this server."}
        tokens = [token for token in old.get("tokens", []) if token]
        if not tokens:
            return {"port": port, "closed": False,
                    "message": "No revocable signed preview token is tracked for this port."}
        errors = []
        remaining = []
        for token in tokens:
            try:
                await (await opened(workspace_session)).sandbox.expire_signed_preview_url(port, token)
            except Exception as exc:  # noqa: BLE001 - report SDK errors without leaking tokens
                errors.append(type(exc).__name__)
                remaining.append(token)
        if errors:
            old["tokens"] = remaining
            return {"port": port, "closed": False, "expired_count": len(tokens) - len(errors),
                    "errors": errors, "message": "Some signed URLs may remain valid until their one-hour expiry."}
        state.previews.pop((workspace_session, port), None)
        return {"port": port, "closed": True}

    @mcp.tool
    async def get_application_preview(workspace_session: str, port: int) -> dict[str, Any]:
        """Return listening status and the actual preview URL for an application port.

When to use: Return listening status and the actual preview URL for an application port.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- port (int; required): TCP port used by the application inside the sandbox (not a host-machine port).

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        status = await get_port_status_impl(workspace_session, port)
        if not status["listening"]:
            return {**status, "preview_url": None}
        link = await signed_preview(workspace_session, port)
        return {**status, "preview": _preview_without_token(link),
                "url": getattr(link, "url", None), "expires_in_seconds": 3600}

    @mcp.tool
    async def stream_logs(workspace_session: str, process_id: str,
                          stdout_offset: int = 0, stderr_offset: int = 0,
                          max_bytes: int = 65536) -> dict[str, Any]:
        """Retrieve the next bounded chunk of stdout/stderr from a tracked command.

When to use: Retrieve the next bounded chunk of stdout/stderr from a tracked command.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- process_id (str; required): Process identifier returned when the command was started. It is scoped to the current MCP workspace/session.
- stdout_offset (int; optional; default=0): Byte offset into stdout from which to read. Pass the returned next offset on the next poll to avoid repeating output.
- stderr_offset (int; optional; default=0): Byte offset into stderr from which to read. Pass the returned next offset on the next poll to avoid repeating output.
- max_bytes (int; optional; default=65536): Maximum number of bytes to return in this response. Increase only when more output is genuinely needed.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        await opened(workspace_session)
        return terminal.read_output(workspace_session, process_id, stdout_offset, stderr_offset, max_bytes)

    @mcp.tool
    async def get_sandbox_logs(workspace_session: str, tail_chars: int = 65536) -> dict[str, Any]:
        """Return logs for commands tracked by this MCP session; Daytona has no aggregate sandbox log API here.

When to use: Return logs for commands tracked by this MCP session; Daytona has no aggregate sandbox log API here.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- tail_chars (int; optional; default=65536): Maximum number of trailing characters to include from captured process output.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        await opened(workspace_session)
        if not 1 <= tail_chars <= 200000:
            raise ValueError("tail_chars must be between 1 and 200000")
        items = (terminal.list_commands(workspace_session)["processes"]
                 if workspace_session in terminal.sessions else [])
        return {"source": "tracked_processes", "processes": [
            terminal.result(workspace_session, item["process_id"], min(tail_chars, 65536)) for item in items]}

    @mcp.tool
    async def get_application_logs(workspace_session: str, process_id: str,
                                   tail_chars: int = 65536) -> dict[str, Any]:
        """Return tracked process logs; app logs require an app process created through this server.

When to use: Return tracked process logs; app logs require an app process created through this server.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- process_id (str; required): Process identifier returned when the command was started. It is scoped to the current MCP workspace/session.
- tail_chars (int; optional; default=65536): Maximum number of trailing characters to include from captured process output.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        await opened(workspace_session)
        return terminal.result(workspace_session, process_id, tail_chars)

    @mcp.tool
    async def get_resource_usage(workspace_session: str) -> dict[str, Any]:
        """Return the latest CPU, memory, and disk metrics supplied by Daytona.

When to use: Return the latest CPU, memory, and disk metrics supplied by Daytona.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        metrics = await (await opened(workspace_session)).sandbox.get_metrics_latest()
        return _dump(metrics)

    @mcp.tool
    async def get_cpu_usage(workspace_session: str) -> dict[str, Any]:
        """Return Daytona-reported CPU count and use percentage.

When to use: Return Daytona-reported CPU count and use percentage.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        m = _dump(await (await opened(workspace_session)).sandbox.get_metrics_latest())
        return {k: m.get(k) for k in ("cpu_count", "cpu_used_pct", "timestamp")}

    @mcp.tool
    async def get_memory_usage(workspace_session: str) -> dict[str, Any]:
        """Return Daytona-reported memory totals, use, and cache values.

When to use: Return Daytona-reported memory totals, use, and cache values.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        m = _dump(await (await opened(workspace_session)).sandbox.get_metrics_latest())
        return {k: m.get(k) for k in ("mem_total", "mem_used", "mem_cache", "timestamp")}

    @mcp.tool
    async def get_disk_usage(workspace_session: str) -> dict[str, Any]:
        """Return Daytona-reported disk totals and use.

When to use: Return Daytona-reported disk totals and use.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        m = _dump(await (await opened(workspace_session)).sandbox.get_metrics_latest())
        return {k: m.get(k) for k in ("disk_total", "disk_used", "timestamp")}

    @mcp.tool
    async def get_network_usage(workspace_session: str) -> dict[str, Any]:
        """Explain that this installed Daytona SDK exposes no network-usage metrics.

When to use: Explain that this installed Daytona SDK exposes no network-usage metrics.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Capability limitation: the installed SDK does not expose the underlying operation; this tool reports that limitation and must not be described as having completed the action."""
        await opened(workspace_session)
        return {"available": False, "reason": "daytona 0.231.1 SandboxMetrics has no network counters."}

    @mcp.tool
    async def lsp_initialize(workspace_session: str, language_id: str = "python",
                             path: str = ".") -> dict[str, Any]:
        """Start Daytona's LSP server for a supported language and project path.

When to use: Start Daytona's LSP server for a supported language and project path.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- language_id (str; optional; default='python'): Language identifier understood by the language server, e.g. 'python'.
- path (str; optional; default='.'): Path relative to the project workspace root unless the tool explicitly documents another base. Use '.' for the workspace root.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        s = await opened(workspace_session)
        safe_path = SandboxWorkspace(s.sandbox, s.path).validate_path(path)
        previous = state.lsps.pop(workspace_session, None)
        if previous:
            await previous.stop()
        try:
            lsp = await s.sandbox.create_lsp_server(language_id, safe_path)
            await lsp.start()
        except Exception as exc:  # noqa: BLE001 - SDK error types vary across Daytona providers
            raise RuntimeError(f"Could not initialize Daytona LSP ({type(exc).__name__}); check language support and server availability.") from None
        state.lsps[workspace_session] = lsp
        return {"workspace_session": workspace_session, "language_id": language_id,
                "path": safe_path, "status": "started"}

    @mcp.tool
    async def lsp_completion(workspace_session: str, path: str, line: int, character: int) -> Any:
        """Return LSP completion suggestions at a zero-based line and character position.

When to use: Return LSP completion suggestions at a zero-based line and character position.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- path (str; required): Path relative to the project workspace root unless the tool explicitly documents another base. Use '.' for the workspace root.
- line (int; required): Zero-based document line position used by the language-server protocol.
- character (int; required): Zero-based character position within the document line.

Returns: Any. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        lsp = state.lsps.get(workspace_session)
        if not lsp:
            raise ValueError("Call lsp_initialize first")
        s = await opened(workspace_session)
        safe_path = SandboxWorkspace(s.sandbox, s.path).validate_path(path)
        if line < 0 or character < 0:
            raise ValueError("line and character are zero-based non-negative integers")
        from daytona import LspCompletionPosition
        await lsp.did_open(safe_path)
        return _dump(await lsp.completions(safe_path, LspCompletionPosition(line, character)))

    @mcp.tool
    async def lsp_document_symbols(workspace_session: str, path: str) -> Any:
        """Return LSP symbols declared in a workspace document.

When to use: Return LSP symbols declared in a workspace document.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- path (str; required): Path relative to the project workspace root unless the tool explicitly documents another base. Use '.' for the workspace root.

Returns: Any. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        lsp = state.lsps.get(workspace_session)
        if not lsp:
            raise ValueError("Call lsp_initialize first")
        s = await opened(workspace_session)
        safe_path = SandboxWorkspace(s.sandbox, s.path).validate_path(path)
        await lsp.did_open(safe_path)
        return _dump(await lsp.document_symbols(safe_path))

    @mcp.tool
    async def lsp_workspace_symbols(workspace_session: str, query: str) -> Any:
        """Search symbols in the LSP workspace.

When to use: Search symbols in the LSP workspace.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- query (str; required): Search text or query used to filter matching resources/symbols.

Returns: Any. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        lsp = state.lsps.get(workspace_session)
        if not lsp:
            raise ValueError("Call lsp_initialize first")
        if len(query) > 500:
            raise ValueError("query exceeds 500 characters")
        return _dump(await lsp.workspace_symbols(query))

    @mcp.tool
    async def lsp_shutdown(workspace_session: str) -> dict[str, Any]:
        """Stop and release the workspace LSP server.

When to use: Stop and release the workspace LSP server.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        lsp = state.lsps.pop(workspace_session, None)
        if lsp:
            await lsp.stop()
        return {"workspace_session": workspace_session, "stopped": bool(lsp)}

    def lsp_unsupported(name: str):
        return {"available": False, "tool": name,
                "reason": "Daytona Python SDK 0.231.1 LSP client does not expose this LSP method."}

    @mcp.tool
    async def lsp_hover(workspace_session: str, path: str, line: int, character: int) -> dict[str, Any]:
        """Report unsupported hover: SDK exposes no hover method.

When to use: Report unsupported hover: SDK exposes no hover method.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- path (str; required): Path relative to the project workspace root unless the tool explicitly documents another base. Use '.' for the workspace root.
- line (int; required): Zero-based document line position used by the language-server protocol.
- character (int; required): Zero-based character position within the document line.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Capability limitation: this tool is intentionally a capability/limitation response for the installed Daytona SDK; it does not perform the named LSP operation.
- Capability limitation: the installed SDK does not expose the underlying operation; this tool reports that limitation and must not be described as having completed the action."""
        await opened(workspace_session); return lsp_unsupported("hover")

    @mcp.tool
    async def lsp_definition(workspace_session: str, path: str, line: int, character: int) -> dict[str, Any]:
        """Report unsupported definition lookup: SDK exposes no definition method.

When to use: Report unsupported definition lookup: SDK exposes no definition method.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- path (str; required): Path relative to the project workspace root unless the tool explicitly documents another base. Use '.' for the workspace root.
- line (int; required): Zero-based document line position used by the language-server protocol.
- character (int; required): Zero-based character position within the document line.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Capability limitation: this tool is intentionally a capability/limitation response for the installed Daytona SDK; it does not perform the named LSP operation.
- Capability limitation: the installed SDK does not expose the underlying operation; this tool reports that limitation and must not be described as having completed the action."""
        await opened(workspace_session); return lsp_unsupported("definition")

    @mcp.tool
    async def lsp_references(workspace_session: str, path: str, line: int, character: int) -> dict[str, Any]:
        """Report unsupported reference lookup: SDK exposes no references method.

When to use: Report unsupported reference lookup: SDK exposes no references method.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- path (str; required): Path relative to the project workspace root unless the tool explicitly documents another base. Use '.' for the workspace root.
- line (int; required): Zero-based document line position used by the language-server protocol.
- character (int; required): Zero-based character position within the document line.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Capability limitation: this tool is intentionally a capability/limitation response for the installed Daytona SDK; it does not perform the named LSP operation.
- Capability limitation: the installed SDK does not expose the underlying operation; this tool reports that limitation and must not be described as having completed the action."""
        await opened(workspace_session); return lsp_unsupported("references")

    @mcp.tool
    async def lsp_diagnostics(workspace_session: str, path: str) -> dict[str, Any]:
        """Report unsupported diagnostics: SDK exposes no diagnostics method.

When to use: Report unsupported diagnostics: SDK exposes no diagnostics method.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- path (str; required): Path relative to the project workspace root unless the tool explicitly documents another base. Use '.' for the workspace root.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Capability limitation: this tool is intentionally a capability/limitation response for the installed Daytona SDK; it does not perform the named LSP operation.
- Capability limitation: the installed SDK does not expose the underlying operation; this tool reports that limitation and must not be described as having completed the action."""
        await opened(workspace_session); return lsp_unsupported("diagnostics")

    @mcp.tool
    async def lsp_code_actions(workspace_session: str, path: str, line: int, character: int) -> dict[str, Any]:
        """Report unsupported code actions: SDK exposes no code-actions method.

When to use: Report unsupported code actions: SDK exposes no code-actions method.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- path (str; required): Path relative to the project workspace root unless the tool explicitly documents another base. Use '.' for the workspace root.
- line (int; required): Zero-based document line position used by the language-server protocol.
- character (int; required): Zero-based character position within the document line.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Capability limitation: this tool is intentionally a capability/limitation response for the installed Daytona SDK; it does not perform the named LSP operation.
- Capability limitation: the installed SDK does not expose the underlying operation; this tool reports that limitation and must not be described as having completed the action."""
        await opened(workspace_session); return lsp_unsupported("code_actions")

    async def run_validation(workspace_session: str, kind: str, command: str | None = None,
                             cwd: str = ".") -> dict[str, Any]:
        s = await opened(workspace_session)
        ws = SandboxWorkspace(s.sandbox, s.path)
        full_cwd = ws.validate_path(cwd)
        if command is None:
            names = {str(x.get("name", "")) for x in await ws.list_directory(cwd)}
            package = {}
            if "package.json" in names:
                try:
                    package_path = "package.json" if cwd == "." else f"{cwd.rstrip('/')}/package.json"
                    package = json.loads((await ws.read_file(package_path))["content"])
                except (ValueError, UnicodeDecodeError):
                    package = {}
            scripts = package.get("scripts", {}) if isinstance(package, dict) else {}
            if not isinstance(scripts, dict):
                scripts = {}
            dependencies = package.get("dependencies", {}) if isinstance(package, dict) else {}
            dev_dependencies = package.get("devDependencies", {}) if isinstance(package, dict) else {}
            deps = {**(dependencies if isinstance(dependencies, dict) else {}),
                    **(dev_dependencies if isinstance(dev_dependencies, dict) else {})}
            is_node = "package.json" in names
            if is_node:
                if kind == "tests":
                    if "vitest" in deps:
                        command = "npm test -- --run" if scripts.get("test") else "npx vitest run"
                    elif "jest" in deps:
                        command = "npm test -- --runInBand" if scripts.get("test") else "npx jest --runInBand"
                    else:
                        command = "npm test"
                elif kind == "lint": command = "npm run lint" if scripts.get("lint") else "npx eslint ."
                elif kind == "typecheck": command = "npm run typecheck" if scripts.get("typecheck") else "npx tsc --noEmit"
                else: command = "npm run build"
            elif kind == "tests":
                command = "python -m pytest -q" if any(n in names for n in ("pytest.ini", "pyproject.toml", "conftest.py", "tests")) else "python -m unittest"
            elif kind == "lint": command = "ruff check ."
            elif kind == "typecheck": command = "python -m mypy ." if "mypy.ini" in names or "mypy" in names else "pyright"
            else: command = "python -m build"
        if not command.strip() or len(command) > 8192:
            raise ValueError("command must contain 1 to 8192 characters")
        label = f"{kind}: {command[:60]}"
        result = await terminal.start(workspace_session, s.sandbox, full_cwd, command, label)
        state.test_runs[result["process_id"]] = {"kind": kind, "workspace_session": workspace_session,
                                                "command": command, "started_at": time.time()}
        return {**result, "kind": kind, "workspace_session": workspace_session,
                "message": "Started asynchronously; collect output with get_test_results/get_build_results."}

    @mcp.tool
    async def run_tests(workspace_session: str, command: str | None = None,
                        cwd: str = ".") -> dict[str, Any]:
        """Detect common test runners or execute a caller-specified test command asynchronously.

When to use: Detect common test runners or execute a caller-specified test command asynchronously.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- command (str | None; optional; default=None): Explicit shell command to run in the sandbox. Do not assume a package manager or script; inspect the project first when unsure.
- cwd (str; optional; default='.'): Working directory for the operation, relative to the project workspace root. Defaults to '.'.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Execution pattern: command startup may return before completion. Save process_id, then poll get_process_status/get_process_output or the matching result tool until a terminal status is reported."""
        return await run_validation(workspace_session, "tests", command, cwd)

    @mcp.tool
    async def run_linter(workspace_session: str, command: str | None = None,
                         cwd: str = ".") -> dict[str, Any]:
        """Run a detected or explicitly specified linter without modifying source files.

When to use: Run a detected or explicitly specified linter without modifying source files.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- command (str | None; optional; default=None): Explicit shell command to run in the sandbox. Do not assume a package manager or script; inspect the project first when unsure.
- cwd (str; optional; default='.'): Working directory for the operation, relative to the project workspace root. Defaults to '.'.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Execution pattern: command startup may return before completion. Save process_id, then poll get_process_status/get_process_output or the matching result tool until a terminal status is reported."""
        return await run_validation(workspace_session, "lint", command, cwd)

    @mcp.tool
    async def run_type_checker(workspace_session: str, command: str | None = None,
                               cwd: str = ".") -> dict[str, Any]:
        """Run a detected or specified type-check command asynchronously.

When to use: Run a detected or specified type-check command asynchronously.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- command (str | None; optional; default=None): Explicit shell command to run in the sandbox. Do not assume a package manager or script; inspect the project first when unsure.
- cwd (str; optional; default='.'): Working directory for the operation, relative to the project workspace root. Defaults to '.'.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Execution pattern: command startup may return before completion. Save process_id, then poll get_process_status/get_process_output or the matching result tool until a terminal status is reported."""
        return await run_validation(workspace_session, "typecheck", command, cwd)

    @mcp.tool
    async def run_build(workspace_session: str, command: str | None = None,
                        cwd: str = ".") -> dict[str, Any]:
        """Run a detected or specified build command asynchronously.

When to use: Run a detected or specified build command asynchronously.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- command (str | None; optional; default=None): Explicit shell command to run in the sandbox. Do not assume a package manager or script; inspect the project first when unsure.
- cwd (str; optional; default='.'): Working directory for the operation, relative to the project workspace root. Defaults to '.'.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Execution pattern: command startup may return before completion. Save process_id, then poll get_process_status/get_process_output or the matching result tool until a terminal status is reported."""
        return await run_validation(workspace_session, "build", command, cwd)

    async def get_test_results_impl(workspace_session: str, process_id: str,
                                    tail_chars: int = 65536) -> dict[str, Any]:
        await opened(workspace_session)
        run = state.test_runs.get(process_id)
        if not run or run["workspace_session"] != workspace_session:
            raise ValueError("Unknown test/build process_id")
        result = terminal.result(workspace_session, process_id, tail_chars)
        return {**result, **run, "duration_seconds": time.time() - run["started_at"]}

    @mcp.tool
    async def get_test_results(workspace_session: str, process_id: str,
                               tail_chars: int = 65536) -> dict[str, Any]:
        """Return final or current output for a tracked validation run.

When to use: Return final or current output for a tracked validation run.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- process_id (str; required): Process identifier returned when the command was started. It is scoped to the current MCP workspace/session.
- tail_chars (int; optional; default=65536): Maximum number of trailing characters to include from captured process output.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        return await get_test_results_impl(workspace_session, process_id, tail_chars)

    @mcp.tool
    async def get_build_results(workspace_session: str, process_id: str,
                                tail_chars: int = 65536) -> dict[str, Any]:
        """Return final or current output for a tracked build run.

When to use: Return final or current output for a tracked build run.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- process_id (str; required): Process identifier returned when the command was started. It is scoped to the current MCP workspace/session.
- tail_chars (int; optional; default=65536): Maximum number of trailing characters to include from captured process output.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        return await get_test_results_impl(workspace_session, process_id, tail_chars)

    @mcp.tool
    async def analyze_test_failures(workspace_session: str, process_id: str,
                                    tail_chars: int = 65536) -> dict[str, Any]:
        """Extract common failure lines from captured test output; it does not guess beyond output.

When to use: Extract common failure lines from captured test output; it does not guess beyond output.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- process_id (str; required): Process identifier returned when the command was started. It is scoped to the current MCP workspace/session.
- tail_chars (int; optional; default=65536): Maximum number of trailing characters to include from captured process output.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        result = await get_test_results_impl(workspace_session, process_id, tail_chars)
        text = (result.get("stdout", "") + "\n" + result.get("stderr", ""))
        matches = [line for line in text.splitlines()
                   if re.search(r"(failed|error|exception|traceback|assertionerror)", line, re.IGNORECASE)]
        return {"process_id": process_id, "status": result["status"],
                "exit_code": result["exit_code"], "failure_lines": matches[-100:],
                "source": "captured output", "analysis": "No independent diagnosis is claimed."}

    @mcp.tool
    async def create_volume(name: str) -> dict[str, Any]:
        """Create a Daytona persistent volume.

When to use: Create a Daytona persistent volume.

Arguments:
- name (str; required): Name or identifier of the Daytona resource. Use the exact name returned by its corresponding create/list tool.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Operational guidance: use the returned identifiers and status fields to drive the next step. If the tool reports a limitation or failure, explain it accurately and do not claim the requested action succeeded."""
        if not _SAFE_NAME.fullmatch(name): raise ValueError("invalid volume name")
        return _dump(await (await client()).volume.create(name))

    @mcp.tool
    async def list_volumes() -> list[dict[str, Any]]:
        """List Daytona volumes visible to the configured account.

When to use: List Daytona volumes visible to the configured account.

Arguments: This tool takes no caller-supplied arguments.

Returns: list[dict[str, Any]]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Operational guidance: use the returned identifiers and status fields to drive the next step. If the tool reports a limitation or failure, explain it accurately and do not claim the requested action succeeded."""
        return _dump(await (await client()).volume.list())

    @mcp.tool
    async def get_volume(name: str) -> dict[str, Any]:
        """Retrieve volume metadata by name.

When to use: Retrieve volume metadata by name.

Arguments:
- name (str; required): Name or identifier of the Daytona resource. Use the exact name returned by its corresponding create/list tool.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Operational guidance: use the returned identifiers and status fields to drive the next step. If the tool reports a limitation or failure, explain it accurately and do not claim the requested action succeeded."""
        return _dump(await (await client()).volume.get(name))

    @mcp.tool
    async def mount_volume(workspace_session: str, volume_id: str, mount_path: str) -> dict[str, Any]:
        """Explain that live volume mounting is unavailable; Daytona mounts volumes at sandbox creation.

When to use: Explain that live volume mounting is unavailable; Daytona mounts volumes at sandbox creation.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- volume_id (str; required): Input value for volume id. Follow the declared type and constraints in the input schema.
- mount_path (str; required): Input value for mount path. Follow the declared type and constraints in the input schema.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Capability limitation: live mounting/unmounting is not available in the installed SDK; read the returned explanation instead of retrying with different arguments."""
        await opened(workspace_session)
        if not volume_id or not mount_path.startswith("/"):
            raise ValueError("volume_id is required and mount_path must be absolute")
        return {"mounted": False, "available": False,
                "reason": "Installed SDK supports VolumeMount on sandbox creation, but no live mount operation."}

    @mcp.tool
    async def unmount_volume(workspace_session: str, volume_id: str, mount_path: str) -> dict[str, Any]:
        """Explain that live volume unmount is unavailable in the installed SDK.

When to use: Explain that live volume unmount is unavailable in the installed SDK.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- volume_id (str; required): Input value for volume id. Follow the declared type and constraints in the input schema.
- mount_path (str; required): Input value for mount path. Follow the declared type and constraints in the input schema.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Capability limitation: live mounting/unmounting is not available in the installed SDK; read the returned explanation instead of retrying with different arguments."""
        await opened(workspace_session)
        return {"unmounted": False, "available": False,
                "reason": "Installed SDK exposes no live volume unmount operation."}

    @mcp.tool
    async def delete_volume(name: str, confirm_volume_name: str) -> dict[str, Any]:
        """Delete a Daytona volume after exact-name confirmation.

When to use: Delete a Daytona volume after exact-name confirmation.

Arguments:
- name (str; required): Name or identifier of the Daytona resource. Use the exact name returned by its corresponding create/list tool.
- confirm_volume_name (str; required): Safety confirmation: must exactly equal the volume name being deleted.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Side effects: this operation changes or controls remote workspace/GitHub state. Verify the target and scope before calling; do not broaden the requested operation."""
        if name != confirm_volume_name:
            raise ValueError("Deletion refused: confirmation must exactly match volume name")
        svc = (await client()).volume
        item = await svc.get(name)
        volume_ids = {str(getattr(item, "id", "")), str(getattr(item, "name", ""))}
        attached = []
        from daytona import ListSandboxesQuery
        async for sandbox in (await client()).list(ListSandboxesQuery(limit=100)):
            for mount in getattr(sandbox, "volumes", []) or []:
                if str(getattr(mount, "volume_id", "")) in volume_ids:
                    attached.append(getattr(sandbox, "id", "unknown"))
        if attached:
            raise ValueError("Cannot delete a volume attached to sandbox(s): " + ", ".join(attached))
        await svc.delete(item)
        return {"name": name, "deleted": True}

    @mcp.tool
    async def get_volume_usage(workspace_session: str, path: str = ".") -> dict[str, Any]:
        """Estimate bytes beneath a project path; Daytona SDK has no volume-specific usage endpoint.

When to use: Estimate bytes beneath a project path; Daytona SDK has no volume-specific usage endpoint.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- path (str; optional; default='.'): Path relative to the project workspace root unless the tool explicitly documents another base. Use '.' for the workspace root.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        s = await opened(workspace_session)
        ws = SandboxWorkspace(s.sandbox, s.path)
        safe = ws.validate_path(path)
        result = await s.sandbox.process.exec(f"du -sb -- {shlex.quote(safe)}", cwd=s.path, timeout=10)
        if getattr(result, "exit_code", 1) != 0:
            return {"available": False, "error": (getattr(result, "stderr", "") or "du failed")[:1000]}
        match = re.match(r"(\d+)", getattr(result, "result", "") or "")
        return {"available": bool(match), "path": path,
                "bytes": int(match.group(1)) if match else None,
                "source": "sandbox du estimate; not provider volume quota usage"}

    @mcp.tool
    async def set_environment_variables(workspace_session: str, variables: dict[str, str]) -> dict[str, Any]:
        """Set sandbox environment variables; values are never returned.

When to use: Set sandbox environment variables; values are never returned.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- variables (dict[str, str]; required): Environment variable name/value mapping. Never expose secret values in logs or final answers.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Side effects: this operation changes or controls remote workspace/GitHub state. Verify the target and scope before calling; do not broaden the requested operation.
- Secret handling: never put credentials in command-line arguments or logs. The server deliberately avoids returning plaintext secret values."""
        if not variables or len(variables) > 100:
            raise ValueError("variables must contain 1-100 entries")
        for key, value in variables.items():
            if not _ENV_NAME.fullmatch(key) or not isinstance(value, str) or len(value) > 32768:
                raise ValueError(f"Invalid environment variable name/value: {key}")
        s = (await opened(workspace_session)).sandbox
        await s.update_env(variables)
        return {"updated": sorted(variables), "values": "redacted"}

    @mcp.tool
    async def get_environment_variables(workspace_session: str, names: list[str] | None = None) -> dict[str, Any]:
        """List variable names; values are always redacted to avoid leaking secrets.

When to use: List variable names; values are always redacted to avoid leaking secrets.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- names (list[str] | None; optional; default=None): Optional allowlist of names to retrieve. When omitted, the tool follows its documented default listing behavior.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        sandbox = (await opened(workspace_session)).sandbox
        await sandbox.refresh_data()
        env = getattr(sandbox, "env", {}) or {}
        selected = {k: "[REDACTED]" for k in env if names is None or k in names}
        return {"variables": selected, "values_redacted": True}

    @mcp.tool
    async def delete_environment_variable(workspace_session: str, name: str) -> dict[str, Any]:
        """Remove a sandbox environment variable by name.

When to use: Remove a sandbox environment variable by name.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- name (str; required): Name or identifier of the Daytona resource. Use the exact name returned by its corresponding create/list tool.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Side effects: this operation changes or controls remote workspace/GitHub state. Verify the target and scope before calling; do not broaden the requested operation."""
        if not _ENV_NAME.fullmatch(name): raise ValueError("invalid environment variable name")
        await (await opened(workspace_session)).sandbox.update_env({}, unset=[name])
        return {"name": name, "deleted": True}

    @mcp.tool
    async def create_secret(name: str, value: str, description: str | None = None,
                            hosts: list[str] | None = None) -> dict[str, Any]:
        """Create a Daytona managed secret; response contains metadata only, never the value.

When to use: Create a Daytona managed secret; response contains metadata only, never the value.

Arguments:
- name (str; required): Name or identifier of the Daytona resource. Use the exact name returned by its corresponding create/list tool.
- value (str; required): Value to store for the named setting/secret. Treat it as sensitive and never repeat it in a response.
- description (str | None; optional; default=None): Additional human-readable context explaining the requested task/resource.
- hosts (list[str] | None; optional; default=None): Optional host allowlist controlling where a managed secret may be injected.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Secret handling: never put credentials in command-line arguments or logs. The server deliberately avoids returning plaintext secret values."""
        if not _SAFE_NAME.fullmatch(name) or not value:
            raise ValueError("name must be safe and value must be non-empty")
        from daytona import CreateSecretParams
        result = await (await client()).secret.create(CreateSecretParams(name=name, value=value,
                                                                         description=description, hosts=hosts))
        return _secret_metadata(result)

    @mcp.tool
    async def list_secrets(cursor: str | None = None, limit: int = 50) -> dict[str, Any]:
        """List managed secret metadata; SDK secret model omits plaintext secret values.

When to use: List managed secret metadata; SDK secret model omits plaintext secret values.

Arguments:
- cursor (str | None; optional; default=None): Opaque pagination cursor returned by a previous list operation; pass unchanged to fetch the next page.
- limit (int; optional; default=50): Maximum number of messages/records to return.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Operational guidance: use the returned identifiers and status fields to drive the next step. If the tool reports a limitation or failure, explain it accurately and do not claim the requested action succeeded."""
        if not 1 <= limit <= 100: raise ValueError("limit must be 1-100")
        result = await (await client()).secret.list(cursor=cursor, limit=limit)
        data = _dump(result)
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            fields = ("id", "name", "description", "created_at", "updated_at", "placeholder", "hosts")
            data["items"] = [{key: item[key] for key in fields if key in item}
                             for item in data["items"] if isinstance(item, dict)]
        return data

    @mcp.tool
    async def delete_secret(secret_id: str, confirm_secret_id: str) -> dict[str, Any]:
        """Delete a Daytona managed secret after exact ID confirmation.

When to use: Delete a Daytona managed secret after exact ID confirmation.

Arguments:
- secret_id (str; required): Input value for secret id. Follow the declared type and constraints in the input schema.
- confirm_secret_id (str; required): Safety confirmation: must exactly equal the secret ID being deleted.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Side effects: this operation changes or controls remote workspace/GitHub state. Verify the target and scope before calling; do not broaden the requested operation."""
        if not secret_id or secret_id != confirm_secret_id:
            raise ValueError("Deletion refused: confirmation must exactly match secret ID")
        await (await client()).secret.delete(secret_id)
        return {"secret_id": secret_id, "deleted": True}

    @mcp.tool
    async def build_image(name: str, base_image: str, commands: list[str] | None = None,
                          entrypoint: list[str] | None = None) -> dict[str, Any]:
        """Build a Daytona snapshot from a base image and bounded build commands.

When to use: Build a Daytona snapshot from a base image and bounded build commands.

Arguments:
- name (str; required): Name or identifier of the Daytona resource. Use the exact name returned by its corresponding create/list tool.
- base_image (str; required): Base container image from which to build the requested image/snapshot.
- commands (list[str] | None; optional; default=None): Ordered build commands executed while creating the image. Keep commands deterministic and avoid embedding credentials.
- entrypoint (list[str] | None; optional; default=None): Container entrypoint argument vector; use an array of executable/argument strings.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Operational guidance: use the returned identifiers and status fields to drive the next step. If the tool reports a limitation or failure, explain it accurately and do not claim the requested action succeeded."""
        if not _SAFE_NAME.fullmatch(name) or not base_image.strip() or len(base_image) > 512:
            raise ValueError("name and base_image are required and must be bounded")
        if commands is not None and (len(commands) > 100 or any(not c.strip() or len(c) > 4096 for c in commands)):
            raise ValueError("commands must contain at most 100 non-empty entries of at most 4096 characters")
        from daytona import CreateSnapshotParams, Image
        image = Image.base(base_image)
        if commands:
            image.run_commands(commands)
        snapshot = await (await client()).snapshot.create(CreateSnapshotParams(
            name=name, image=image, entrypoint=entrypoint), timeout=600)
        return _dump(snapshot)

    @mcp.tool
    async def list_images() -> dict[str, Any]:
        """Report that Daytona SDK exposes no image registry listing API.

When to use: Report that Daytona SDK exposes no image registry listing API.

Arguments: This tool takes no caller-supplied arguments.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Capability limitation: the installed SDK does not expose the underlying operation; this tool reports that limitation and must not be described as having completed the action."""
        return {"available": False, "images": [], "reason": "Installed SDK has no image list API; use snapshots."}

    @mcp.tool
    async def get_image(image: str) -> dict[str, Any]:
        """Report image lookup limitation; Daytona accepts image references during sandbox/snapshot creation.

When to use: Report image lookup limitation; Daytona accepts image references during sandbox/snapshot creation.

Arguments:
- image (str; required): Container image reference used when creating a sandbox or snapshot.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Capability limitation: the installed SDK does not expose the underlying operation; this tool reports that limitation and must not be described as having completed the action."""
        return {"available": False, "image": image,
                "reason": "Installed SDK has no image registry lookup API."}

    @mcp.tool
    async def create_sandbox_from_image(image: str, project_id: str,
                                        cpu: int = 2, memory_gib: int = 4,
                                        disk_gib: int = 8, target: str | None = None,
                                        volume_mounts: list[dict[str, str]] | None = None) -> dict[str, Any]:
        """Create a detached sandbox from an image reference and explicit resources.

When to use: Create a detached sandbox from an image reference and explicit resources.

Arguments:
- image (str; required): Container image reference used when creating a sandbox or snapshot.
- project_id (str; required): Stable ID of the registered project. Use the exact ID from list_projects; it selects that project's persistent sandbox.
- cpu (int; optional; default=2): Requested virtual CPU count. Actual availability and quota enforcement are determined by Daytona.
- memory_gib (int; optional; default=4): Requested memory size in GiB. Actual availability and quota enforcement are determined by Daytona.
- disk_gib (int; optional; default=8): Requested disk size in GiB. Actual availability and quota enforcement are determined by Daytona.
- target (str | None; optional; default=None): Daytona target/region selected for a newly created sandbox; existing sandbox placement may be immutable.
- volume_mounts (list[dict[str, str]] | None; optional; default=None): Input value for volume mounts. Follow the declared type and constraints in the input schema.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Operational guidance: use the returned identifiers and status fields to drive the next step. If the tool reports a limitation or failure, explain it accurately and do not claim the requested action succeeded."""
        if not image.strip() or len(image) > 512: raise ValueError("invalid image reference")
        if not _SAFE_NAME.fullmatch(project_id): raise ValueError("invalid project_id")
        for key, value in (("cpu", cpu), ("memory_gib", memory_gib), ("disk_gib", disk_gib)):
            if not 1 <= value <= 1024: raise ValueError(f"{key} must be between 1 and 1024")
        from daytona import CreateSandboxFromImageParams, Resources, VolumeMount
        mounts = []
        for item in volume_mounts or []:
            volume_id, mount_path = item.get("volume_id"), item.get("mount_path")
            if not volume_id or not mount_path or not mount_path.startswith("/"):
                raise ValueError("each volume mount requires volume_id and an absolute mount_path")
            mounts.append(VolumeMount(volume_id=volume_id, mount_path=mount_path,
                                      subpath=item.get("subpath")))
        resolved_target = normalize_daytona_target(target or os.getenv("DAYTONA_TARGET"))
        params = CreateSandboxFromImageParams(image=image, name=project_id,
                                              resources=Resources(cpu=cpu, memory=memory_gib, disk=disk_gib),
                                              target=resolved_target, volumes=mounts or None)
        sandbox = await (await client()).create(params, timeout=120)
        return {"sandbox": sandbox_view(sandbox), "project_id": project_id,
                "project_association": "detached"}

    @mcp.tool
    async def configure_resources(workspace_session: str, cpu: int | None = None,
                                  memory_gib: int | None = None, disk_gib: int | None = None) -> dict[str, Any]:
        """Configure CPU/RAM/disk using Daytona's resize operation.

When to use: Configure CPU/RAM/disk using Daytona's resize operation.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- cpu (int | None; optional; default=None): Requested virtual CPU count. Actual availability and quota enforcement are determined by Daytona.
- memory_gib (int | None; optional; default=None): Requested memory size in GiB. Actual availability and quota enforcement are determined by Daytona.
- disk_gib (int | None; optional; default=None): Requested disk size in GiB. Actual availability and quota enforcement are determined by Daytona.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        return await resize_sandbox_impl(workspace_session, cpu, memory_gib, disk_gib)

    @mcp.tool
    async def configure_gpu(workspace_session: str, gpu: int, gpu_type: str | None = None) -> dict[str, Any]:
        """Request a GPU resize; actual availability is determined by Daytona's response.

When to use: Request a GPU resize; actual availability is determined by Daytona's response.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- gpu (int; required): Requested GPU count. Actual availability and quota enforcement are determined by Daytona.
- gpu_type (str | None; optional; default=None): Optional Daytona GPU type/model selector supported by the account.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        return await resize_sandbox_impl(workspace_session, gpu=gpu, gpu_type=gpu_type)

    @mcp.tool
    async def configure_region(workspace_session: str, target: str) -> dict[str, Any]:
        """Explain region immutability: target is selected at sandbox creation, not mutable in place.

When to use: Explain region immutability: target is selected at sandbox creation, not mutable in place.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- target (str; required): Daytona target/region selected for a newly created sandbox; existing sandbox placement may be immutable.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Capability limitation: the installed SDK does not expose the underlying operation; this tool reports that limitation and must not be described as having completed the action."""
        s = (await opened(workspace_session)).sandbox
        return {"changed": False, "current_target": getattr(s, "target", None),
                "requested_target": target,
                "reason": "The installed SDK has no in-place target/region migration operation."}

    @mcp.tool
    async def computer_get_screen_size(workspace_session: str) -> dict[str, Any]:
        """Get display geometry when Daytona computer-use is available and running.

When to use: Get display geometry when Daytona computer-use is available and running.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        s = (await opened(workspace_session)).sandbox
        status = await s.computer_use.get_status()
        if str(getattr(status, "status", "")).casefold() != "running":
            return {"available": False, "status": _dump(status), "reason": "Computer-use service is not running."}
        info = await s.computer_use.display.get_info()
        return {"available": True, "display": _dump(info)}

    @mcp.tool
    async def computer_screenshot(workspace_session: str) -> ToolResult | dict[str, Any]:
        """Capture a real Daytona desktop screenshot as base64 image data when GUI support is active.

When to use: Capture a real Daytona desktop screenshot as base64 image data when GUI support is active.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.

Returns: ToolResult | dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        s = (await opened(workspace_session)).sandbox
        status = await s.computer_use.get_status()
        if str(getattr(status, "status", "")).casefold() != "running":
            return {"available": False, "reason": "Computer-use service is not running.", "status": _dump(status)}
        from daytona import ScreenshotOptions
        response = await s.computer_use.screenshot.take_compressed(
            ScreenshotOptions(fmt="jpeg", quality=85))
        encoded = getattr(response, "screenshot", None)
        if not encoded:
            return {"available": False, "reason": "Daytona returned no screenshot image data."}
        return ToolResult(content=[ImageContent(data=encoded, mimeType="image/jpeg")],
                          structured_content={"available": True, "mime_type": "image/jpeg"})

    async def computer_ready(workspace_session: str):
        s = (await opened(workspace_session)).sandbox
        status = await s.computer_use.get_status()
        if str(getattr(status, "status", "")).casefold() != "running":
            return None, {"available": False, "reason": "Computer-use service is not running.", "status": _dump(status)}
        info = await s.computer_use.display.get_info()
        return (s, _dump(info)), None

    def dimensions(info: Any) -> tuple[int, int, int, int] | None:
        if isinstance(info, dict) and isinstance(info.get("displays"), list):
            active = next((item for item in info["displays"] if item.get("is_active")),
                          info["displays"][0] if info["displays"] else None)
            info = active
        if not isinstance(info, dict): return None
        width = info.get("width") or info.get("screen_width")
        height = info.get("height") or info.get("screen_height")
        x, y = info.get("x", 0), info.get("y", 0)
        return (int(x), int(y), int(x + width), int(y + height)) if width and height else None

    @mcp.tool
    async def computer_click(workspace_session: str, x: int, y: int,
                             button: str = "left", double: bool = False) -> dict[str, Any]:
        """Click a coordinate on the active Daytona desktop after display bounds validation.

When to use: Click a coordinate on the active Daytona desktop after display bounds validation.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- x (int; required): Horizontal screen coordinate in pixels, measured from the top-left of the Daytona desktop.
- y (int; required): Vertical screen coordinate in pixels, measured from the top-left of the Daytona desktop.
- button (str; optional; default='left'): Mouse button to use for the click.
- double (bool; optional; default=False): When true, perform a double-click instead of a single click.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Desktop control: these actions affect the live graphical desktop. Capture/inspect a screenshot first when coordinates or current UI state are uncertain."""
        pair, err = await computer_ready(workspace_session)
        if err: return err
        s, info = pair; size = dimensions(info)
        if ((size and not (size[0] <= x < size[2] and size[1] <= y < size[3]))
                or (size is None and (x < 0 or y < 0))):
            raise ValueError("click coordinates are outside the reported display")
        result = await s.computer_use.mouse.click(x, y, button=button, double=double)
        return {"clicked": True, "result": _dump(result)}

    @mcp.tool
    async def computer_type(workspace_session: str, text: str) -> dict[str, Any]:
        """Type text using Daytona computer-use keyboard after checking GUI availability.

When to use: Type text using Daytona computer-use keyboard after checking GUI availability.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- text (str; required): Text to type or submit. It is sent to the target terminal, desktop, or conversation as documented by the tool.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Desktop control: these actions affect the live graphical desktop. Capture/inspect a screenshot first when coordinates or current UI state are uncertain."""
        pair, err = await computer_ready(workspace_session)
        if err: return err
        if len(text) > 10000: raise ValueError("text exceeds 10000 characters")
        s, _ = pair; await s.computer_use.keyboard.type(text)
        return {"typed_chars": len(text), "success": True}

    @mcp.tool
    async def computer_keypress(workspace_session: str, key: str,
                                modifiers: list[str] | None = None) -> dict[str, Any]:
        """Press a key or key chord through Daytona computer-use.

When to use: Press a key or key chord through Daytona computer-use.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- key (str; required): Keyboard key name understood by the desktop input API.
- modifiers (list[str] | None; optional; default=None): Optional modifier keys to hold with the keypress, such as Ctrl, Alt, or Shift.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Desktop control: these actions affect the live graphical desktop. Capture/inspect a screenshot first when coordinates or current UI state are uncertain."""
        pair, err = await computer_ready(workspace_session)
        if err: return err
        if not key or len(key) > 100: raise ValueError("key must be 1-100 characters")
        s, _ = pair; await s.computer_use.keyboard.press(key, modifiers=modifiers)
        return {"key": key, "pressed": True}

    @mcp.tool
    async def computer_scroll(workspace_session: str, x: int, y: int,
                              direction: str, amount: int = 1) -> dict[str, Any]:
        """Scroll the active Daytona desktop at a validated screen coordinate.

When to use: Scroll the active Daytona desktop at a validated screen coordinate.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- x (int; required): Horizontal screen coordinate in pixels, measured from the top-left of the Daytona desktop.
- y (int; required): Vertical screen coordinate in pixels, measured from the top-left of the Daytona desktop.
- direction (str; required): Scroll direction supported by the desktop control tool.
- amount (int; optional; default=1): Number of scroll units/steps to perform.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Desktop control: these actions affect the live graphical desktop. Capture/inspect a screenshot first when coordinates or current UI state are uncertain."""
        pair, err = await computer_ready(workspace_session)
        if err: return err
        if direction not in {"up", "down", "left", "right"} or not 1 <= amount <= 100:
            raise ValueError("direction must be up/down/left/right and amount 1-100")
        s, info = pair; size = dimensions(info)
        if ((size and not (size[0] <= x < size[2] and size[1] <= y < size[3]))
                or (size is None and (x < 0 or y < 0))):
            raise ValueError("scroll coordinates are outside the reported display")
        result = await s.computer_use.mouse.scroll(x, y, direction, amount)
        return {"scrolled": bool(result), "direction": direction, "amount": amount}

    async def inspect_project_impl(workspace_session: str) -> dict[str, Any]:
        s = await opened(workspace_session); ws = SandboxWorkspace(s.sandbox, s.path)
        entries = await ws.list_directory()
        names = [str(e.get("name", "")) for e in entries]
        technologies = []
        for marker, label in (("pyproject.toml", "Python"), ("requirements.txt", "Python"),
                              ("package.json", "Node.js"), ("Cargo.toml", "Rust"),
                              ("go.mod", "Go"), ("pom.xml", "Java/Maven"),
                              (".sln", ".NET")):
            if marker in names or any(n.endswith(marker) for n in names): technologies.append(label)
        package = {}
        if "package.json" in names:
            try:
                package = json.loads((await ws.read_file("package.json"))["content"])
            except (ValueError, UnicodeDecodeError):
                package = {}
        scripts = package.get("scripts", {}) if isinstance(package, dict) else {}
        if not isinstance(scripts, dict):
            scripts = {}
        package_manager = None
        for lockfile, manager_name in (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"),
                                       ("package-lock.json", "npm"), ("bun.lockb", "bun"),
                                       ("bun.lock", "bun"), ("uv.lock", "uv"),
                                       ("poetry.lock", "poetry")):
            if lockfile in names:
                package_manager = manager_name
                break
        if package_manager is None:
            package_manager = "npm" if "package.json" in names else "python" if "pyproject.toml" in names else None
        entrypoints = [name for name in ("main.py", "app.py", "manage.py", "server.py", "index.js", "server.js")
                       if name in names]
        suggested_commands = []
        if scripts.get("start"):
            suggested_commands.append(f"{package_manager or 'npm'} run start")
        elif scripts.get("dev"):
            suggested_commands.append(f"{package_manager or 'npm'} run dev")
        if "main.py" in entrypoints:
            suggested_commands.append("python main.py")
        elif "app.py" in entrypoints:
            suggested_commands.append("python app.py")
        pyproject_scripts = {}
        if "pyproject.toml" in names:
            try:
                config = tomllib.loads((await ws.read_file("pyproject.toml"))["content"])
                project = config.get("project", {})
                pyproject_scripts = project.get("scripts", {}) if isinstance(project, dict) else {}
            except (ValueError, UnicodeDecodeError):
                pyproject_scripts = {}
        return {"project_id": s.project_id, "sandbox_id": s.sandbox.id,
                "workspace_path": s.path, "files": entries,
                "technologies": sorted(set(technologies)), "package_manager": package_manager,
                "package_scripts": scripts, "python_entrypoints": pyproject_scripts,
                "entrypoint_files": entrypoints, "suggested_run_commands": suggested_commands,
                "actions": ["listed top-level directory", "read package metadata where present"]}

    @mcp.tool
    async def inspect_project(workspace_session: str) -> dict[str, Any]:
        """Inspect project files, package manager, scripts, and likely run entry points.

When to use: Inspect project files, package manager, scripts, and likely run entry points.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        return await inspect_project_impl(workspace_session)

    @mcp.tool
    async def analyze_project_structure(workspace_session: str, depth: int = 3) -> dict[str, Any]:
        """Return a bounded recursive project tree using Daytona filesystem listing.

When to use: Return a bounded recursive project tree using Daytona filesystem listing.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- depth (int; optional; default=3): Maximum directory-tree recursion depth. Keep it bounded for large repositories.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        if not 1 <= depth <= 10: raise ValueError("depth must be 1-10")
        s = await opened(workspace_session)
        entries = await s.sandbox.fs.list_files(s.path, depth=depth)
        return {"root": s.path, "depth": depth, "entries": [_dump(e) for e in entries]}

    @mcp.tool
    async def setup_project(workspace_session: str, command: str | None = None) -> dict[str, Any]:
        """Inspect package markers and optionally run an explicitly requested setup command.

When to use: Inspect package markers and optionally run an explicitly requested setup command.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- command (str | None; optional; default=None): Explicit shell command to run in the sandbox. Do not assume a package manager or script; inspect the project first when unsure.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        info = await inspect_project_impl(workspace_session)
        if command is None:
            return {"actions": info["actions"], "files_affected": [], "commands_executed": [],
                    "status": "inspected", "warnings": ["No dependencies installed; pass a setup command to authorize it."],
                    "project": info, "suggested_next_steps": ["Review package manager files, then request dependency installation."]}
        result = await run_validation(workspace_session, "setup", command)
        return {"actions": ["started requested setup command"], "files_affected": [],
                "commands_executed": [command], "status": result["status"], "errors": [],
                "warnings": [], "process": result, "suggested_next_steps": ["Collect process output."]}

    @mcp.tool
    async def run_project(workspace_session: str, command: str | None = None,
                          port: int | None = None) -> dict[str, Any]:
        """Inspect the project and start a caller-specified application command.

When to use: Inspect the project and start a caller-specified application command.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- command (str | None; optional; default=None): Explicit shell command to run in the sandbox. Do not assume a package manager or script; inspect the project first when unsure.
- port (int | None; optional; default=None): TCP port used by the application inside the sandbox (not a host-machine port).

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Execution pattern: command startup may return before completion. Save process_id, then poll get_process_status/get_process_output or the matching result tool until a terminal status is reported."""
        info = await inspect_project_impl(workspace_session)
        if not command:
            command = next(iter(info["suggested_run_commands"]), None)
            if command is None:
                return {"actions": ["inspected project"], "files_affected": [], "commands_executed": [],
                        "status": "needs_command", "errors": [], "warnings": [], "project": info,
                        "suggested_next_steps": ["Provide the app start command and optional port."]}
        s = await opened(workspace_session); cwd = s.path
        proc = await terminal.start(workspace_session, s.sandbox, cwd, command, "run project")
        preview = await get_application_preview(workspace_session, port) if port else None
        return {"actions": ["inspected project", "started app command"], "files_affected": [],
                "commands_executed": [command], "execution_status": proc["status"],
                "errors": [], "warnings": [], "process": proc, "preview": preview,
                "suggested_next_steps": ["Poll process output and request preview after the server binds the port."]}

    @mcp.tool
    async def debug_project(workspace_session: str, process_id: str) -> dict[str, Any]:
        """Summarize tracked process status and captured output for debugging.

When to use: Summarize tracked process status and captured output for debugging.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- process_id (str; required): Process identifier returned when the command was started. It is scoped to the current MCP workspace/session.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        result = terminal.result(workspace_session, process_id)
        combined = result["stdout"] + "\n" + result["stderr"]
        errors = [line for line in combined.splitlines() if re.search(r"error|exception|traceback", line, re.IGNORECASE)][-50:]
        return {"actions": ["read tracked process output"], "files_affected": [],
                "commands_executed": [result["command"]], "execution_status": result["status"],
                "errors": errors, "warnings": [], "process": result,
                "suggested_next_steps": ["Use the captured traceback to guide a code review."]}

    @mcp.tool
    async def test_project(workspace_session: str, command: str | None = None,
                           cwd: str = ".") -> dict[str, Any]:
        """Run the test workflow and return a structured execution report.

When to use: Run the test workflow and return a structured execution report.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- command (str | None; optional; default=None): Explicit shell command to run in the sandbox. Do not assume a package manager or script; inspect the project first when unsure.
- cwd (str; optional; default='.'): Working directory for the operation, relative to the project workspace root. Defaults to '.'.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        result = await run_validation(workspace_session, "tests", command, cwd)
        return {"actions": ["started test run"], "files_affected": [],
                "commands_executed": [result["command"]], "execution_status": result["status"],
                "errors": [], "warnings": [], "process": result,
                "suggested_next_steps": ["Use get_test_results once the process exits."]}

    @mcp.tool
    async def review_changes(workspace_session: str) -> dict[str, Any]:
        """Review working tree status using Daytona Git; reports changed paths only.

When to use: Review working tree status using Daytona Git; reports changed paths only.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked."""
        s = await opened(workspace_session)
        status = await s.sandbox.git.status(s.path)
        changes = [_dump(x) for x in getattr(status, "file_status", [])]
        return {"actions": ["read git status"], "files_affected": changes,
                "commands_executed": [], "execution_status": "completed", "errors": [],
                "warnings": [], "suggested_next_steps": ["Review diffs before committing or pushing."]}

    @mcp.tool
    async def deploy_preview(workspace_session: str, command: str, port: int) -> dict[str, Any]:
        """Start the requested preview server and return status; call again after it binds to get URL.

When to use: Start the requested preview server and return status; call again after it binds to get URL.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- command (str; required): Explicit shell command to run in the sandbox. Do not assume a package manager or script; inspect the project first when unsure.
- port (int; required): TCP port used by the application inside the sandbox (not a host-machine port).

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Execution pattern: command startup may return before completion. Save process_id, then poll get_process_status/get_process_output or the matching result tool until a terminal status is reported."""
        s = await opened(workspace_session)
        process = await terminal.start(workspace_session, s.sandbox, s.path, command, "deploy preview")
        preview = await get_application_preview(workspace_session, port)
        return {"actions": ["started preview command", "checked requested port"],
                "files_affected": [], "commands_executed": [command],
                "execution_status": process["status"], "errors": [], "warnings": [],
                "process": process, "preview": preview,
                "suggested_next_steps": ["Retry preview retrieval after the server starts if port is not listening yet."]}

    @mcp.tool
    async def cleanup_project(workspace_session: str, action: str,
                              confirm_sandbox_id: str | None = None) -> dict[str, Any]:
        """Stop or delete project sandbox; deletion requires exact sandbox ID confirmation.

When to use: Stop or delete project sandbox; deletion requires exact sandbox ID confirmation.

Arguments:
- workspace_session (str; required): Session token returned by open_project. Required for all operations scoped to an opened project; reuse it unchanged.
- action (str; required): Requested cleanup/control action. Use only the explicitly supported action values.
- confirm_sandbox_id (str | None; optional; default=None): Safety confirmation: must exactly equal the target sandbox ID returned by the server. Do not guess or omit it.

Returns: dict[str, Any]. The result is the operation's structured outcome; inspect returned status, identifiers, paths, URLs, and error details rather than assuming success.

Important behavior:
- Session scope: workspace_session must come from open_project and must be reused exactly. It is an opaque bearer capability, stored in PostgreSQL as a SHA-256 token hash and valid for 7 days; keep it private and call open_project again if it expires or is revoked.
- Safety: deletion is destructive and may permanently remove sandbox data. Stop is reversible; delete only when explicitly requested and after matching the exact sandbox ID."""
        s = await opened(workspace_session)
        if action == "stop":
            await s.sandbox.stop(timeout=60)
            return {"actions": ["stopped sandbox"], "status": "stopped", "files_affected": [],
                    "commands_executed": [], "errors": [], "warnings": [], "preview_url": None}
        if action == "delete":
            result = await delete_sandbox_impl(workspace_session, confirm_sandbox_id or "")
            return {"actions": ["deleted sandbox"], "status": "deleted", "files_affected": [],
                    "commands_executed": [], "errors": [], "warnings": [], "preview_url": None, **result}
        raise ValueError("action must be stop or delete")

    def has_active_pty_sessions(workspace_sessions: set[str]) -> bool:
        idle_window = manager.idle_timeout_minutes * 60
        if idle_window <= 0:
            return False
        current_time = time.time()
        return any(
            record.workspace_session in workspace_sessions
            and record.status not in _PTY_TERMINAL_STATES
            and current_time - record.last_activity_at < idle_window
            for record in state.ptys.values()
        )

    async def shutdown() -> None:
        await terminal.close()
        for record in list(state.ptys.values()):
            if record.reader:
                record.reader.cancel()
                await asyncio.gather(record.reader, return_exceptions=True)
            try:
                await record.handle.kill()
            except Exception:  # noqa: BLE001 - shutdown continues if provider cleanup is unavailable
                logger.debug("Could not kill PTY %s during shutdown", record.session_id)
            try:
                await record.handle.disconnect()
            except Exception:  # noqa: BLE001 - shutdown continues if provider cleanup is unavailable
                logger.debug("Could not disconnect PTY %s during shutdown", record.session_id)
        for lsp in list(state.lsps.values()):
            try:
                await lsp.stop()
            except Exception:  # noqa: BLE001 - shutdown continues if provider cleanup is unavailable
                logger.debug("Could not stop LSP session during shutdown")
        state.ptys.clear()
        state.lsps.clear()

    return shutdown, has_active_pty_sessions
