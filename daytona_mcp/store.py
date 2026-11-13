from __future__ import annotations

import sqlite3
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


class ProjectStore:
    """Durable project registry backed by SQLite or PostgreSQL."""

    def __init__(self, database_path: str | Path, *, legacy_sqlite_path: str | Path | None = None):
        self.database_path = str(database_path)
        parsed = urlsplit(self.database_path)
        self.is_postgres = parsed.scheme in {"postgres", "postgresql", "postgresql+psycopg"}
        self._memory_uri: str | None = None
        self._memory_anchor: sqlite3.Connection | None = None
        if self.is_postgres:
            try:
                import psycopg
                from psycopg.rows import dict_row
            except ImportError as exc:
                raise RuntimeError("PostgreSQL storage requires psycopg 3. Install dependencies with uv sync.") from exc
            self._psycopg, self._dict_row = psycopg, dict_row
            self._dsn = self.database_path.replace("postgresql+psycopg://", "postgresql://", 1)
        else:
            self._psycopg = self._dict_row = None
            if self.database_path != ":memory:":
                Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
            else:
                self._memory_uri = f"file:daytona-mcp-{uuid.uuid4().hex}?mode=memory&cache=shared"
                self._memory_anchor = sqlite3.connect(self._memory_uri, uri=True, timeout=20)
        self._initialize_schema()
        if self.is_postgres and legacy_sqlite_path:
            self.import_sqlite(legacy_sqlite_path)

    def _connect(self):
        if self.is_postgres:
            return self._psycopg.connect(self._dsn, row_factory=self._dict_row, connect_timeout=10)
        db = sqlite3.connect(self._memory_uri or self.database_path, timeout=20, uri=self._memory_uri is not None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        if self.database_path != ":memory:":
            db.execute("PRAGMA journal_mode=WAL")
        return db

    @contextmanager
    def _connection(self) -> Iterator[Any]:
        db = self._connect()
        try:
            with db:
                yield db
        finally:
            db.close()

    def _execute(self, db, sql: str, params=()):
        if self.is_postgres:
            # The SaviraNexus database already owns public.tasks. Keep this
            # service's registry isolated from application tables.
            sql = sql.replace("projects", "daytona_mcp_projects").replace("tasks", "daytona_mcp_tasks")
            sql = sql.replace("?", "%s")
        return db.execute(sql, params)

    def _initialize_schema(self) -> None:
        columns = {
            "repository_initialized": "INTEGER NOT NULL DEFAULT 0",
            "sandbox_state": "TEXT",
            "current_branch": "TEXT",
            "metadata": "TEXT NOT NULL DEFAULT '{}'",
            "last_activity_at": "REAL NOT NULL DEFAULT 0",
        }
        project_schema = """CREATE TABLE IF NOT EXISTS projects (
            project_id TEXT PRIMARY KEY, name TEXT NOT NULL, repo_url TEXT,
            default_branch TEXT NOT NULL DEFAULT 'main', sandbox_id TEXT, workspace_path TEXT,
            repository_initialized INTEGER NOT NULL DEFAULT 0,
            idle_timeout_minutes INTEGER NOT NULL DEFAULT 15, auto_shutdown INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            sandbox_state TEXT, current_branch TEXT, metadata TEXT NOT NULL DEFAULT '{}',
            last_activity_at REAL NOT NULL DEFAULT 0
        )"""
        task_schema = """CREATE TABLE IF NOT EXISTS tasks (
            task_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(project_id),
            command TEXT NOT NULL, status TEXT NOT NULL, output TEXT, exit_code INTEGER,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, completed_at TEXT
        )"""
        with self._connection() as db:
            if self.is_postgres:
                self._execute(db, project_schema)
                self._execute(db, task_schema)
                for name, definition in columns.items():
                    self._execute(db, f"ALTER TABLE projects ADD COLUMN IF NOT EXISTS {name} {definition}")
            else:
                db.executescript("PRAGMA foreign_keys=ON;" + project_schema + ";" + task_schema + ";")
                existing = {row[1] for row in db.execute("PRAGMA table_info(projects)")}
                for name, definition in columns.items():
                    if name not in existing:
                        db.execute(f"ALTER TABLE projects ADD COLUMN {name} {definition}")
            self._execute(
                db,
                "UPDATE projects SET last_activity_at=? WHERE last_activity_at IS NULL OR last_activity_at <= 0",
                (time.time(),),
            )

    def import_sqlite(self, source_path: str | Path) -> dict[str, int]:
        """Idempotently import legacy SQLite projects and tasks; never overwrite PG records."""
        path = Path(source_path)
        if not path.exists():
            return {"projects": 0, "tasks": 0}
        source = sqlite3.connect(path)
        source.row_factory = sqlite3.Row
        try:
            tables = {row[0] for row in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "projects" not in tables:
                return {"projects": 0, "tasks": 0}
            projects = [dict(row) for row in source.execute("SELECT * FROM projects")]
            tasks = [dict(row) for row in source.execute("SELECT * FROM tasks")] if "tasks" in tables else []
        finally:
            source.close()
        pfields = ("project_id", "name", "repo_url", "default_branch", "sandbox_id", "workspace_path",
                   "repository_initialized", "idle_timeout_minutes", "auto_shutdown", "created_at",
                   "updated_at", "sandbox_state", "current_branch", "metadata", "last_activity_at")
        tfields = ("task_id", "project_id", "command", "status", "output", "exit_code", "created_at", "completed_at")
        counts = {"projects": 0, "tasks": 0}
        with self._connection() as db:
            for row in projects:
                values = {key: row.get(key) for key in pfields if key in row}
                for key, default in (("default_branch", "main"), ("repository_initialized", 0),
                                     ("idle_timeout_minutes", 15), ("auto_shutdown", 1), ("metadata", "{}"),
                                     ("last_activity_at", time.time())):
                    values.setdefault(key, default)
                if not values.get("last_activity_at"):
                    values["last_activity_at"] = time.time()
                fields = list(values)
                sql = f"INSERT INTO projects ({','.join(fields)}) VALUES ({','.join(['?'] * len(fields))}) ON CONFLICT (project_id) DO NOTHING"
                counts["projects"] += self._execute(db, sql, [values[k] for k in fields]).rowcount
            for row in tasks:
                fields = [key for key in tfields if key in row]
                sql = f"INSERT INTO tasks ({','.join(fields)}) VALUES ({','.join(['?'] * len(fields))}) ON CONFLICT (task_id) DO NOTHING"
                counts["tasks"] += self._execute(db, sql, [row[k] for k in fields]).rowcount
        return counts

    def create_project(self, project_id: str, name: str, repo_url: str | None = None,
                       default_branch: str = "main", idle_timeout_minutes: int = 15,
                       auto_shutdown: bool = True) -> dict[str, Any]:
        if isinstance(idle_timeout_minutes, bool) or idle_timeout_minutes < 0:
            raise ValueError("idle_timeout_minutes must be a non-negative integer")
        with self._connection() as db:
            self._execute(
                db,
                "INSERT INTO projects(project_id,name,repo_url,default_branch,idle_timeout_minutes,auto_shutdown,last_activity_at) VALUES(?,?,?,?,?,?,?)",
                (project_id, name, repo_url, default_branch, idle_timeout_minutes,
                 1 if auto_shutdown else 0, time.time()),
            )
        return self.get_project(project_id)  # type: ignore[return-value]

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with self._connection() as db:
            row = self._execute(db, "SELECT * FROM projects WHERE project_id=?", (project_id,)).fetchone()
        return dict(row) if row else None

    def list_projects(self) -> list[dict[str, Any]]:
        order = "name" if self.is_postgres else "name COLLATE NOCASE"
        with self._connection() as db:
            rows = self._execute(db, f"SELECT * FROM projects ORDER BY {order}").fetchall()
        return [dict(row) for row in rows]

    def touch_project(self, project_id: str, at: float | None = None) -> None:
        timestamp = time.time() if at is None else float(at)
        with self._connection() as db:
            cur = self._execute(
                db,
                "UPDATE projects SET last_activity_at=?,updated_at=CURRENT_TIMESTAMP WHERE project_id=?",
                (timestamp, project_id),
            )
            if cur.rowcount != 1:
                raise KeyError(project_id)

    def set_idle_policy(self, project_id: str, idle_timeout_minutes: int,
                        auto_shutdown: bool = True) -> None:
        if isinstance(idle_timeout_minutes, bool) or idle_timeout_minutes < 0:
            raise ValueError("idle_timeout_minutes must be a non-negative integer")
        with self._connection() as db:
            cur = self._execute(
                db,
                "UPDATE projects SET idle_timeout_minutes=?,auto_shutdown=?,updated_at=CURRENT_TIMESTAMP WHERE project_id=?",
                (idle_timeout_minutes, 1 if auto_shutdown else 0, project_id),
            )
            if cur.rowcount != 1:
                raise KeyError(project_id)

    def set_sandbox(self, project_id: str, sandbox_id: str, workspace_path: str) -> None:
        with self._connection() as db:
            cur = self._execute(
                db,
                "UPDATE projects SET sandbox_id=?,workspace_path=?,last_activity_at=?,updated_at=CURRENT_TIMESTAMP WHERE project_id=?",
                (sandbox_id, workspace_path, time.time(), project_id),
            )
            if cur.rowcount != 1:
                raise KeyError(project_id)

    def update_sandbox_state(self, project_id: str, state: str | None,
                             touch_activity: bool = True) -> None:
        with self._connection() as db:
            if touch_activity:
                self._execute(
                    db,
                    "UPDATE projects SET sandbox_state=?,last_activity_at=?,updated_at=CURRENT_TIMESTAMP WHERE project_id=?",
                    (state, time.time(), project_id),
                )
            else:
                self._execute(
                    db,
                    "UPDATE projects SET sandbox_state=?,updated_at=CURRENT_TIMESTAMP WHERE project_id=?",
                    (state, project_id),
                )

    def update_current_branch(self, project_id: str, branch: str | None) -> None:
        with self._connection() as db:
            self._execute(db, "UPDATE projects SET current_branch=?,updated_at=CURRENT_TIMESTAMP WHERE project_id=?",
                          (branch, project_id))

    def set_workspace_path(self, project_id: str, workspace_path: str) -> None:
        with self._connection() as db:
            cur = self._execute(
                db,
                "UPDATE projects SET workspace_path=?,last_activity_at=?,updated_at=CURRENT_TIMESTAMP WHERE project_id=?",
                (workspace_path, time.time(), project_id),
            )
            if cur.rowcount != 1:
                raise KeyError(project_id)

    def clear_sandbox(self, project_id: str) -> None:
        with self._connection() as db:
            cur = self._execute(
                db,
                "UPDATE projects SET sandbox_id=NULL,workspace_path=NULL,repository_initialized=0,"
                "sandbox_state=NULL,current_branch=NULL,last_activity_at=?,updated_at=CURRENT_TIMESTAMP WHERE project_id=?",
                (time.time(), project_id),
            )
            if cur.rowcount != 1:
                raise KeyError(project_id)

    def mark_repository_initialized(self, project_id: str) -> None:
        with self._connection() as db:
            self._execute(
                db,
                "UPDATE projects SET repository_initialized=1,last_activity_at=?,updated_at=CURRENT_TIMESTAMP WHERE project_id=?",
                (time.time(), project_id),
            )

    def create_task(self, task_id: str, project_id: str, command: str) -> None:
        with self._connection() as db:
            self._execute(db, "INSERT INTO tasks(task_id,project_id,command,status) VALUES(?,?,?,'running')",
                          (task_id, project_id, command))

    def finish_task(self, task_id: str, output: str, exit_code: int) -> None:
        status = "succeeded" if exit_code == 0 else "failed"
        with self._connection() as db:
            self._execute(db, "UPDATE tasks SET status=?,output=?,exit_code=?,completed_at=CURRENT_TIMESTAMP WHERE task_id=?",
                          (status, output, exit_code, task_id))

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._connection() as db:
            row = self._execute(db, "SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        return dict(row) if row else None

    def close(self) -> None:
        if self._memory_anchor is not None:
            self._memory_anchor.close()
            self._memory_anchor = None
