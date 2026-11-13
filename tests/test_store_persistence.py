from daytona_mcp.store import ProjectStore


def test_project_and_task_survive_store_recreation(postgres_url):
    store = ProjectStore(postgres_url)
    store.create_project("demo", "Demo", "https://github.com/acme/demo")
    store.set_sandbox("demo", "sandbox-123", "/home/daytona/projects/demo")
    store.update_sandbox_state("demo", "started")
    store.update_current_branch("demo", "feature/persistence")
    store.create_task("task-123", "demo", "python -V")
    store.finish_task("task-123", "Python 3.12", 0)
    store.close()

    reopened = ProjectStore(postgres_url)
    project = reopened.get_project("demo")
    task = reopened.get_task("task-123")
    assert project["sandbox_id"] == "sandbox-123"
    assert project["workspace_path"] == "/home/daytona/projects/demo"
    assert project["sandbox_state"] == "started"
    assert project["current_branch"] == "feature/persistence"
    assert task["status"] == "succeeded"
    assert task["output"] == "Python 3.12"
    assert task["exit_code"] == 0


def test_project_last_activity_timestamp_survives_store_reopen(postgres_url):
    store = ProjectStore(postgres_url)
    store.create_project("activity", "Activity")
    store.touch_project("activity", at=1234.5)
    reopened = ProjectStore(postgres_url)
    assert reopened.get_project("activity")["last_activity_at"] == 1234.5
