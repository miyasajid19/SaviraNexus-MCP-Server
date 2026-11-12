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


@pytest.mark.asyncio
async def test_create_server_registers_nexus_agent_tools(tmp_path):
    mcp, _store, _runtime = create_server(str(tmp_path / "nexus-tools.db"))
    for name in (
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
async def test_nexus_api_consumes_task_scoped_redis_inbox_and_replies_to_operator():
    class FakePipeline:
        def __init__(self, redis):
            self.redis = redis
            self.count = 0

        def lpop(self, key):
            self.key = key
            self.count += 1
            return self

        async def execute(self):
            assert self.key == "savira:nexus:sandbox:sandbox-456:task:task-123:inbox"
            return [self.redis.items.pop(0) if self.redis.items else None for _ in range(self.count)]

    class FakeRedis:
        def __init__(self):
            self.items = [json.dumps({
                "id": "msg-1", "task_id": "task-123",
                "speaker": "operator", "content": "Progress?"
            })]

        def pipeline(self, transaction=True):
            assert transaction is True
            return FakePipeline(self)

    seen = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        seen.append((request.method, request.url.path, dict(request.url.params), body.decode()))
        return httpx.Response(200, json={
            "id": "msg-2", "speaker": "agent", "content": "Homepage is done."
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        api = SaviraNexusAPI(
            base_url="https://nexus.example", token="test-token", http_client=http
        )
        api.redis_url = "redis://localhost:6379/0"
        api._redis = FakeRedis()
        inbox = await api.poll_task_inbox(
            task_id="task-123", sandbox_external_id="sandbox-456", limit=5
        )
        reply = await api.reply_to_task_message(
            task_id="task-123", sandbox_external_id="sandbox-456",
            content="Homepage is done."
        )

    assert inbox[0]["content"] == "Progress?"
    assert reply["speaker"] == "agent"
    assert seen[0][0] == "POST"
    assert seen[0][1] == "/api/v1/agent/tasks/task-123/messages"
    assert json.loads(seen[0][3]) == {"content": "Homepage is done."}
