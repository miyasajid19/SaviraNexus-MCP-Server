from __future__ import annotations

import asyncio
import shlex
import time
import uuid
from dataclasses import dataclass, field
from typing import Any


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
    commands: dict[str, CommandRecord] = field(default_factory=dict)


class DaytonaTerminal:
    """Manage long-lived command sessions and output within Daytona sandboxes."""

    def __init__(self, max_output_chars: int = 1_000_000):
        self.max_output_chars = max_output_chars
        self.sessions: dict[str, TerminalSession] = {}
        self._session_locks: dict[str, asyncio.Lock] = {}
        self._tasks: set[asyncio.Task] = set()

    async def ensure_session(self, workspace_session: str, sandbox: Any) -> TerminalSession:
        existing = self.sessions.get(workspace_session)
        if existing:
            return existing
        lock = self._session_locks.setdefault(workspace_session, asyncio.Lock())
        async with lock:
            existing = self.sessions.get(workspace_session)
            if existing:
                return existing
            session_id = f"mcp-{uuid.uuid4().hex}"
            await sandbox.process.create_session(session_id)
            terminal = TerminalSession(session_id)
            self.sessions[workspace_session] = terminal
            return terminal

    async def start(self, workspace_session: str, sandbox: Any, cwd: str,
                    command: str, label: str | None = None) -> dict[str, Any]:
        if not command.strip() or len(command) > 32_768:
            raise ValueError("command must contain 1 to 32768 characters")
        terminal = await self.ensure_session(workspace_session, sandbox)
        from daytona import SessionExecuteRequest

        wrapped = f"cd {shlex.quote(cwd)} && {command}"
        response = await sandbox.process.execute_session_command(
            terminal.session_id,
            SessionExecuteRequest(command=wrapped, run_async=True, suppress_input_echo=True),
        )
        process_id = uuid.uuid4().hex
        record = CommandRecord(process_id, response.cmd_id, command, cwd,
                               (label or command.splitlines()[0][:80]).strip()[:80])
        record.stdout = (getattr(response, "stdout", None) or "")[:self.max_output_chars]
        record.stderr = (getattr(response, "stderr", None) or "")[:self.max_output_chars]
        record.stdout_bytes_total = len(record.stdout.encode("utf-8"))
        record.stderr_bytes_total = len(record.stderr.encode("utf-8"))
        if response.exit_code is not None:
            record.exit_code = response.exit_code
            record.status = "completed" if response.exit_code == 0 else "failed"
        terminal.commands[process_id] = record
        if record.status == "running":
            self._spawn(self._follow_logs(sandbox, terminal, record))
            self._spawn(self._watch_status(sandbox, terminal, record))
        else:
            # Fast commands may finish before execute_session_command returns.
            # Fetch their final log record explicitly so the panel does not show
            # only an empty/partial async response for a completed command.
            try:
                logs = await sandbox.process.get_session_command_logs(
                    terminal.session_id, record.daytona_command_id,
                )
                full_stdout = getattr(logs, "stdout", None) or ""
                full_stderr = getattr(logs, "stderr", None) or ""
                record.stdout = full_stdout[-self.max_output_chars:]
                record.stderr = full_stderr[-self.max_output_chars:]
                record.stdout_bytes_total = len(full_stdout.encode("utf-8"))
                record.stderr_bytes_total = len(full_stderr.encode("utf-8"))
            except Exception as exc:  # noqa: BLE001 - SDK transport errors are reported through command state
                record.error = f"Could not fetch final command output ({type(exc).__name__})."
        return self._view(record)

    def _spawn(self, coroutine) -> None:
        task = asyncio.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def close(self) -> None:
        """Cancel output/status watchers without terminating sandbox commands."""
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()

    async def _follow_logs(self, sandbox: Any, terminal: TerminalSession, record: CommandRecord) -> None:
        def add_stdout(chunk: str) -> None:
            record.stdout_bytes_total += len(chunk.encode("utf-8"))
            record.stdout = (record.stdout + chunk)[-self.max_output_chars:]

        def add_stderr(chunk: str) -> None:
            record.stderr_bytes_total += len(chunk.encode("utf-8"))
            record.stderr = (record.stderr + chunk)[-self.max_output_chars:]

        try:
            await sandbox.process.get_session_command_logs_async(
                terminal.session_id, record.daytona_command_id, add_stdout, add_stderr,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - SDK transport errors are reported through command state
            record.error = f"Output stream interrupted ({type(exc).__name__}); status polling continues."

    async def _watch_status(self, sandbox: Any, terminal: TerminalSession, record: CommandRecord) -> None:
        while record.status in {"running", "stopping"}:
            try:
                command = await sandbox.process.get_session_command(
                    terminal.session_id, record.daytona_command_id,
                )
                if command.exit_code is not None:
                    record.exit_code = command.exit_code
                    record.status = "terminated" if record.status == "stopping" else (
                        "completed" if command.exit_code == 0 else "failed")
                    return
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - SDK transport errors are reported through command state
                record.error = f"Could not refresh command status ({type(exc).__name__}); retrying."
            await asyncio.sleep(1.0)

    def list_commands(self, workspace_session: str) -> dict[str, Any]:
        terminal = self._session(workspace_session)
        return {"processes": [self._view(item) for item in sorted(
            terminal.commands.values(), key=lambda item: item.started_at, reverse=True)]}

    def has_active_commands(self, workspace_sessions: set[str]) -> bool:
        """Return whether any tracked command is still running in these workspaces."""
        for workspace_session in workspace_sessions:
            terminal = self.sessions.get(workspace_session)
            if terminal and any(
                item.status in {"running", "stopping"}
                for item in terminal.commands.values()
            ):
                return True
        return False

    def read_output(self, workspace_session: str, process_id: str,
                    stdout_offset: int = 0, stderr_offset: int = 0,
                    max_bytes: int = 65536) -> dict[str, Any]:
        if max_bytes < 1 or max_bytes > 65536:
            raise ValueError("max_bytes must be between 1 and 65536")
        record = self._command(workspace_session, process_id)
        stdout = self._slice(record.stdout, stdout_offset, max_bytes, record.stdout_bytes_total)
        stderr = self._slice(record.stderr, stderr_offset, max_bytes, record.stderr_bytes_total)
        return {"status": record.status, "stdout": stdout, "stderr": stderr,
                "error": record.error}

    def status(self, workspace_session: str, process_id: str) -> dict[str, Any]:
        return self._view(self._command(workspace_session, process_id))

    def result(self, workspace_session: str, process_id: str, tail_chars: int = 65536) -> dict[str, Any]:
        if tail_chars < 1 or tail_chars > 65536:
            raise ValueError("tail_chars must be between 1 and 65536")
        item = self._command(workspace_session, process_id)
        return {**self._view(item), "stdout": item.stdout[-tail_chars:], "stderr": item.stderr[-tail_chars:]}

    async def stop(self, workspace_session: str, process_id: str, sandbox: Any) -> dict[str, Any]:
        terminal = self._session(workspace_session)
        item = self._command(workspace_session, process_id)
        if item.status != "running":
            return self._view(item)
        await sandbox.process.send_session_command_input(
            terminal.session_id, item.daytona_command_id, "\u0003",
        )
        item.status = "stopping"
        return self._view(item)

    def _session(self, workspace_session: str) -> TerminalSession:
        terminal = self.sessions.get(workspace_session)
        if terminal is None:
            raise ValueError("No terminal session exists. Call open_terminal_session first.")
        return terminal

    def _command(self, workspace_session: str, process_id: str) -> CommandRecord:
        item = self._session(workspace_session).commands.get(process_id)
        if item is None:
            raise ValueError("Unknown or inaccessible process_id.")
        return item

    @staticmethod
    def _slice(value: str, offset: int, max_bytes: int, total_bytes: int) -> dict[str, Any]:
        raw = value.encode("utf-8")
        base = max(0, total_bytes - len(raw))
        requested = max(offset, base)
        local_start = min(requested - base, len(raw))
        local_end = min(local_start + max_bytes, len(raw))
        payload = raw[local_start:local_end]
        return {"text": payload.decode("utf-8", errors="replace"), "offset": requested,
                "next_offset": base + local_end, "total_bytes": total_bytes,
                "truncated_before_offset": offset < base}

    @staticmethod
    def _view(item: CommandRecord) -> dict[str, Any]:
        return {"process_id": item.process_id, "command": item.command, "cwd": item.cwd,
                "label": item.label, "status": item.status, "exit_code": item.exit_code,
                "started_at": item.started_at, "duration_seconds": max(0, time.time() - item.started_at),
                "stdout_total_bytes": item.stdout_bytes_total,
                "stderr_total_bytes": item.stderr_bytes_total, "error": item.error}

