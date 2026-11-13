from __future__ import annotations

import asyncio
import hashlib
import os
from typing import Any, Protocol
from urllib.parse import urlsplit

from .store import ProjectStore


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

    def __init__(self, store: ProjectStore, client: DaytonaClient | None = None):
        self.store = store
        self._client = client
        self._project_locks: dict[str, asyncio.Lock] = {}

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
                    await sandbox.start()
                    state = sandbox_state_name(sandbox, "started")
                self.store.update_sandbox_state(project_id, state or "started")
                workspace = project["workspace_path"]
                if not workspace:
                    workspace = await self._ensure_project_directory(project, sandbox)
                return sandbox, workspace
        if not create:
            raise ValueError("This project has no Daytona sandbox yet. Call open_project first.")
        sandbox = await client.create()
        workspace = await self._ensure_project_directory(project, sandbox)
        self.store.set_sandbox(project_id, sandbox.id, workspace)
        self.store.update_sandbox_state(project_id, sandbox_state_name(sandbox, "started"))
        return sandbox, workspace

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
