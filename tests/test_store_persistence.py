import sqlite3

from daytona_mcp.store import ProjectStore


def test_project_and_task_survive_store_recreation(tmp_path):
    database = tmp_path / "persistent.sqlite3"
    store = ProjectStore(database)
    store.create_project("demo", "Demo", "https://github.com/acme/demo")
    store.set_sandbox("demo", "sandbox-123", "/home/daytona/projects/demo")
    store.update_sandbox_state("demo", "started")
    store.update_current_branch("demo", "feature/persistence")
    store.create_task("task-123", "demo", "python -V")
    store.finish_task("task-123", "Python 3.12", 0)
    store.close()

    reopened = ProjectStore(database)
    project = reopened.get_project("demo")
    task = reopened.get_task("task-123")
    assert project["sandbox_id"] == "sandbox-123"
    assert project["workspace_path"] == "/home/daytona/projects/demo"
    assert project["sandbox_state"] == "started"
    assert project["current_branch"] == "feature/persistence"
    assert task["status"] == "succeeded"
    assert task["output"] == "Python 3.12"
    assert task["exit_code"] == 0
    reopened.close()


def test_legacy_sqlite_import_is_idempotent_and_keeps_sandbox_mapping(tmp_path):
    legacy = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(legacy) as db:
        db.executescript("""
            CREATE TABLE projects (
                project_id TEXT PRIMARY KEY, name TEXT NOT NULL, repo_url TEXT,
                default_branch TEXT NOT NULL DEFAULT 'main', sandbox_id TEXT,
                workspace_path TEXT, repository_initialized INTEGER NOT NULL DEFAULT 0,
                idle_timeout_minutes INTEGER NOT NULL DEFAULT 15,
                auto_shutdown INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE tasks (
                task_id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES projects(project_id),
                command TEXT NOT NULL, status TEXT NOT NULL, output TEXT,
                exit_code INTEGER, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                completed_at TEXT
            );
            INSERT INTO projects(project_id,name,repo_url,default_branch,sandbox_id,workspace_path,repository_initialized)
            VALUES('legacy-demo','Legacy Demo','https://github.com/acme/demo','main',
                   'sandbox-existing','/home/daytona/projects/legacy-demo',1);
            INSERT INTO tasks(task_id,project_id,command,status,output,exit_code)
            VALUES('legacy-task','legacy-demo','echo done','succeeded','done',0);
        """)

    store = ProjectStore(tmp_path / "target.sqlite3")
    assert store.import_sqlite(legacy) == {"projects": 1, "tasks": 1}
    assert store.import_sqlite(legacy) == {"projects": 0, "tasks": 0}
    project = store.get_project("legacy-demo")
    task = store.get_task("legacy-task")
    assert project["sandbox_id"] == "sandbox-existing"
    assert project["workspace_path"] == "/home/daytona/projects/legacy-demo"
    assert project["repository_initialized"] == 1
    assert project["sandbox_state"] is None
    assert project["current_branch"] is None
    assert project["last_activity_at"] > 0
    assert task["status"] == "succeeded"
    assert task["output"] == "done"
    store.close()


def test_existing_sqlite_schema_is_upgraded_in_place(tmp_path):
    database = tmp_path / "old-schema.sqlite3"
    with sqlite3.connect(database) as db:
        db.executescript("""
            CREATE TABLE projects (
                project_id TEXT PRIMARY KEY, name TEXT NOT NULL, repo_url TEXT,
                default_branch TEXT NOT NULL DEFAULT 'main', sandbox_id TEXT,
                workspace_path TEXT, repository_initialized INTEGER NOT NULL DEFAULT 0,
                idle_timeout_minutes INTEGER NOT NULL DEFAULT 15,
                auto_shutdown INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE tasks (
                task_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(project_id),
                command TEXT NOT NULL, status TEXT NOT NULL, output TEXT, exit_code INTEGER,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, completed_at TEXT
            );
            INSERT INTO projects(project_id,name,sandbox_id,workspace_path)
            VALUES('old','Old Project','sandbox-old','/projects/old');
        """)

    store = ProjectStore(database)
    store.update_sandbox_state("old", "started")
    store.update_current_branch("old", "main")
    project = store.get_project("old")
    assert project["sandbox_id"] == "sandbox-old"
    assert project["sandbox_state"] == "started"
    assert project["current_branch"] == "main"
    assert project["metadata"] == "{}"
    assert project["last_activity_at"] > 0
    store.close()



def test_sandbox_state_name_normalizes_sdk_enum_and_string():
    from enum import Enum
    from types import SimpleNamespace

    from daytona_mcp.daytona import sandbox_state_name

    class SandboxState(Enum):
        started = "started"

    assert sandbox_state_name(SimpleNamespace(state=SandboxState.started)) == "started"
    assert sandbox_state_name(SimpleNamespace(state="SandboxState.STARTED")) == "started"
    assert sandbox_state_name(SimpleNamespace(state=None), "unknown") == "unknown"


def test_project_last_activity_timestamp_survives_store_reopen(tmp_path):
    database = tmp_path / "activity.sqlite3"
    store = ProjectStore(database)
    store.create_project("demo", "Demo")
    store.touch_project("demo", at=1234.5)

    reopened = ProjectStore(database)

    assert reopened.get_project("demo")["last_activity_at"] == 1234.5
