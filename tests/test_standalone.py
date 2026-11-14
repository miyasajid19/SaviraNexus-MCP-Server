from __future__ import annotations

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from daytona_mcp.advanced import _preview_without_token, _secret_metadata
from daytona_mcp.daytona import (
    DaytonaManager,
    normalize_daytona_api_url,
    normalize_daytona_target,
)
from daytona_mcp.github_app import (
    GitHubApp,
    configured_git_identity,
    parse_github_repository,
)
from daytona_mcp.server import create_server
from daytona_mcp.store import ProjectStore
from daytona_mcp.workspace import SandboxWorkspace


class FakeInfo:
    def __init__(self, size=0, is_dir=False):
        self.size, self.is_dir = size, is_dir


class FakeFS:
    def __init__(self):
        self.files = {}
        self.dirs = set()

    async def list_files(self, path, depth=None):
        prefix = path.rstrip("/") + "/"
        items = []
        for name in [*self.files, *self.dirs]:
            level = name[len(prefix):].count("/") + 1 if name.startswith(prefix) else 999
            if name.startswith(prefix) and (depth is None and level == 1 or depth is not None and level <= depth):
                items.append(type("Entry", (), {"name": name.rsplit("/", 1)[-1], "path": name,
                                                  "is_dir": name in self.dirs})())
        return items

    async def get_file_info(self, path):
        if path in self.files:
            return FakeInfo(len(self.files[path]))
        if path in self.dirs:
            return FakeInfo(is_dir=True)
        raise FileNotFoundError(path)

    async def download_file(self, path):
        if path not in self.files:
            raise FileNotFoundError(path)
        return self.files[path]

    async def upload_file(self, data, path):
        self.files[path] = data

    async def create_folder(self, path, mode):
        self.dirs.add(path)


class FakeSandbox:
    def __init__(self):
        self.id, self.state = "sbx-1", "started"
        self.fs = FakeFS()
        self.git = FakeGit(self)
        self.process = self
        self.calls = []
        self.deleted = False

    async def get_work_dir(self):
        return "/home/daytona"

    async def start(self):
        self.state = "started"

    async def stop(self):
        self.state = "stopped"

    async def delete(self, timeout=120, wait=True):
        self.deleted = True
        self.state = "destroyed"

    async def exec(self, command, cwd=None, timeout=None):
        self.calls.append((command, cwd, timeout))
        return type("Result", (), {"exit_code": 0, "result": "ok"})()


class FakeGit:
    def __init__(self, sandbox):
        self.sandbox = sandbox
        self.checkouts = {}
        self.clone_calls = []

    async def status(self, path):
        if path not in self.checkouts:
            raise RuntimeError("not a git repository")
        return type("Status", (), {"current_branch": self.checkouts[path]["branch"]})()

    async def remote_get(self, path, name):
        return self.checkouts[path]["origin"] if name == "origin" and path in self.checkouts else None

    async def clone(self, url, path, branch=None, username=None, password=None):
        self.clone_calls.append({"url": url, "path": path, "branch": branch,
                                 "username": username, "authenticated": bool(password)})
        self.checkouts[path] = {"origin": url, "branch": branch or "main"}
        self.sandbox.fs.files[f"{path}/README.md"] = b"repo"


class FakeClient:
    def __init__(self):
        self.sandbox = FakeSandbox()
        self.created = 0

    async def create(self):
        self.created += 1
        return self.sandbox

    async def get(self, _sandbox_id):
        return self.sandbox

    def list(self, query):
        async def items():
            yield self.sandbox
        return items()


def test_daytona_target_normalizes_quotes_and_rejects_invalid_values():
    assert normalize_daytona_target("us") == "us"
    assert normalize_daytona_target("'us'") == "us"
    assert normalize_daytona_target(' "us" ') == "us"
    assert normalize_daytona_target(None) is None
    assert normalize_daytona_target("   ") is None
    with pytest.raises(ValueError, match="unmatched surrounding quotes"):
        normalize_daytona_target("'us")
    with pytest.raises(ValueError, match="without whitespace"):
        normalize_daytona_target("us east")


def test_daytona_api_url_normalizes_horizon_quotes_and_rejects_invalid_values():
    assert normalize_daytona_api_url("'https://app.daytona.io/api'") == "https://app.daytona.io/api"
    assert normalize_daytona_api_url(' "https://daytona.example/api/" ') == "https://daytona.example/api"
    with pytest.raises(ValueError, match="unmatched surrounding quotes"):
        normalize_daytona_api_url("'https://app.daytona.io/api")
    with pytest.raises(ValueError, match="valid HTTP"):
        normalize_daytona_api_url("https://user:token@daytona.example/api")


@pytest.mark.asyncio
async def test_workspace_edit_read_search_and_secret_guard():
    fs = FakeFS()
    fs.dirs.add("/workspace")
    ws = SandboxWorkspace(type("Sandbox", (), {"fs": fs})(), "/workspace")
    await ws.write_file("src/app.py", "one\ntwo\n")
    await ws.edit_file_lines("src/app.py", 2, 2, "changed")
    assert (await ws.read_file("src/app.py", 2, 2))["content"] == "changed"
    assert await ws.search_files("*.py", "changed") == [{"path": "src/app.py", "name": "app.py"}]
    with pytest.raises(PermissionError):
        await ws.read_file(".env")
    with pytest.raises(ValueError):
        await ws.write_file("../outside", "no")


@pytest.mark.asyncio
async def test_manager_persists_and_reuses_daytona_sandbox(tmp_path, postgres_url):
    store = ProjectStore(postgres_url)
    store.create_project("voice", "Voice AI")
    fake = FakeClient()
    manager = DaytonaManager(store, fake)
    sandbox, root = await manager.get_project_sandbox("voice")
    assert sandbox.id == "sbx-1"
    assert root.endswith("/projects/voice")
    assert store.get_project("voice")["sandbox_id"] == "sbx-1"
    again, _ = await manager.get_project_sandbox("voice")
    assert again.id == sandbox.id and fake.created == 1


@pytest.mark.asyncio
async def test_idle_monitor_stops_and_reuses_the_same_sandbox(tmp_path, postgres_url):
    store = ProjectStore(postgres_url)
    store.create_project("idle", "Idle project", idle_timeout_minutes=1)
    client = FakeClient()
    manager = DaytonaManager(
        store, client, idle_timeout_minutes=1, idle_check_interval_seconds=5
    )
    _mcp, _store, runtime = create_server(postgres_url, manager=manager)
    token, opened_workspace = await runtime.open("idle")
    original_id = client.sandbox.id

    store.touch_project("idle", at=100)
    stopped = await manager.stop_idle_sandboxes_once(now=161)

    assert stopped == ["idle"]
    assert client.sandbox.state == "stopped"
    assert manager.is_auto_stopped("idle")
    # Nexus task/ticket polling only needs the saved sandbox identity, not a running sandbox.
    assert (await runtime.get(token, touch_activity=False)).project_id == "idle"
    with pytest.raises(ValueError, match="stopped after inactivity"):
        await runtime.get(token)

    resumed, resumed_workspace = await manager.get_project_sandbox("idle")
    assert resumed.id == original_id
    assert resumed.state == "started"
    assert resumed_workspace == opened_workspace.path
    assert client.created == 1
    assert not manager.is_auto_stopped("idle")


@pytest.mark.asyncio
async def test_idle_monitor_does_not_stop_a_sandbox_with_active_work(tmp_path, postgres_url):
    store = ProjectStore(postgres_url)
    store.create_project("busy", "Busy project", idle_timeout_minutes=1)
    client = FakeClient()
    manager = DaytonaManager(store, client, idle_timeout_minutes=1)
    await manager.get_project_sandbox("busy")
    store.touch_project("busy", at=100)

    stopped = await manager.stop_idle_sandboxes_once(
        is_busy=lambda _project_id: True,
        now=161,
    )

    assert stopped == []
    assert client.sandbox.state == "started"


@pytest.mark.asyncio
async def test_metadata_only_session_access_does_not_reset_sandbox_idle_timer(tmp_path, postgres_url):
    store = ProjectStore(postgres_url)
    store.create_project("metadata", "Metadata project")
    manager = DaytonaManager(store, FakeClient(), idle_timeout_minutes=15)
    _mcp, _store, runtime = create_server(postgres_url, manager=manager)

    token, _opened = await runtime.open("metadata")
    store.touch_project("metadata", at=1234.5)

    await runtime.get(token, touch_activity=False)
    assert store.get_project("metadata")["last_activity_at"] == 1234.5

    await runtime.get(token)
    assert store.get_project("metadata")["last_activity_at"] > 1234.5


def test_idle_policy_updates_existing_projects_and_can_be_disabled(tmp_path, postgres_url):
    store = ProjectStore(postgres_url)
    store.create_project("policy", "Policy project")

    manager = DaytonaManager(store, FakeClient(), idle_timeout_minutes=20)
    manager.apply_idle_policy()
    project = store.get_project("policy")
    assert project["idle_timeout_minutes"] == 20
    assert project["auto_shutdown"] == 1

    disabled = DaytonaManager(store, FakeClient(), idle_timeout_minutes=0)
    disabled.apply_idle_policy()
    project = store.get_project("policy")
    assert project["idle_timeout_minutes"] == 0
    assert project["auto_shutdown"] == 0


def test_idle_timeout_is_read_from_environment_and_zero_disables_auto_stop(tmp_path, monkeypatch, postgres_url):
    monkeypatch.setenv("DAYTONA_IDLE_TIMEOUT_MINUTES", "20")
    store = ProjectStore(postgres_url)
    manager = DaytonaManager(store, FakeClient())
    assert manager.idle_timeout_minutes == 20

    disabled = DaytonaManager(store, FakeClient(), idle_timeout_minutes=0)
    assert disabled.idle_timeout_minutes == 0


@pytest.mark.asyncio
async def test_manager_recovers_when_saved_daytona_sandbox_was_deleted(tmp_path, postgres_url):
    class MissingSandboxError(Exception):
        status_code = 404

    class StaleClient(FakeClient):
        async def get(self, _sandbox_id):
            raise MissingSandboxError("sandbox not found")

    store = ProjectStore(postgres_url)
    store.create_project("demo", "Demo", "https://github.com/acme/demo.git")
    store.set_sandbox("demo", "deleted-sandbox", "/old/workspace")
    store.mark_repository_initialized("demo")
    client = StaleClient()
    manager = DaytonaManager(store, client)

    sandbox, workspace = await manager.get_project_sandbox("demo")

    project = store.get_project("demo")
    assert sandbox.id == "sbx-1"
    assert client.created == 1
    assert workspace.endswith("/projects/demo")
    assert project["sandbox_id"] == "sbx-1"
    assert project["repository_initialized"] == 0


@pytest.mark.asyncio
async def test_open_project_clones_private_repo_into_safe_subdirectory_and_reports_access(tmp_path, postgres_url):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()).decode()

    async def respond(request):
        if request.url.path.endswith("/access_tokens"):
            return httpx.Response(201, json={"token": "ephemeral-test-token"})
        return httpx.Response(200, json={"full_name": "acme/private-repo", "private": True,
                                         "default_branch": "main"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        github = GitHubApp(app_id="123", installation_id="456", private_key=pem,
                           allowed_repositories="acme/private-repo", http_client=http)
        store = ProjectStore(postgres_url)
        store.create_project("demo", "Demo", "https://github.com/acme/private-repo.git")
        client = FakeClient()
        manager = DaytonaManager(store, client)
        _, root = await manager.get_project_sandbox("demo")
        client.sandbox.fs.files[f"{root}/scaffold.py"] = b"preserve me"
        mcp, _store, _runtime = create_server(postgres_url, manager=manager,
                                               github_app=github)

        result = await (await mcp.get_tool("open_project")).fn("demo")
        access = await (await mcp.get_tool("check_github_repository_access")).fn(result["workspace_session"])

    repo_path = f"{root}/repository"
    assert result["repository"]["verified"] is True
    assert result["repository"]["cloned_now"] is True
    assert result["workspace_path"] == repo_path
    assert client.sandbox.fs.files[f"{root}/scaffold.py"] == b"preserve me"
    assert client.sandbox.fs.files[f"{repo_path}/README.md"] == b"repo"
    assert client.sandbox.git.clone_calls[0]["username"] == "x-access-token"
    assert client.sandbox.git.clone_calls[0]["authenticated"] is True
    assert access["authenticated"] is True
    assert access["private"] is True


@pytest.mark.asyncio
async def test_runtime_command_executes_in_sandbox_project_root(tmp_path, postgres_url):
    store = ProjectStore(postgres_url)
    store.create_project("demo", "Demo")
    client = FakeClient()
    manager = DaytonaManager(store, client)
    _, path = await manager.get_project_sandbox("demo")
    result = await client.sandbox.exec("python -V", cwd=path, timeout=20)
    assert result.exit_code == 0
    assert client.sandbox.calls == [("python -V", path, 20)]


def test_create_server_exposes_standalone_tools(tmp_path, postgres_url):
    mcp, store, _runtime = create_server(postgres_url)
    assert store.list_projects() == []
    assert mcp.name == "Savira Nexus MCP"


@pytest.mark.asyncio
async def test_tool_catalog_preserves_existing_tools_and_registers_capabilities(tmp_path, postgres_url):
    mcp, _store, _runtime = create_server(postgres_url)
    tools = await mcp.list_tools()
    names = {tool.name for tool in tools}
    assert {"list_projects", "create_project", "open_project", "read_file", "execute_command",
            "create_github_repository"} <= names
    assert {
        "nexus_start_agent_session", "nexus_switch_task",
        "nexus_register_task", "nexus_create_ticket", "nexus_get_ticket",
        "nexus_get_task_control", "nexus_check_task_inbox", "nexus_reply_to_task_message",
        "nexus_release_sandbox",
    } <= names
    assert len(tools) == 147
    assert all(tool.description and isinstance(tool.parameters, dict) for tool in tools)


@pytest.mark.asyncio
async def test_sandbox_tool_views_and_delete_requires_exact_sandbox_id(tmp_path, postgres_url):
    store = ProjectStore(postgres_url)
    store.create_project("demo", "Demo")
    manager = DaytonaManager(store, FakeClient())
    mcp, _store, runtime = create_server(postgres_url, manager=manager)
    token, _ = await runtime.open("demo")
    info = await (await mcp.get_tool("get_sandbox_info")).fn(token)
    state = await (await mcp.get_tool("get_sandbox_state")).fn(token)
    resources = await (await mcp.get_tool("get_sandbox_resources")).fn(token)
    port_status = await (await mcp.get_tool("get_port_status")).fn(token, 3000)
    preview = await (await mcp.get_tool("get_application_preview")).fn(token, 3000)
    project_report = await (await mcp.get_tool("run_project")).fn(token)
    setup_report = await (await mcp.get_tool("setup_project")).fn(token)
    assert info["id"] == "sbx-1"
    assert state["state"] == "started"
    assert resources["cpu"] is None
    assert port_status["listening"] is False
    assert preview["preview_url"] is None
    assert project_report["status"] == "needs_command"
    assert setup_report["status"] == "inspected"
    with pytest.raises(ValueError, match="At least one resource"):
        await (await mcp.get_tool("configure_resources")).fn(token)
    with pytest.raises(ValueError, match="Unknown test/build process_id"):
        await (await mcp.get_tool("get_build_results")).fn(token, "unknown")
    with pytest.raises(ValueError, match="exactly match"):
        await (await mcp.get_tool("delete_sandbox")).fn(token, "wrong-id")
    with pytest.raises(ValueError, match="exactly match"):
        await (await mcp.get_tool("cleanup_project")).fn(token, "delete", "wrong-id")


@pytest.mark.asyncio
async def test_sandbox_create_list_and_delete_lifecycle(tmp_path, postgres_url):
    store = ProjectStore(postgres_url)
    store.create_project("lifecycle", "Lifecycle project")
    client = FakeClient()
    manager = DaytonaManager(store, client)
    mcp, _store, runtime = create_server(postgres_url, manager=manager)

    # Opening a registered project creates one real Daytona sandbox and stores its ID.
    token, opened = await runtime.open("lifecycle")
    assert client.created == 1
    assert opened.sandbox.id == "sbx-1"
    assert store.get_project("lifecycle")["sandbox_id"] == "sbx-1"

    # Account-wide listing calls the Daytona list method and returns sandbox metadata.
    listed = await (await mcp.get_tool("list_sandboxes")).fn(10, None)
    assert [item["id"] for item in listed] == ["sbx-1"]

    # Deletion requires the exact ID, deletes remotely, and clears the persistent mapping.
    deleted = await (await mcp.get_tool("delete_sandbox")).fn(token, "sbx-1")
    assert deleted["deleted"] is True
    assert client.sandbox.deleted is True
    project = store.get_project("lifecycle")
    assert project["sandbox_id"] is None
    assert project["workspace_path"] is None
    assert token not in runtime.sessions


@pytest.mark.asyncio
async def test_sandbox_list_validates_limit_and_state_filter(tmp_path, postgres_url):
    store = ProjectStore(postgres_url)
    manager = DaytonaManager(store, FakeClient())
    mcp, _store, _runtime = create_server(postgres_url, manager=manager)
    list_tool = (await mcp.get_tool("list_sandboxes")).fn

    with pytest.raises(ValueError, match="limit must be between 1 and 100"):
        await list_tool(0, None)
    with pytest.raises(ValueError, match="not a recognized Daytona sandbox state"):
        await list_tool(10, "not-a-state")



def test_clear_sandbox_resets_project_association_and_clone_state(tmp_path, postgres_url):
    store = ProjectStore(postgres_url)
    store.create_project("demo", "Demo", "https://github.com/acme/demo.git")
    store.set_sandbox("demo", "sbx-123", "/home/daytona/projects/demo")
    store.mark_repository_initialized("demo")
    store.clear_sandbox("demo")
    project = store.get_project("demo")
    assert project["sandbox_id"] is None
    assert project["workspace_path"] is None
    assert project["repository_initialized"] == 0


@pytest.mark.asyncio
async def test_github_app_mints_token_scoped_to_allowlisted_repo():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()).decode()
    seen = {}

    async def respond(request):
        import json
        seen["auth"] = request.headers["Authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(201, json={"token": "ephemeral-test-token"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        app = GitHubApp(app_id="123", installation_id="456", private_key=pem,
                        allowed_repositories="acme/private-repo", http_client=http)
        token = await app.repo_token("Acme/Private-Repo", write_contents=True)
    assert token == "ephemeral-test-token"
    assert seen["auth"].startswith("Bearer ")
    assert seen["body"] == {"repositories": ["private-repo"],
                            "permissions": {"contents": "write"}}


@pytest.mark.asyncio
async def test_github_app_requests_repository_creation_permission_for_fork():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()).decode()
    seen = {}

    async def respond(request):
        import json
        seen["body"] = json.loads(request.content)
        return httpx.Response(201, json={"token": "ephemeral-test-token"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        app = GitHubApp(app_id="123", installation_id="456", private_key=pem,
                        allowed_repositories="acme/private-repo", http_client=http)
        await app.repo_token("acme/private-repo", create_repositories=True)

    assert seen["body"] == {
        "repositories": ["private-repo"],
        "permissions": {"contents": "read", "repository_creation": "write"},
    }


def test_github_repository_allowlist_and_embedded_credentials_checks(monkeypatch):
    for key in (
        "GITHUB_PERSONAL_ACCESS_TOKEN", "GH_PERSONAL_ACCESS_TOKEN", "GITHUB_TOKEN", "GH_TOKEN",
    ):
        monkeypatch.delenv(key, raising=False)
    assert parse_github_repository("https://github.com/Acme/private-repo.git") == "acme/private-repo"
    assert parse_github_repository("git@github.com:Acme/private-repo.git") == "acme/private-repo"
    with pytest.raises(ValueError, match="credentials"):
        parse_github_repository("https://user:token@github.com/acme/private-repo.git")
    app = GitHubApp(app_id="1", installation_id="2", private_key="irrelevant",
                    allowed_repositories="acme/allowed")
    with pytest.raises(PermissionError):
        app.authorize_repository("acme/other")


def test_sensitive_metadata_helpers_do_not_return_secret_tokens_or_values():
    from types import SimpleNamespace

    preview = _preview_without_token(SimpleNamespace(url="https://preview/?token=embedded",
                                                    token="separate-token", sandbox_id="sbx"))
    secret = _secret_metadata(SimpleNamespace(id="secret-id", name="API_KEY", value="sensitive-value",
                                              placeholder="********", hosts=[]))
    assert preview["url"] == "https://preview/?token=embedded"
    assert "token" not in preview
    assert secret["name"] == "API_KEY"
    assert "value" not in secret



def test_configured_git_identity_requires_fastmcp_environment_variables(monkeypatch):
    monkeypatch.delenv("GIT_USERNAME", raising=False)
    monkeypatch.delenv("GIT_EMAIL", raising=False)
    with pytest.raises(RuntimeError, match="GIT_USERNAME and GIT_EMAIL"):
        configured_git_identity()

    monkeypatch.setenv("GIT_USERNAME", "Miya Sajit 19")
    with pytest.raises(RuntimeError, match="GIT_EMAIL"):
        configured_git_identity()

    monkeypatch.setenv("GIT_EMAIL", "miysajid19@gmail.com")
    assert configured_git_identity() == ("Miya Sajit 19", "miysajid19@gmail.com")

    monkeypatch.setenv("GIT_USERNAME", "bad\nname")
    with pytest.raises(ValueError, match="single line"):
        configured_git_identity()



@pytest.mark.asyncio
async def test_manager_enforces_global_running_sandbox_cap(tmp_path, postgres_url):
    store = ProjectStore(postgres_url)
    for index in range(5):
        project_id = f"existing-{index}"
        store.create_project(project_id, project_id)
        store.set_sandbox(project_id, f"sbx-{index}", f"/workspace/{project_id}")

    class CapacityClient(FakeClient):
        async def get(self, sandbox_id):
            return type("RemoteSandbox", (), {"id": sandbox_id, "state": "started"})()

    client = CapacityClient()
    store.create_project("sixth", "Sixth project")
    manager = DaytonaManager(store, client, max_running_sandboxes=5)

    with pytest.raises(RuntimeError, match="capacity reached: 5/5"):
        await manager.get_project_sandbox("sixth")
    assert client.created == 0


@pytest.mark.asyncio
async def test_workspace_session_is_rehydrated_from_postgres_by_another_runtime(postgres_url):
    store = ProjectStore(postgres_url)
    store.create_project("rehydrate", "Session rehydration")
    client = FakeClient()
    first_manager = DaytonaManager(store, client)
    _first_mcp, _first_store, first_runtime = create_server(postgres_url, manager=first_manager)

    token, opened = await first_runtime.open("rehydrate")
    saved = store.get_workspace_session(token)
    assert saved is not None
    assert saved["project_id"] == "rehydrate"
    assert saved["sandbox_id"] == opened.sandbox.id
    assert token not in str(saved)

    # A distinct runtime instance has an empty in-memory registry, like a
    # request routed to another worker or a server process after restart.
    second_manager = DaytonaManager(store, client)
    _second_mcp, _second_store, second_runtime = create_server(postgres_url, manager=second_manager)
    restored = await second_runtime.get(token, touch_activity=False)

    assert restored.project_id == "rehydrate"
    assert restored.sandbox.id == opened.sandbox.id
    assert restored.path == opened.path
    assert token in second_runtime.sessions

    await second_runtime.revoke(token)
    assert store.get_workspace_session(token) is None
    with pytest.raises(ValueError, match="Invalid or expired workspace_session"):
        await first_runtime.get(token, touch_activity=False)



@pytest.mark.asyncio
async def test_personal_access_token_authenticates_private_repository_without_app_credentials(monkeypatch):
    for key in ("GITHUB_APP_ID", "GITHUB_INSTALLATION_ID", "GITHUB_APP_PRIVATE_KEY"):
        monkeypatch.delenv(key, raising=False)
    app = GitHubApp(
        personal_access_token="ghp_test_token",
        allowed_repositories="acme/private-repo",
    )
    assert app.configured is True
    assert app.auth_mode == "personal_access_token"
    assert await app.repo_token("Acme/Private-Repo", write_contents=True) == "ghp_test_token"
    with pytest.raises(PermissionError, match="GITHUB_ALLOWED_REPOSITORIES"):
        app.authorize_repository("acme/not-allowed")


@pytest.mark.asyncio
async def test_create_github_repository_uses_pat_and_registers_project(postgres_url):
    seen = {}

    async def respond(request):
        import json
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers.get("Authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(201, json={
            "full_name": "miyasajid19/new-private-repo",
            "private": True,
            "html_url": "https://github.com/miyasajid19/new-private-repo",
            "clone_url": "https://github.com/miyasajid19/new-private-repo.git",
            "default_branch": "main",
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        store = ProjectStore(postgres_url)
        store.create_project("new-private-repo", "New private repo")
        manager = DaytonaManager(store, FakeClient())
        github = GitHubApp(personal_access_token="ghp_test_token", http_client=http)
        mcp, _store, runtime = create_server(
            postgres_url, manager=manager, github_app=github,
        )
        token, _opened = await runtime.open("new-private-repo")
        result = await (await mcp.get_tool("create_github_repository")).fn(
            token, "new-private-repo", True,
        )

    assert seen["method"] == "POST"
    assert seen["url"] == "https://api.github.com/user/repos"
    assert seen["authorization"] == "Bearer ghp_test_token"
    assert seen["body"]["private"] is True
    assert result["repository"] == "miyasajid19/new-private-repo"
    assert result["registered_to_project"] == "new-private-repo"
    assert store.get_project("new-private-repo")["repo_url"] == result["clone_url"]


@pytest.mark.asyncio
async def test_personal_access_token_falls_back_for_repo_outside_app_allowlist():
    app = GitHubApp(
        app_id="123",
        installation_id="456",
        private_key="test-private-key",
        allowed_repositories="acme/app-allowed",
        personal_access_token="ghp_fallback_token",
    )
    assert app.auth_mode_for_repository("acme/app-allowed") == "github_app"
    assert app.auth_mode_for_repository("acme/private-repo") == "personal_access_token"
    assert await app.repo_token("acme/private-repo") == "ghp_fallback_token"


def test_user_actions_require_pat_even_when_github_app_is_configured(monkeypatch):
    for key in (
        "GITHUB_PERSONAL_ACCESS_TOKEN", "GH_PERSONAL_ACCESS_TOKEN", "GITHUB_TOKEN", "GH_TOKEN",
    ):
        monkeypatch.delenv(key, raising=False)
    app = GitHubApp(
        app_id="123",
        installation_id="456",
        private_key="test-private-key",
        allowed_repositories="acme/private-repo",
        personal_access_token="ghp_user_account",
    )
    assert app.require_user_token("acme/private-repo") == "ghp_user_account"

    app_only = GitHubApp(
        app_id="123",
        installation_id="456",
        private_key="test-private-key",
        allowed_repositories="acme/private-repo",
    )
    with pytest.raises(RuntimeError, match="requires GH_TOKEN"):
        app_only.require_user_token("acme/private-repo")


def test_gh_token_takes_precedence_for_personal_account_actions(monkeypatch):
    for key in (
        "GITHUB_APP_ID", "GITHUB_INSTALLATION_ID", "GITHUB_APP_PRIVATE_KEY",
        "GITHUB_PERSONAL_ACCESS_TOKEN", "GH_PERSONAL_ACCESS_TOKEN", "GITHUB_TOKEN", "GH_TOKEN",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GH_TOKEN", "ghp_primary_user_token")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_legacy_token")
    app = GitHubApp()
    assert app.require_user_token("miyasajid19/private-repo") == "ghp_primary_user_token"


@pytest.mark.parametrize(
    "env_name",
    ("GITHUB_PERSONAL_ACCESS_TOKEN", "GH_PERSONAL_ACCESS_TOKEN", "GITHUB_TOKEN", "GH_TOKEN"),
)
def test_personal_access_token_environment_variable_aliases(monkeypatch, env_name):
    for key in (
        "GITHUB_APP_ID", "GITHUB_INSTALLATION_ID", "GITHUB_APP_PRIVATE_KEY",
        "GITHUB_PERSONAL_ACCESS_TOKEN", "GH_PERSONAL_ACCESS_TOKEN", "GITHUB_TOKEN", "GH_TOKEN",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv(env_name, "ghp_environment_token")
    app = GitHubApp()
    assert app.personal_access_token == "ghp_environment_token"
    assert app.auth_mode == "personal_access_token"
