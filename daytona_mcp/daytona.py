from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import time
from collections.abc import Callable
from typing import Any, Protocol
from urllib.parse import urlsplit

from .store import ProjectStore

logger = logging.getLogger(__name__)


def normalize_daytona_target(value: str | None) -> str | None:
    """Normalize the optional Daytona target/region environment value."""
    if value is None or not value.strip():
        return None
    normalized = value.strip()
    if normalized[0] in {"'", '"'} or normalized[-1] in {"'", '"'}:
        if len(normalized) < 2 or normalized[0] != normalized[-1] or normalized[0] not in {"'", '"'}:
            raise ValueError("DAYTONA_TARGET has unmatched surrounding quotes; set it as DAYTONA_TARGET=us.")
        normalized = normalized[1:-1].strip()
    if not normalized or any(char.isspace() for char in normalized):
        raise ValueError("DAYTONA_TARGET must be a non-empty region/target name without whitespace.")
    return normalized


def normalize_daytona_api_url(value: str | None) -> str | None:
    """Normalize accidentally quoted deployment values and validate the API URL."""
    if value is None or not value.strip():
        return None
    normalized = value.strip()
    if normalized[0] in {"'", '"'} or normalized[-1] in {"'", '"'}:
        if len(normalized) < 2 or normalized[0] != normalized[-1] or normalized[0] not in {"'", '"'}:
            raise ValueError("DAYTONA_API_URL has unmatched surrounding quotes; set it as https://app.daytona.io/api without quotes.")
        normalized = normalized[1:-1].strip()
    parsed = urlsplit(normalized)
    if (parsed.scheme not in {"http", "https"} or not parsed.netloc
            or parsed.username or parsed.password or any(char.isspace() for char in normalized)):
        raise ValueError("DAYTONA_API_URL must be a valid HTTP(S) URL without embedded credentials or whitespace.")
    return normalized.rstrip("/")


def sandbox_state_name(sandbox: Any, default: str = "unknown") -> str:
    """Return a stable state name for SDK enums and plain-string test doubles."""
    raw = getattr(sandbox, "state", None)
    if raw is None:
        return default
    value = getattr(raw, "value", None) or getattr(raw, "name", None) or str(raw)
    return str(value).rsplit(".", 1)[-1].casefold()


class DaytonaClient(Protocol):
    async def get(self, sandbox_id: str) -> Any: ...
    async def create(self) -> Any: ...


class DaytonaManager:
    """Keeps one persistent Daytona sandbox association per project."""

    def __init__(
        self,
        store: ProjectStore,
        client: DaytonaClient | None = None,
        *,
        idle_timeout_minutes: int | None = None,
        idle_check_interval_seconds: int | None = None,
        max_running_sandboxes: int | None = None,
    ):
        self.store = store
        self._client = client
        self._project_locks: dict[str, asyncio.Lock] = {}
        self._stopping_projects: set[str] = set()
        self._auto_stopped_projects: set[str] = set()
        self._capacity_lock = asyncio.Lock()

        raw_capacity = os.getenv("DAYTONA_MAX_RUNNING_SANDBOXES", "5")
        try:
            configured_capacity = int(raw_capacity) if max_running_sandboxes is None else max_running_sandboxes
        except (TypeError, ValueError) as exc:
            raise ValueError("DAYTONA_MAX_RUNNING_SANDBOXES must be a positive integer.") from exc
        if isinstance(configured_capacity, bool) or configured_capacity < 1:
            raise ValueError("DAYTONA_MAX_RUNNING_SANDBOXES must be a positive integer.")
        self.max_running_sandboxes = configured_capacity

        raw_timeout = os.getenv("DAYTONA_IDLE_TIMEOUT_MINUTES", "15")
        try:
            configured_timeout = int(raw_timeout) if idle_timeout_minutes is None else idle_timeout_minutes
        except (TypeError, ValueError) as exc:
            raise ValueError("DAYTONA_IDLE_TIMEOUT_MINUTES must be an integer from 0 to 1440.") from exc
        if isinstance(configured_timeout, bool) or not 0 <= configured_timeout <= 1440:
            raise ValueError("DAYTONA_IDLE_TIMEOUT_MINUTES must be between 0 and 1440.")
        self.idle_timeout_minutes = configured_timeout

        raw_interval = os.getenv("DAYTONA_IDLE_CHECK_INTERVAL_SECONDS", "30")
        try:
            configured_interval = int(raw_interval) if idle_check_interval_seconds is None else idle_check_interval_seconds
        except (TypeError, ValueError) as exc:
            raise ValueError("DAYTONA_IDLE_CHECK_INTERVAL_SECONDS must be an integer from 5 to 300.") from exc
        if isinstance(configured_interval, bool) or not 5 <= configured_interval <= 300:
            raise ValueError("DAYTONA_IDLE_CHECK_INTERVAL_SECONDS must be between 5 and 300.")
        self.idle_check_interval_seconds = configured_interval

    def touch_project(self, project_id: str) -> None:
        self.store.touch_project(project_id)

    def is_project_stopping(self, project_id: str) -> bool:
        return project_id in self._stopping_projects

    def is_auto_stopped(self, project_id: str) -> bool:
        return project_id in self._auto_stopped_projects

    def apply_idle_policy(self) -> None:
        """Apply the service-wide environment setting to existing project records."""
        enabled = self.idle_timeout_minutes > 0
        for project in self.store.list_projects():
            self.store.set_idle_policy(
                project["project_id"],
                self.idle_timeout_minutes,
                auto_shutdown=enabled,
            )

    async def stop_idle_sandboxes_once(
        self,
        is_busy: Callable[[str], bool] | None = None,
        *,
        now: float | None = None,
    ) -> list[str]:
        """Stop sandboxes past their idle deadline, preserving their Daytona filesystem."""
        if self.idle_timeout_minutes == 0:
            return []

        current_time = time.time() if now is None else now
        stopped: list[str] = []
        for item in self.store.list_projects():
            project_id = item["project_id"]
            sandbox_id = item.get("sandbox_id")
            if project_id in self._auto_stopped_projects:
                continue
            if not sandbox_id or not bool(item.get("auto_shutdown", 1)):
                continue
            timeout = int(item.get("idle_timeout_minutes") or 0)
            if timeout <= 0:
                continue
            last_activity = float(item.get("last_activity_at") or current_time)
            if current_time - last_activity < timeout * 60:
                continue

            lock = self._project_locks.setdefault(project_id, asyncio.Lock())
            if lock.locked():
                continue
            async with lock:
                project = self.store.get_project(project_id)
                if not project or not project.get("sandbox_id") or not bool(project.get("auto_shutdown", 1)):
                    continue
                last_activity = float(project.get("last_activity_at") or current_time)
                if current_time - last_activity < timeout * 60:
                    continue

                self._stopping_projects.add(project_id)
                try:
                    if is_busy and is_busy(project_id):
                        continue
                    # Re-read after the busy check so a recent tool call wins over shutdown.
                    project = self.store.get_project(project_id)
                    if not project or not project.get("sandbox_id"):
                        continue
                    last_activity = float(project.get("last_activity_at") or current_time)
                    if current_time - last_activity < timeout * 60:
                        continue

                    sandbox = await (await self.client()).get(project["sandbox_id"])
                    state = sandbox_state_name(sandbox)
                    if state in {"stopped", "paused"}:
                        self.store.update_sandbox_state(project_id, state, touch_activity=False)
                        if state == "stopped":
                            self._auto_stopped_projects.add(project_id)
                        continue

                    await sandbox.stop()
                    self.store.update_sandbox_state(project_id, "stopped", touch_activity=False)
                    self._auto_stopped_projects.add(project_id)
                    stopped.append(project_id)
                    logger.info(
                        "Stopped idle Daytona sandbox %s for project %s after %s minutes.",
                        sandbox_id,
                        project_id,
                        timeout,
                    )
                except Exception:
                    logger.exception("Could not auto-stop idle Daytona sandbox for project %s.", project_id)
                finally:
                    self._stopping_projects.discard(project_id)
        return stopped

    async def monitor_idle_sandboxes(
        self, is_busy: Callable[[str], bool] | None = None
    ) -> None:
        """Background loop for configurable idle sandbox shutdown."""
        if self.idle_timeout_minutes == 0:
            logger.info("Daytona idle auto-stop is disabled (DAYTONA_IDLE_TIMEOUT_MINUTES=0).")
            return
        while True:
            await asyncio.sleep(self.idle_check_interval_seconds)
            try:
                await self.stop_idle_sandboxes_once(is_busy)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Daytona idle sandbox monitor iteration failed.")

    async def client(self) -> DaytonaClient:
        if self._client is None:
            try:
                from daytona import AsyncDaytona, DaytonaConfig
            except ImportError as exc:
                raise RuntimeError("Install Daytona support with `uv sync --extra daytona`.") from exc
            # Keep one async SDK client alive for this server process; `close()` is
            # called from the service shutdown hook.
            api_url = normalize_daytona_api_url(os.getenv("DAYTONA_API_URL"))
            target = normalize_daytona_target(os.getenv("DAYTONA_TARGET"))
            # Pass the target explicitly instead of relying on SDK environment
            # discovery. This keeps project-associated sandbox creation aligned
            # with the target used by direct sandbox creation.
            config_values = {key: value for key, value in {"api_url": api_url, "target": target}.items()
                             if value is not None}
            self._client = AsyncDaytona(DaytonaConfig(**config_values)) if config_values else AsyncDaytona()
        return self._client

    async def get_project_sandbox(self, project_id: str, *, create: bool = True) -> tuple[Any, str]:
        lock = self._project_locks.setdefault(project_id, asyncio.Lock())
        async with lock:
            return await self._get_project_sandbox(project_id, create=create)

    async def _get_project_sandbox(self, project_id: str, *, create: bool) -> tuple[Any, str]:
        project = self.store.get_project(project_id)
        if project is None:
            raise KeyError(f"Unknown project_id: {project_id}")
        self.store.touch_project(project_id)
        client = await self.client()
        if project["sandbox_id"]:
            try:
                sandbox = await client.get(project["sandbox_id"])
            except Exception as exc:  # Recover only when Daytona explicitly says the sandbox is gone.
                if getattr(exc, "status_code", None) != 404 and type(exc).__name__ != "DaytonaNotFoundError":
                    raise
                # The remote sandbox has already been deleted, so its filesystem cannot be recovered.
                # Clear only its stale association, then let the normal create path provision a fresh sandbox.
                self.store.clear_sandbox(project_id)
                project = self.store.get_project(project_id)
                if project is None:
                    raise KeyError(f"Unknown project_id: {project_id}")
            else:
                state = sandbox_state_name(sandbox)
                if state not in {"started", "running", "active"}:
                    async with self._capacity_lock:
                        await self._ensure_sandbox_capacity(client, project_id)
                        await sandbox.start()
                    state = sandbox_state_name(sandbox, "started")
                self.store.update_sandbox_state(project_id, state or "started")
                self._auto_stopped_projects.discard(project_id)
                workspace = project["workspace_path"]
                if not workspace:
                    workspace = await self._ensure_project_directory(project, sandbox)
                return sandbox, workspace
        if not create:
            raise ValueError("This project has no Daytona sandbox yet. Call open_project first.")
        async with self._capacity_lock:
            await self._ensure_sandbox_capacity(client, project_id)
            sandbox = await client.create()
            workspace = await self._ensure_project_directory(project, sandbox)
            self.store.set_sandbox(project_id, sandbox.id, workspace)
            self.store.update_sandbox_state(project_id, sandbox_state_name(sandbox, "started"))
        self._auto_stopped_projects.discard(project_id)
        return sandbox, workspace

    async def _ensure_sandbox_capacity(self, client: DaytonaClient, creating_project_id: str) -> None:
        running = []
        for project in self.store.list_projects():
            sandbox_id = project.get("sandbox_id")
            if not sandbox_id or project["project_id"] == creating_project_id:
                continue
            try:
                sandbox = await client.get(sandbox_id)
            except Exception as exc:
                if getattr(exc, "status_code", None) == 404 or type(exc).__name__ == "DaytonaNotFoundError":
                    continue
                raise
            if sandbox_state_name(sandbox) in {"started", "running", "active"}:
                running.append((project["project_id"], sandbox_id))
        if len(running) >= self.max_running_sandboxes:
            raise RuntimeError(
                "Daytona sandbox capacity reached: "
                f"{len(running)}/{self.max_running_sandboxes} sandboxes are already running. "
                "Reuse an existing sandbox or stop one before creating/starting another."
            )

    async def _ensure_project_directory(self, project: dict, sandbox: Any) -> str:
        work_dir = await sandbox.get_work_dir()
        slug = "".join(c.lower() if c.isalnum() or c in "-_." else "-" for c in project["project_id"])
        slug = slug.strip("-.") or "project"
        projects = self.store.list_projects()

        def project_slug(project_id: str) -> str:
            value = "".join(c.lower() if c.isalnum() or c in "-_." else "-" for c in project_id)
            return value.strip("-.") or "project"

        collides = sum(project_slug(item["project_id"]) == slug for item in projects) > 1
        parent = f"{work_dir.rstrip('/')}/projects"
        entries = await sandbox.fs.list_files(work_dir)
        if not any(str(getattr(entry, "path", "")).rstrip("/") == parent for entry in entries):
            await sandbox.fs.create_folder(parent, "755")
        root = f"{parent}/{slug}"
        entries = await sandbox.fs.list_files(parent)
        root_exists = any(str(getattr(entry, "path", "")).rstrip("/") == root for entry in entries)
        root_owned_by_project = any(item.get("workspace_path") == root for item in projects)
        if collides or (root_exists and not root_owned_by_project):
            suffix = hashlib.sha256(project["project_id"].encode("utf-8")).hexdigest()[:12]
            slug = f"{slug[:60]}-{suffix}"
            root = f"{parent}/{slug}"
            entries = await sandbox.fs.list_files(parent)
        if not any(str(getattr(entry, "path", "")).rstrip("/") == root for entry in entries):
            await sandbox.fs.create_folder(root, "755")
        elif not (await sandbox.fs.get_file_info(root)).is_dir:
            raise ValueError("The project workspace path already exists as a file.")
        return root

    async def start_project(self, project_id: str) -> dict:
        sandbox, workspace = await self.get_project_sandbox(project_id)
        return {"project_id": project_id, "sandbox_id": sandbox.id,
                "sandbox_state": sandbox_state_name(sandbox, "started"), "workspace_path": workspace}

    async def stop_project(self, project_id: str) -> dict:
        project = self.store.get_project(project_id)
        if project is None:
            raise KeyError(f"Unknown project_id: {project_id}")
        if not project["sandbox_id"]:
            return {"project_id": project_id, "sandbox_id": None, "status": "not_created"}
        client = await self.client()
        sandbox = await client.get(project["sandbox_id"])
        await sandbox.stop()
        self.store.update_sandbox_state(project_id, "stopped")
        return {"project_id": project_id, "sandbox_id": sandbox.id, "status": "stopped"}

    async def restart_project(self, project_id: str) -> dict:
        await self.stop_project(project_id)
        return await self.start_project(project_id)

    async def close(self) -> None:
        try:
            close = getattr(self._client, "close", None)
            if close:
                await close()
        finally:
            self.store.close()
