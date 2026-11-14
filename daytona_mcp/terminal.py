from __future__ import annotations

import asyncio
import hashlib
import shlex
import time
import uuid
from dataclasses import dataclass, field
from typing import Any


def git_identity_config_command(identity: tuple[str, str]) -> str:
    """Persist the configured identity as this project's sandbox Git default."""
    name, email = identity
    if any("\n" in value or "\r" in value for value in identity):
        raise ValueError("Git author name and email must each be a single line.")
    return (
        f"git config --global user.name {shlex.quote(name)} && "
        f"git config --global user.email {shlex.quote(email)}"
    )


def git_identity_environment_prefix(identity: tuple[str, str] | None) -> str:
    """Set author and committer identity for Git commits started in the terminal."""
    if identity is None:
        return ""
    name, email = identity
    if any("\n" in value or "\r" in value for value in identity):
        raise ValueError("Git author name and email must each be a single line.")
    exports = (
        ("GIT_AUTHOR_NAME", name),
        ("GIT_AUTHOR_EMAIL", email),
        ("GIT_COMMITTER_NAME", name),
        ("GIT_COMMITTER_EMAIL", email),
    )
    return "; ".join(f"export {key}={shlex.quote(value)}" for key, value in exports) + "; "


@dataclass
class CommandRecord:
    process_id: str
    daytona_command_id: str
    command: str
    cwd: str
    label: str
    started_at: float = field(default_factory=time.time)
    status: str = "running"
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    stdout_bytes_total: int = 0
    stderr_bytes_total: int = 0
    error: str | None = None


@dataclass
class TerminalSession:
    session_id: str


class DaytonaTerminal:
    """Manage Daytona terminal sessions with PostgreSQL-backed cross-worker state."""

    def __init__(self, store: Any, max_output_chars: int = 1_000_000):
        self.store = store
        self.max_output_chars = max_output_chars
        self._session_locks: dict[str, asyncio.Lock] = {}
        self._tasks: set[asyncio.Task] = set()

    @staticmethod
    def _session_id(workspace_session: str) -> str:
        digest = hashlib.sha256(workspace_session.encode("utf-8")).hexdigest()
        return f"mcp-{digest[:32]}"

    @staticmethod
    def _already_exists(exc: Exception) -> bool:
        message = str(exc).lower()
        return any(marker in message for marker in ("already exists", "already created", "409", "conflict"))

    async def ensure_session(
        self, workspace_session: str, sandbox: Any, project_id: str,
    ) -> TerminalSession:
        lock = self._session_locks.setdefault(workspace_session, asyncio.Lock())
        async with lock:
            existing = self.store.get_terminal_session(workspace_session)
            session_id = existing["session_id"] if existing else self._session_id(workspace_session)
            if existing and existing["sandbox_id"] != sandbox.id:
                raise ValueError("The terminal session belongs to a different Daytona sandbox.")

            # A deterministic Daytona session ID lets every MCP worker address the
            # same remote shell session. Re-creating an existing ID is treated as
            # idempotent; this also repairs sessions lost during sandbox restarts.
            try:
                await sandbox.process.create_session(session_id)
            except Exception as exc:
                if not self._already_exists(exc):
                    raise

            self.store.create_terminal_session(
                workspace_session, project_id, sandbox.id, session_id,
            )
            return TerminalSession(session_id)

    async def start(
        self, workspace_session: str, sandbox: Any, cwd: str,
        command: str, label: str | None = None, project_id: str | None = None,
        git_identity: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        if not command.strip() or len(command) > 32_768:
            raise ValueError("command must contain 1 to 32768 characters")
        if not project_id:
            saved = self.store.get_workspace_session(workspace_session)
            if not saved:
                raise ValueError("Invalid or expired workspace_session.")
            project_id = saved["project_id"]

        terminal = await self.ensure_session(workspace_session, sandbox, project_id)
        from daytona import SessionExecuteRequest

        identity_prefix = git_identity_environment_prefix(git_identity)
        wrapped = f"{identity_prefix}cd {shlex.quote(cwd)} && {command}"
        response = await sandbox.process.execute_session_command(
            terminal.session_id,
            SessionExecuteRequest(command=wrapped, run_async=True, suppress_input_echo=True),
        )
        process_id = uuid.uuid4().hex
        record = CommandRecord(
            process_id=process_id,
            daytona_command_id=response.cmd_id,
            command=command,
            cwd=cwd,
            label=(label or command.splitlines()[0][:80]).strip()[:80],
        )
        record.stdout = (getattr(response, "stdout", None) or "")[-self.max_output_chars:]
        record.stderr = (getattr(response, "stderr", None) or "")[-self.max_output_chars:]
        record.stdout_bytes_total = len(record.stdout.encode("utf-8"))
        record.stderr_bytes_total = len(record.stderr.encode("utf-8"))
        if response.exit_code is not None:
            record.exit_code = response.exit_code
            record.status = "completed" if response.exit_code == 0 else "failed"

        self.store.create_terminal_command(workspace_session, self._record_data(record))
        if record.status == "running":
            self._spawn(self._watch_status(workspace_session, sandbox, terminal, record))
        else:
            await self._refresh_logs(workspace_session, sandbox, terminal, record)
        return self._view(record)

    def _spawn(self, coroutine) -> None:
        task = asyncio.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def close(self) -> None:
        """Cancel local watchers without terminating commands in Daytona."""
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()

    async def _watch_status(
        self, workspace_session: str, sandbox: Any,
        terminal: TerminalSession, record: CommandRecord,
    ) -> None:
        while record.status in {"running", "stopping"}:
            try:
                command = await sandbox.process.get_session_command(
                    terminal.session_id, record.daytona_command_id,
                )
                if command.exit_code is not None:
                    record.exit_code = command.exit_code
                    record.status = "terminated" if record.status == "stopping" else (
                        "completed" if command.exit_code == 0 else "failed"
                    )
                    self.store.update_terminal_command(
                        workspace_session, record.process_id,
                        status=record.status, exit_code=record.exit_code, error=None,
                    )
                    return
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - retry provider status errors
                record.error = f"Could not refresh command status ({type(exc).__name__}); retrying."
                self.store.update_terminal_command(
                    workspace_session, record.process_id, error=record.error,
                )
            await asyncio.sleep(1.0)

    def _session(self, workspace_session: str) -> TerminalSession:
        saved = self.store.get_terminal_session(workspace_session)
        if saved is None:
            raise ValueError("No terminal session exists. Call open_terminal_session first.")
        return TerminalSession(saved["session_id"])

    def _command(self, workspace_session: str, process_id: str) -> CommandRecord:
        saved = self.store.get_terminal_command(workspace_session, process_id)
        if saved is None:
            raise ValueError("Unknown or inaccessible process_id.")
        return self._from_row(saved)

    @staticmethod
    def _from_row(row: dict[str, Any]) -> CommandRecord:
        return CommandRecord(
            process_id=row["process_id"],
            daytona_command_id=row["daytona_command_id"],
            command=row["command"],
            cwd=row["cwd"],
            label=row["label"],
            started_at=float(row["started_at"]),
            status=row["status"],
            exit_code=row["exit_code"],
            stdout=row.get("stdout") or "",
            stderr=row.get("stderr") or "",
            stdout_bytes_total=int(row.get("stdout_bytes_total") or 0),
            stderr_bytes_total=int(row.get("stderr_bytes_total") or 0),
            error=row.get("error"),
        )

    @staticmethod
    def _record_data(record: CommandRecord) -> dict[str, Any]:
        return {
            "process_id": record.process_id,
            "daytona_command_id": record.daytona_command_id,
            "command": record.command,
            "cwd": record.cwd,
            "label": record.label,
            "started_at": record.started_at,
            "status": record.status,
            "exit_code": record.exit_code,
            # Keep terminal output in Daytona rather than persisting potentially
            # sensitive stdout/stderr in the application database.
            "error": record.error,
        }

    async def _refresh_status(
        self, workspace_session: str, sandbox: Any,
        terminal: TerminalSession, record: CommandRecord,
    ) -> None:
        try:
            command = await sandbox.process.get_session_command(
                terminal.session_id, record.daytona_command_id,
            )
            if command.exit_code is not None:
                record.exit_code = command.exit_code
                record.status = "terminated" if record.status == "stopping" else (
                    "completed" if command.exit_code == 0 else "failed"
                )
                record.error = None
                self.store.update_terminal_command(
                    workspace_session, record.process_id,
                    status=record.status, exit_code=record.exit_code, error=None,
                )
        except Exception as exc:  # noqa: BLE001 - preserve last known state on provider errors
            record.error = f"Could not refresh command status ({type(exc).__name__})."
            self.store.update_terminal_command(
                workspace_session, record.process_id, error=record.error,
            )

    async def _refresh_logs(
        self, workspace_session: str, sandbox: Any,
        terminal: TerminalSession, record: CommandRecord,
    ) -> None:
        logs = await sandbox.process.get_session_command_logs(
            terminal.session_id, record.daytona_command_id,
        )
        full_stdout = getattr(logs, "stdout", None) or ""
        full_stderr = getattr(logs, "stderr", None) or ""
        record.stdout = full_stdout[-self.max_output_chars:]
        record.stderr = full_stderr[-self.max_output_chars:]
        record.stdout_bytes_total = len(full_stdout.encode("utf-8"))
        record.stderr_bytes_total = len(full_stderr.encode("utf-8"))
        # Output is fetched from Daytona on demand and intentionally not
        # persisted in PostgreSQL because it may contain secrets.

    async def list_commands(self, workspace_session: str, sandbox: Any) -> dict[str, Any]:
        terminal = self._session(workspace_session)
        rows = self.store.list_terminal_commands(workspace_session)
        processes = []
        for row in rows:
            record = self._from_row(row)
            if record.status in {"running", "stopping"}:
                await self._refresh_status(workspace_session, sandbox, terminal, record)
            processes.append(self._view(record))
        return {"processes": processes}

    def has_active_commands(self, project_id: str) -> bool:
        """Read durable process state so any worker can protect active sandboxes."""
        return self.store.has_active_terminal_commands(project_id)

    async def read_output(
        self, workspace_session: str, process_id: str, sandbox: Any,
        stdout_offset: int = 0, stderr_offset: int = 0, max_bytes: int = 65536,
    ) -> dict[str, Any]:
        if stdout_offset < 0 or stderr_offset < 0:
            raise ValueError("Output offsets cannot be negative.")
        if max_bytes < 1 or max_bytes > 65536:
            raise ValueError("max_bytes must be between 1 and 65536.")
        terminal = self._session(workspace_session)
        record = self._command(workspace_session, process_id)
        await self._refresh_status(workspace_session, sandbox, terminal, record)
        await self._refresh_logs(workspace_session, sandbox, terminal, record)
        stdout = self._slice(record.stdout, stdout_offset, max_bytes, record.stdout_bytes_total)
        stderr = self._slice(record.stderr, stderr_offset, max_bytes, record.stderr_bytes_total)
        return {"status": record.status, "stdout": stdout, "stderr": stderr, "error": record.error}

    async def status(self, workspace_session: str, process_id: str, sandbox: Any) -> dict[str, Any]:
        terminal = self._session(workspace_session)
        record = self._command(workspace_session, process_id)
        await self._refresh_status(workspace_session, sandbox, terminal, record)
        return self._view(record)

    async def result(
        self, workspace_session: str, process_id: str, sandbox: Any,
        tail_chars: int = 65536,
    ) -> dict[str, Any]:
        if tail_chars < 1 or tail_chars > 65536:
            raise ValueError("tail_chars must be between 1 and 65536")
        terminal = self._session(workspace_session)
        record = self._command(workspace_session, process_id)
        await self._refresh_status(workspace_session, sandbox, terminal, record)
        await self._refresh_logs(workspace_session, sandbox, terminal, record)
        return {
            **self._view(record),
            "stdout": record.stdout[-tail_chars:],
            "stderr": record.stderr[-tail_chars:],
        }

    async def stop(self, workspace_session: str, process_id: str, sandbox: Any) -> dict[str, Any]:
        terminal = self._session(workspace_session)
        item = self._command(workspace_session, process_id)
        if item.status not in {"running", "stopping"}:
            return self._view(item)
        await sandbox.process.send_session_command_input(
            terminal.session_id, item.daytona_command_id, "\u0003",
        )
        item.status = "stopping"
        self.store.update_terminal_command(workspace_session, process_id, status="stopping")
        return self._view(item)

    @staticmethod
    def _slice(value: str, offset: int, max_bytes: int, total_bytes: int) -> dict[str, Any]:
        raw = value.encode("utf-8")
        base = max(0, total_bytes - len(raw))
        requested = max(offset, base)
        local_start = min(requested - base, len(raw))
        local_end = min(local_start + max_bytes, len(raw))
        payload = raw[local_start:local_end]
        return {
            "text": payload.decode("utf-8", errors="replace"),
            "offset": requested,
            "next_offset": base + local_end,
            "total_bytes": total_bytes,
            "truncated_before_offset": offset < base,
        }

    @staticmethod
    def _view(item: CommandRecord) -> dict[str, Any]:
        return {
            "process_id": item.process_id,
            "command": item.command,
            "cwd": item.cwd,
            "label": item.label,
            "status": item.status,
            "exit_code": item.exit_code,
            "started_at": item.started_at,
            "duration_seconds": max(0, time.time() - item.started_at),
            "stdout_total_bytes": item.stdout_bytes_total,
            "stderr_total_bytes": item.stderr_bytes_total,
            "error": item.error,
        }
