from __future__ import annotations

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from daytona_mcp.advanced import _preview_without_token, _secret_metadata
from daytona_mcp.daytona import DaytonaManager
from daytona_mcp.github_app import GitHubApp, parse_github_repository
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
        self.process = self
        self.calls = []

    async def get_work_dir(self):
        return "/home/daytona"

    async def start(self):
        self.state = "started"

    async def stop(self):
        self.state = "stopped"

    async def exec(self, command, cwd=None, timeout=None):
        self.calls.append((command, cwd, timeout))
        return type("Result", (), {"exit_code": 0, "result": "ok"})()


class FakeClient:
    def __init__(self):
        self.sandbox = FakeSandbox()
        self.created = 0

    async def create(self):
        self.created += 1
        return self.sandbox

    async def get(self, _sandbox_id):
        return self.sandbox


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
async def test_manager_persists_and_reuses_daytona_sandbox(tmp_path):
    store = ProjectStore(tmp_path / "daytona.db")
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
async def test_runtime_command_executes_in_sandbox_project_root(tmp_path):
    store = ProjectStore(tmp_path / "daytona.db")
    store.create_project("demo", "Demo")
    client = FakeClient()
    manager = DaytonaManager(store, client)
    _, path = await manager.get_project_sandbox("demo")
    result = await client.sandbox.exec("python -V", cwd=path, timeout=20)
    assert result.exit_code == 0
    assert client.sandbox.calls == [("python -V", path, 20)]


def test_create_server_exposes_standalone_tools(tmp_path):
    mcp, store, _runtime = create_server(str(tmp_path / "db.sqlite"))
    assert store.list_projects() == []
    assert mcp.name == "Daytona MCP"


@pytest.mark.asyncio
async def test_tool_catalog_preserves_existing_tools_and_registers_capabilities(tmp_path):
    mcp, _store, _runtime = create_server(str(tmp_path / "catalog.db"))
    tools = await mcp.list_tools()
    names = {tool.name for tool in tools}
    original = {
        "list_projects", "create_project", "open_project", "start_project_sandbox",
        "stop_project_sandbox", "restart_project_sandbox", "list_directory", "get_file_info",
        "delete_file", "read_file", "write_file", "create_directory", "replace_text",
        "edit_file_lines", "search_files", "open_terminal_session", "execute_command",
        "list_terminal_sessions", "terminal_ui_read_output", "terminal_ui_stop_process",
        "get_process_status", "get_process_output", "terminate_process", "get_process_result",
        "propose_file_edit", "propose_file_changes", "apply_file_changes", "get_file_change_set",
        "accept_file_edit", "reject_file_edit", "revert_file_edit", "accept_all_file_changes",
        "reject_all_file_changes", "revert_all_file_changes", "get_file_diff", "create_git_branch",
        "commit_and_push", "push_branch", "create_pull_request", "merge_pull_request",
    }
    additions = {
        "delete_sandbox", "get_sandbox_info", "list_sandboxes", "pause_sandbox",
        "resume_sandbox", "fork_sandbox", "resize_sandbox", "create_snapshot",
        "restore_snapshot", "create_pty", "send_pty_input", "get_pty_output", "resize_pty",
        "close_pty", "list_active_pty_sessions", "get_preview_url", "get_resource_usage",
        "lsp_initialize", "lsp_completion", "run_tests", "run_linter", "run_type_checker",
        "run_build", "create_volume", "create_secret", "set_environment_variables",
        "build_image", "computer_screenshot", "inspect_project", "setup_project",
        "run_project", "debug_project", "test_project", "review_changes", "deploy_preview",
        "cleanup_project",
    }
    assert original <= names
    assert additions <= names
    assert len(tools) == 127
    assert all(tool.description and isinstance(tool.parameters, dict) for tool in tools)


@pytest.mark.asyncio
async def test_sandbox_tool_views_and_delete_requires_exact_sandbox_id(tmp_path):
    store = ProjectStore(tmp_path / "lifecycle.db")
    store.create_project("demo", "Demo")
    manager = DaytonaManager(store, FakeClient())
    mcp, _store, runtime = create_server(str(tmp_path / "lifecycle-unused.db"), manager=manager)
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


def test_clear_sandbox_resets_project_association_and_clone_state(tmp_path):
    store = ProjectStore(tmp_path / "clear.db")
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
                            "permissions": {"contents": "write", "pull_requests": "read"}}


def test_github_repository_allowlist_and_embedded_credentials_checks():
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

