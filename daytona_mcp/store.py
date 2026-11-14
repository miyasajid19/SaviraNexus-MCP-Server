from __future__ import annotations

import hashlib
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from urllib.parse import urlsplit


class ProjectStore:
    """Durable project registry backed exclusively by PostgreSQL."""

    def __init__(self, database_url: str):
        self.database_url = str(database_url).strip()
        parsed = urlsplit(self.database_url)
        if parsed.scheme.lower() not in {"postgres", "postgresql", "postgresql+psycopg"} or not parsed.hostname:
            raise ValueError("ProjectStore requires a valid PostgreSQL connection URL.")
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise RuntimeError("PostgreSQL storage requires psycopg 3. Install dependencies with uv sync.") from exc
        self._psycopg = psycopg
        self._dict_row = dict_row
        self._dsn = self.database_url.replace("postgresql+psycopg://", "postgresql://", 1)
        self._initialize_schema()

    def _connect(self):
        return self._psycopg.connect(self._dsn, row_factory=self._dict_row, connect_timeout=10)

    @contextmanager
    def _connection(self) -> Iterator[Any]:
        db = self._connect()
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _execute(db, sql: str, params=()):
        # Keep this service's tables isolated from SaviraNexus application tables.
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
        workspace_session_schema = """CREATE TABLE IF NOT EXISTS workspace_sessions (
            token_hash TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
            sandbox_id TEXT NOT NULL,
            workspace_path TEXT NOT NULL,
            created_at REAL NOT NULL,
            expires_at REAL NOT NULL
        )"""
        terminal_session_schema = """CREATE TABLE IF NOT EXISTS terminal_sessions (
            workspace_token_hash TEXT PRIMARY KEY REFERENCES workspace_sessions(token_hash) ON DELETE CASCADE,
            project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
            sandbox_id TEXT NOT NULL,
            session_id TEXT NOT NULL,
            created_at REAL NOT NULL
        )"""
        terminal_command_schema = """CREATE TABLE IF NOT EXISTS terminal_commands (
            process_id TEXT PRIMARY KEY,
            workspace_token_hash TEXT NOT NULL REFERENCES terminal_sessions(workspace_token_hash) ON DELETE CASCADE,
            daytona_command_id TEXT NOT NULL,
            command TEXT NOT NULL,
            cwd TEXT NOT NULL,
            label TEXT NOT NULL,
            started_at REAL NOT NULL,
            status TEXT NOT NULL,
            exit_code INTEGER,
            stdout TEXT NOT NULL DEFAULT '',
            stderr TEXT NOT NULL DEFAULT '',
            stdout_bytes_total BIGINT NOT NULL DEFAULT 0,
            stderr_bytes_total BIGINT NOT NULL DEFAULT 0,
            error TEXT,
            updated_at REAL NOT NULL
        )"""
        with self._connection() as db:
            self._execute(db, project_schema)
            self._execute(db, task_schema)
            self._execute(db, workspace_session_schema)
            self._execute(db, terminal_session_schema)
            self._execute(db, terminal_command_schema)
            for name, definition in columns.items():
                self._execute(db, f"ALTER TABLE projects ADD COLUMN IF NOT EXISTS {name} {definition}")
            self._execute(
                db,
                "UPDATE projects SET last_activity_at=? WHERE last_activity_at IS NULL OR last_activity_at <= 0",
                (time.time(),),
            )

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
        order = "name"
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

    def set_project_repository(self, project_id: str, repo_url: str, default_branch: str = "main") -> None:
        with self._connection() as db:
            cur = self._execute(
                db,
                "UPDATE projects SET repo_url=?,default_branch=?,repository_initialized=0,"
                "current_branch=NULL,updated_at=CURRENT_TIMESTAMP WHERE project_id=?",
                (repo_url, default_branch, project_id),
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

    @staticmethod
    def _workspace_token_hash(token: str) -> str:
        if not isinstance(token, str) or len(token) < 32 or len(token) > 256:
            raise ValueError("workspace_session token is invalid.")
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def create_workspace_session(
        self, token: str, project_id: str, sandbox_id: str, workspace_path: str,
        ttl_seconds: int = 604800,
    ) -> None:
        if ttl_seconds < 60 or ttl_seconds > 2592000:
            raise ValueError("workspace session TTL must be between 60 seconds and 30 days.")
        now = time.time()
        token_hash = self._workspace_token_hash(token)
        with self._connection() as db:
            self._execute(db, "DELETE FROM workspace_sessions WHERE expires_at<=?", (now,))
            self._execute(
                db,
                "INSERT INTO workspace_sessions(token_hash,project_id,sandbox_id,workspace_path,created_at,expires_at) "
                "VALUES(?,?,?,?,?,?)",
                (token_hash, project_id, sandbox_id, workspace_path, now, now + ttl_seconds),
            )

    def get_workspace_session(self, token: str) -> dict[str, Any] | None:
        token_hash = self._workspace_token_hash(token)
        with self._connection() as db:
            row = self._execute(
                db,
                "SELECT project_id,sandbox_id,workspace_path,created_at,expires_at "
                "FROM workspace_sessions WHERE token_hash=? AND expires_at>?",
                (token_hash, time.time()),
            ).fetchone()
        return dict(row) if row else None

    def delete_workspace_session(self, token: str) -> None:
        token_hash = self._workspace_token_hash(token)
        with self._connection() as db:
            self._execute(db, "DELETE FROM workspace_sessions WHERE token_hash=?", (token_hash,))

    def delete_project_workspace_sessions(self, project_id: str) -> None:
        with self._connection() as db:
            self._execute(db, "DELETE FROM workspace_sessions WHERE project_id=?", (project_id,))

    def update_workspace_sessions_path(self, project_id: str, sandbox_id: str, workspace_path: str) -> None:
        with self._connection() as db:
            self._execute(
                db,
                "UPDATE workspace_sessions SET workspace_path=? WHERE project_id=? AND sandbox_id=?",
                (workspace_path, project_id, sandbox_id),
            )

    def get_terminal_session(self, token: str) -> dict[str, Any] | None:
        token_hash = self._workspace_token_hash(token)
        with self._connection() as db:
            row = self._execute(
                db,
                "SELECT workspace_token_hash,project_id,sandbox_id,session_id,created_at "
                "FROM terminal_sessions WHERE workspace_token_hash=?",
                (token_hash,),
            ).fetchone()
        return dict(row) if row else None

    def create_terminal_session(
        self, token: str, project_id: str, sandbox_id: str, session_id: str,
    ) -> dict[str, Any]:
        token_hash = self._workspace_token_hash(token)
        with self._connection() as db:
            self._execute(
                db,
                "INSERT INTO terminal_sessions(workspace_token_hash,project_id,sandbox_id,session_id,created_at) "
                "VALUES(?,?,?,?,?) ON CONFLICT(workspace_token_hash) DO NOTHING",
                (token_hash, project_id, sandbox_id, session_id, time.time()),
            )
            row = self._execute(
                db,
                "SELECT workspace_token_hash,project_id,sandbox_id,session_id,created_at "
                "FROM terminal_sessions WHERE workspace_token_hash=?",
                (token_hash,),
            ).fetchone()
        if not row:
            raise RuntimeError("Could not persist the Daytona terminal session.")
        result = dict(row)
        if result["sandbox_id"] != sandbox_id:
            raise ValueError("The terminal session belongs to a different Daytona sandbox.")
        return result

    def create_terminal_command(self, token: str, command: dict[str, Any]) -> None:
        token_hash = self._workspace_token_hash(token)
        now = time.time()
        with self._connection() as db:
            self._execute(
                db,
                "INSERT INTO terminal_commands(process_id,workspace_token_hash,daytona_command_id,command,cwd,label,"
                "started_at,status,exit_code,stdout,stderr,stdout_bytes_total,stderr_bytes_total,error,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    command["process_id"], token_hash, command["daytona_command_id"],
                    command["command"], command["cwd"], command["label"], command["started_at"],
                    command["status"], command.get("exit_code"), command.get("stdout", ""),
                    command.get("stderr", ""), command.get("stdout_bytes_total", 0),
                    command.get("stderr_bytes_total", 0), command.get("error"), now,
                ),
            )

    def get_terminal_command(self, token: str, process_id: str) -> dict[str, Any] | None:
        token_hash = self._workspace_token_hash(token)
        with self._connection() as db:
            row = self._execute(
                db,
                "SELECT * FROM terminal_commands WHERE workspace_token_hash=? AND process_id=?",
                (token_hash, process_id),
            ).fetchone()
        return dict(row) if row else None

    def list_terminal_commands(self, token: str) -> list[dict[str, Any]]:
        token_hash = self._workspace_token_hash(token)
        with self._connection() as db:
            rows = self._execute(
                db,
                "SELECT * FROM terminal_commands WHERE workspace_token_hash=? ORDER BY started_at DESC",
                (token_hash,),
            ).fetchall()
        return [dict(row) for row in rows]

    def update_terminal_command(self, token: str, process_id: str, **values: Any) -> None:
        allowed = {
            "status", "exit_code", "stdout", "stderr", "stdout_bytes_total",
            "stderr_bytes_total", "error",
        }
        if not values or any(key not in allowed for key in values):
            raise ValueError("Unsupported terminal command update field.")
        token_hash = self._workspace_token_hash(token)
        assignments = ", ".join(f"{key}=? " for key in values)
        params = [*values.values(), time.time(), token_hash, process_id]
        with self._connection() as db:
            cur = self._execute(
                db,
                f"UPDATE terminal_commands SET {assignments}, updated_at=? "
                "WHERE workspace_token_hash=? AND process_id=?",
                params,
            )
            if cur.rowcount != 1:
                raise KeyError(process_id)

    def list_active_terminal_commands(self, project_id: str) -> list[dict[str, Any]]:
        with self._connection() as db:
            rows = self._execute(
                db,
                "SELECT c.process_id,c.command,c.status FROM terminal_commands c "
                "JOIN terminal_sessions s ON s.workspace_token_hash=c.workspace_token_hash "
                "WHERE s.project_id=? AND c.status IN ('running','stopping') "
                "ORDER BY c.started_at DESC",
                (project_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def has_active_terminal_commands(self, project_id: str) -> bool:
        with self._connection() as db:
            row = self._execute(
                db,
                "SELECT 1 FROM terminal_commands c JOIN terminal_sessions s "
                "ON s.workspace_token_hash=c.workspace_token_hash "
                "WHERE s.project_id=? AND c.status IN ('running','stopping') LIMIT 1",
                (project_id,),
            ).fetchone()
        return row is not None

    def close(self) -> None:
        """Connections are scoped to individual operations; nothing remains open."""
        return
