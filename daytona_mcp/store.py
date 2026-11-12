from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any


class ProjectStore:
    """Persistent project metadata. Use PostgreSQL before multi-replica deployment."""

    def __init__(self, database_path: str | Path):
        self.database_path = str(database_path)
        self._memory_uri: str | None = None
        self._memory_anchor: sqlite3.Connection | None = None
        if self.database_path != ":memory:":
            Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        else:
            self._memory_uri = f"file:daytona-mcp-{uuid.uuid4().hex}?mode=memory&cache=shared"
            self._memory_anchor = sqlite3.connect(self._memory_uri, uri=True, timeout=20)
        with self._connection() as db:
            db.executescript("""
            PRAGMA foreign_keys=ON;
            CREATE TABLE IF NOT EXISTS projects (
                project_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                repo_url TEXT,
                default_branch TEXT NOT NULL DEFAULT 'main',
                sandbox_id TEXT,
                workspace_path TEXT,
                repository_initialized INTEGER NOT NULL DEFAULT 0,
                idle_timeout_minutes INTEGER NOT NULL DEFAULT 15,
                auto_shutdown INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS tasks (
                task_id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES projects(project_id),
                command TEXT NOT NULL,
                status TEXT NOT NULL,
                output TEXT,
                exit_code INTEGER,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                completed_at TEXT
            );
            """)
            columns = {row[1] for row in db.execute("PRAGMA table_info(projects)")}
            if "repository_initialized" not in columns:
                db.execute("ALTER TABLE projects ADD COLUMN repository_initialized INTEGER NOT NULL DEFAULT 0")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._memory_uri or self.database_path,
                             timeout=20, uri=self._memory_uri is not None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        if self.database_path != ":memory:":
            db.execute("PRAGMA journal_mode=WAL")
        return db

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        db = self._connect()
        try:
            with db:
                yield db
        finally:
            db.close()

    def create_project(self, project_id: str, name: str, repo_url: str | None = None,
                       default_branch: str = "main") -> dict[str, Any]:
        with self._connection() as db:
            db.execute("INSERT INTO projects(project_id,name,repo_url,default_branch) VALUES(?,?,?,?)",
                       (project_id, name, repo_url, default_branch))
        return self.get_project(project_id)  # type: ignore[return-value]

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with self._connection() as db:
            row = db.execute("SELECT * FROM projects WHERE project_id=?", (project_id,)).fetchone()
        return dict(row) if row else None

    def list_projects(self) -> list[dict[str, Any]]:
        with self._connection() as db:
            rows = db.execute("SELECT * FROM projects ORDER BY name COLLATE NOCASE").fetchall()
        return [dict(row) for row in rows]

    def set_sandbox(self, project_id: str, sandbox_id: str, workspace_path: str) -> None:
        with self._connection() as db:
            cursor = db.execute("UPDATE projects SET sandbox_id=?,workspace_path=?,updated_at=CURRENT_TIMESTAMP "
                                "WHERE project_id=?", (sandbox_id, workspace_path, project_id))
            if cursor.rowcount != 1:
                raise KeyError(project_id)

    def set_workspace_path(self, project_id: str, workspace_path: str) -> None:
        with self._connection() as db:
            cursor = db.execute("UPDATE projects SET workspace_path=?,updated_at=CURRENT_TIMESTAMP WHERE project_id=?",
                                (workspace_path, project_id))
            if cursor.rowcount != 1:
                raise KeyError(project_id)

    def clear_sandbox(self, project_id: str) -> None:
        """Clear a deleted sandbox association so the next open creates a fresh sandbox."""
        with self._connection() as db:
            cursor = db.execute(
                "UPDATE projects SET sandbox_id=NULL,workspace_path=NULL,repository_initialized=0,"
                "updated_at=CURRENT_TIMESTAMP WHERE project_id=?", (project_id,))
            if cursor.rowcount != 1:
                raise KeyError(project_id)

    def mark_repository_initialized(self, project_id: str) -> None:
        with self._connection() as db:
            db.execute("UPDATE projects SET repository_initialized=1,updated_at=CURRENT_TIMESTAMP WHERE project_id=?",
                       (project_id,))

    def create_task(self, task_id: str, project_id: str, command: str) -> None:
        with self._connection() as db:
            db.execute("INSERT INTO tasks(task_id,project_id,command,status) VALUES(?,?,?,'running')",
                       (task_id, project_id, command))

    def finish_task(self, task_id: str, output: str, exit_code: int) -> None:
        status = "succeeded" if exit_code == 0 else "failed"
        with self._connection() as db:
            db.execute("UPDATE tasks SET status=?,output=?,exit_code=?,completed_at=CURRENT_TIMESTAMP WHERE task_id=?",
                       (status, output, exit_code, task_id))

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._connection() as db:
            row = db.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        return dict(row) if row else None

    def close(self) -> None:
        if self._memory_anchor is not None:
            self._memory_anchor.close()
            self._memory_anchor = None
