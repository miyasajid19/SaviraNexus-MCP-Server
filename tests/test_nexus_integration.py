import json

import httpx
import pytest

from daytona_mcp.nexus import SaviraNexusAPI, check_required_config_files
from daytona_mcp.server import create_server


@pytest.mark.asyncio
async def test_nexus_api_registers_task_and_creates_task_scoped_ticket():
    seen = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, json.loads(await request.aread())))
        if request.url.path.endswith("/agent/tasks"):
            return httpx.Response(201, json={"id": "task-123", "sandbox_id": "sandbox-db-id"})
        return httpx.Response(201, json={"id": "ticket-456", "task_id": "task-123"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        api = SaviraNexusAPI(
            base_url="https://nexus.example",
            token="test-service-token",
            http_client=http,
        )
        task = await api.register_task(
            title="Implement API",
            description="Build the initial endpoint.",
            agent_id="agent-test",
            sandbox_external_id="daytona-sandbox-001",
            sandbox_display_name="demo sandbox",
            sandbox_workspace_path="/home/daytona/projects/demo",
        )
        ticket = await api.create_ticket(
            task_id=task["id"],
            sandbox_external_id="daytona-sandbox-001",
            title="Need configuration",
            description="Please provide the development config.",
            category="configuration_file",
            priority="high",
            requested_response_type="file",
            destination_path=".env",
        )

    assert task["id"] == "task-123"
    assert ticket["id"] == "ticket-456"
    assert seen[0][0:2] == ("POST", "/api/v1/agent/tasks")
    assert seen[0][2]["sandbox_external_id"] == "daytona-sandbox-001"
    assert seen[0][2]["sandbox_workspace_path"] == "/home/daytona/projects/demo"
    assert seen[1][0:2] == ("POST", "/api/v1/agent/tickets")
    assert seen[1][2]["task_id"] == "task-123"
    assert seen[1][2]["sandbox_external_id"] == "daytona-sandbox-001"
    assert seen[1][2]["destination_path"] == ".env"


@pytest.mark.asyncio
async def test_nexus_api_refuses_to_run_without_service_configuration():
    api = SaviraNexusAPI(base_url="", token="")
    with pytest.raises(RuntimeError, match="SAVIRA_NEXUS_API_URL"):
        await api.list_tickets(task_id="task-1", sandbox_external_id="sandbox-1")


def test_nexus_api_normalizes_gateway_url_values():
    api = SaviraNexusAPI(
        base_url="  saviranexus-api.onrender.com/  ",
        token="test-token",
    )
    assert api.base_url == "https://saviranexus-api.onrender.com"


def test_nexus_api_strips_quotes_from_gateway_url():
    api = SaviraNexusAPI(
        base_url='"https://saviranexus-api.onrender.com/"',
        token="test-token",
    )
    assert api.base_url == "https://saviranexus-api.onrender.com"


def test_nexus_api_rejects_unsupported_gateway_url_scheme():
    with pytest.raises(ValueError, match="absolute HTTP"):
        SaviraNexusAPI(base_url="ftp://saviranexus-api.onrender.com", token="test-token")


@pytest.mark.asyncio
async def test_create_server_registers_nexus_agent_tools(postgres_url):
    mcp, _store, _runtime = create_server(postgres_url)
    for name in (
        "nexus_start_agent_session",
        "nexus_switch_task",
        "nexus_check_config_files",
        "nexus_register_task",
        "nexus_create_ticket",
        "nexus_get_ticket",
        "nexus_list_task_tickets",
        "nexus_report_task_status",
        "nexus_get_task_control",
        "nexus_request_voice_session",
        "nexus_list_call_messages",
        "nexus_send_call_message",
        "nexus_check_task_inbox",
        "nexus_reply_to_task_message",
    ):
        tool = await mcp.get_tool(name)
        assert tool.name == name
        assert tool.description


@pytest.mark.asyncio
async def test_nexus_api_supports_safe_pause_control_and_call_messages():
    seen = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        seen.append((request.method, request.url.path, dict(request.url.params), body.decode()))
        if request.url.path.endswith("/control"):
            return httpx.Response(200, json={"control": "checkpoint_and_pause"})
        if request.method == "GET":
            return httpx.Response(200, json=[{"id": "message-1", "speaker": "operator"}])
        return httpx.Response(201, json={"id": "message-2", "speaker": "agent"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        api = SaviraNexusAPI(
            base_url="https://nexus.example",
            token="test-service-token",
            http_client=http,
        )
        control = await api.get_task_control(
            task_id="task-123", sandbox_external_id="sandbox-456"
        )
        inbox = await api.list_call_messages(
            call_id="call-789",
            task_id="task-123",
            sandbox_external_id="sandbox-456",
            after_id="message-0",
        )
        reply = await api.send_call_message(
            call_id="call-789",
            task_id="task-123",
            sandbox_external_id="sandbox-456",
            content="I have checkpointed.",
        )

    assert control["control"] == "checkpoint_and_pause"
    assert inbox[0]["id"] == "message-1"
    assert reply["speaker"] == "agent"
    assert seen[0][1].endswith("/tasks/task-123/control")
    assert seen[1][2]["after_id"] == "message-0"
    assert json.loads(seen[2][3]) == {"content": "I have checkpointed."}


@pytest.mark.asyncio
async def test_nexus_api_can_request_an_agent_initiated_voice_session():
    seen = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, json.loads(await request.aread())))
        return httpx.Response(201, json={"id": "call-123", "initiated_by": "agent"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        api = SaviraNexusAPI(
            base_url="https://nexus.example",
            token="test-service-token",
            http_client=http,
        )
        call = await api.request_voice_session(
            task_id="task-123",
            sandbox_external_id="sandbox-456",
            reason="Need an approval before deployment.",
        )

    assert call["initiated_by"] == "agent"
    assert seen[0][0:2] == ("POST", "/api/v1/agent/calls")
    assert seen[0][2] == {
        "task_id": "task-123",
        "sandbox_external_id": "sandbox-456",
        "reason": "Need an approval before deployment.",
    }


@pytest.mark.asyncio
async def test_config_check_reports_presence_without_reading_contents():
    from types import SimpleNamespace

    class FakeFS:
        async def list_files(self, root, depth=10):
            assert root == "/projects/demo"
            assert depth == 10
            return [
                SimpleNamespace(path="/projects/demo/.env", is_dir=False),
                SimpleNamespace(path="/projects/demo/config", is_dir=True),
                SimpleNamespace(path="/projects/demo/config/app.yaml", is_dir=False),
            ]

    sandbox = SimpleNamespace(fs=FakeFS())
    result = await check_required_config_files(
        sandbox, "/projects/demo", [".env", "config/app.yaml", "config/missing.yaml"]
    )
    assert result == {
        "present": [".env", "config/app.yaml"],
        "missing": ["config/missing.yaml"],
    }


@pytest.mark.asyncio
async def test_config_check_rejects_paths_outside_project():
    from types import SimpleNamespace

    class FakeFS:
        async def list_files(self, root, depth=10):
            raise AssertionError("Unsafe paths must be rejected before listing.")

    sandbox = SimpleNamespace(fs=FakeFS())
    with pytest.raises(ValueError, match="stay inside the project workspace"):
        await check_required_config_files(sandbox, "/projects/demo", ["../outside.env"])


@pytest.mark.asyncio
async def test_nexus_api_starts_sessions_switches_tasks_and_scopes_messages():
    seen = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        seen.append((request.method, request.url.path, dict(request.url.params), body.decode()))
        if request.url.path.endswith("/sessions/start"):
            return httpx.Response(200, json={
                "agent_id": "agent-1", "agent_session_id": "chat-session-1",
                "sandboxes": [], "tasks": [], "selection_required": True,
            })
        if request.url.path.endswith("/sessions/switch"):
            return httpx.Response(200, json={
                "agent_session_id": "chat-session-1",
                "active_task": {"id": "task-123", "status": "running"},
            })
        if request.method == "GET":
            return httpx.Response(200, json=[{
                "id": "msg-1", "task_id": "task-123",
                "speaker": "operator", "content": "Progress?",
            }])
        return httpx.Response(200, json={
            "id": "msg-2", "speaker": "agent", "content": "Homepage is done.",
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        api = SaviraNexusAPI(
            base_url="https://nexus.example", token="test-token", http_client=http
        )
        started = await api.start_agent_session(
            agent_id="agent-1", agent_session_id="chat-session-1"
        )
        selected = await api.switch_agent_task(
            agent_id="agent-1", agent_session_id="chat-session-1",
            task_id="task-123", sandbox_external_id="sandbox-456",
        )
        inbox = await api.poll_task_inbox(
            task_id="task-123", sandbox_external_id="sandbox-456",
            agent_session_id="chat-session-1", limit=5,
        )
        reply = await api.reply_to_task_message(
            task_id="task-123", sandbox_external_id="sandbox-456",
            agent_session_id="chat-session-1", content="Homepage is done.",
        )

    assert started["selection_required"] is True
    assert selected["active_task"]["id"] == "task-123"
    assert inbox[0]["content"] == "Progress?"
    assert reply["speaker"] == "agent"
    assert seen[0][0:2] == ("POST", "/api/v1/agent/sessions/start")
    assert json.loads(seen[0][3]) == {
        "agent_id": "agent-1", "agent_session_id": "chat-session-1"
    }
    assert seen[1][0:2] == ("POST", "/api/v1/agent/sessions/switch")
    assert json.loads(seen[1][3])["task_id"] == "task-123"
    assert seen[2][0:2] == ("GET", "/api/v1/agent/tasks/task-123/inbox")
    assert seen[2][2]["agent_session_id"] == "chat-session-1"
    assert seen[3][0:2] == ("POST", "/api/v1/agent/tasks/task-123/messages")
    assert seen[3][2]["agent_session_id"] == "chat-session-1"


@pytest.mark.asyncio
async def test_nexus_register_task_awaits_workspace_runtime_before_reading_sandbox():
    from types import SimpleNamespace

    registered = {}

    class FakeManager:
        store = object()

    class FakeNexusAPI:
        async def register_task(self, **kwargs):
            registered.update(kwargs)
            return {"id": "task-registered"}

    mcp, _store, runtime = create_server("unused", manager=FakeManager(), nexus_api=FakeNexusAPI())

    async def fake_get(workspace_session, *, touch_activity=True):
        assert workspace_session == "workspace-token"
        assert touch_activity is False
        return SimpleNamespace(
            project_id="testing-files",
            sandbox=SimpleNamespace(id="sandbox-123"),
            path="/home/daytona/projects/testing-files",
        )

    runtime.get = fake_get
    tool = await mcp.get_tool("nexus_register_task")
    assert tool is not None
    await tool.run({
        "workspace_session": "workspace-token",
        "title": "testing-files",
        "description": "Regression test for async workspace lookup.",
        "agent_id": "chatgpt",
    })

    assert registered == {
        "title": "testing-files",
        "description": "Regression test for async workspace lookup.",
        "agent_id": "chatgpt",
        "sandbox_external_id": "sandbox-123",
        "sandbox_display_name": "testing-files sandbox",
        "sandbox_workspace_path": "/home/daytona/projects/testing-files",
    }



@pytest.mark.asyncio
async def test_nexus_check_task_inbox_awaits_workspace_runtime_before_reading_sandbox():
    from types import SimpleNamespace

    polled = {}

    class FakeManager:
        store = object()

    class FakeNexusAPI:
        async def poll_task_inbox(self, **kwargs):
            polled.update(kwargs)
            return [{"id": "message-1", "content": "Please continue."}]

    mcp, _store, runtime = create_server(
        "unused", manager=FakeManager(), nexus_api=FakeNexusAPI()
    )

    async def fake_get(workspace_session, *, touch_activity=True):
        assert workspace_session == "workspace-token"
        assert touch_activity is False
        return SimpleNamespace(sandbox=SimpleNamespace(id="sandbox-123"))

    runtime.get = fake_get
    tool = await mcp.get_tool("nexus_check_task_inbox")
    assert tool is not None
    messages = await tool.run({
        "workspace_session": "workspace-token",
        "agent_session_id": "chat-session-1",
        "task_id": "task-123",
        "limit": 7,
    })

    assert not messages.is_error
    assert polled == {
        "task_id": "task-123",
        "sandbox_external_id": "sandbox-123",
        "agent_session_id": "chat-session-1",
        "limit": 7,
    }


def test_all_nexus_workspace_runtime_lookups_are_awaited():
    import ast
    from pathlib import Path

    source_path = Path(__file__).parents[1] / "daytona_mcp" / "nexus.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    parents = {
        child: parent
        for parent in ast.walk(tree)
        for child in ast.iter_child_nodes(parent)
    }

    unawaited = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        function = node.func
        if (
            isinstance(function, ast.Attribute)
            and function.attr == "get"
            and isinstance(function.value, ast.Name)
            and function.value.id == "runtime"
            and not isinstance(parents.get(node), ast.Await)
        ):
            unawaited.append(node.lineno)

    assert unawaited == [], (
        "Every async Nexus handler must await WorkspaceRuntime.get(); "
        f"unawaited calls at lines: {unawaited}"
    )
