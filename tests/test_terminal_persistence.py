from __future__ import annotations

import pytest

from daytona_mcp.store import ProjectStore
from daytona_mcp.terminal import (
    DaytonaTerminal,
    git_identity_config_command,
    git_identity_environment_prefix,
)


def test_git_identity_config_command_sets_global_name_and_email_safely():
    command = git_identity_config_command(("Miya Sajid 19", "miyasajid19@example.com"))
    assert command == (
        "git config --global user.name 'Miya Sajid 19' && "
        "git config --global user.email miyasajid19@example.com"
    )


def test_terminal_git_identity_prefix_sets_author_and_committer_safely():
    prefix = git_identity_environment_prefix(("Miya Sajid 19", "miyasajid19@example.com"))
    assert "export GIT_AUTHOR_NAME='Miya Sajid 19'" in prefix
    assert "export GIT_AUTHOR_EMAIL=miyasajid19@example.com" in prefix
    assert "export GIT_COMMITTER_NAME='Miya Sajid 19'" in prefix
    assert "export GIT_COMMITTER_EMAIL=miyasajid19@example.com" in prefix
    assert git_identity_environment_prefix(None) == ""


def test_terminal_git_identity_prefix_rejects_multiline_values():
    with pytest.raises(ValueError, match="single line"):
        git_identity_environment_prefix(("Miya\nSajid", "miyasajid19@example.com"))


class FakeProcess:
    def __init__(self):
        self.sessions = set()
        self.commands = {}

    async def create_session(self, session_id):
        if session_id in self.sessions:
            raise RuntimeError("409 conflict: session already exists")
        self.sessions.add(session_id)

    async def execute_session_command(self, session_id, request):
        assert session_id in self.sessions
        command_id = f"cmd-{len(self.commands) + 1}"
        self.commands[command_id] = {
            "exit_code": None,
            "stdout": "hello from Daytona\n",
            "stderr": "",
        }
        return type("Response", (), {
            "cmd_id": command_id,
            "stdout": "",
            "stderr": "",
            "exit_code": None,
        })()

    async def get_session_command(self, session_id, command_id):
        assert session_id in self.sessions
        return type("Command", (), {
            "exit_code": self.commands[command_id]["exit_code"],
        })()

    async def get_session_command_logs(self, session_id, command_id):
        assert session_id in self.sessions
        item = self.commands[command_id]
        return type("Logs", (), {
            "stdout": item["stdout"],
            "stderr": item["stderr"],
        })()

    async def send_session_command_input(self, session_id, command_id, value):
        assert value == "\u0003"


class FakeSandbox:
    def __init__(self):
        self.id = "sandbox-terminal"
        self.process = FakeProcess()


@pytest.mark.asyncio
async def test_terminal_session_and_process_rehydrate_across_runtime_instances(postgres_url):
    store = ProjectStore(postgres_url)
    store.create_project("terminal-persistence", "Terminal persistence")
    sandbox = FakeSandbox()
    token = "workspace-session-token-for-terminal-persistence"
    store.create_workspace_session(token, "terminal-persistence", sandbox.id, "/workspace")

    first_worker = DaytonaTerminal(store)
    started = await first_worker.start(
        token, sandbox, "/workspace", "python -c 'print(1)'",
        label="smoke test", project_id="terminal-persistence",
    )
    assert started["status"] == "running"
    assert store.has_active_terminal_commands("terminal-persistence") is True
    assert store.list_active_terminal_commands("terminal-persistence")[0]["process_id"] == started["process_id"]

    # A second server worker has no local session or process cache.
    second_worker = DaytonaTerminal(store)
    await second_worker.ensure_session(token, sandbox, "terminal-persistence")
    sandbox.process.commands["cmd-1"]["exit_code"] = 0

    listed = await second_worker.list_commands(token, sandbox)
    assert listed["processes"][0]["process_id"] == started["process_id"]
    assert listed["processes"][0]["status"] == "completed"
    assert store.has_active_terminal_commands("terminal-persistence") is False

    output = await second_worker.read_output(
        token, started["process_id"], sandbox, stdout_offset=0, stderr_offset=0,
    )
    assert output["status"] == "completed"
    assert output["stdout"]["text"] == "hello from Daytona\n"
    assert output["stdout"]["next_offset"] == len(b"hello from Daytona\n")
    persisted = store.get_terminal_command(token, started["process_id"])
    assert persisted["stdout"] == ""
    assert persisted["stderr"] == ""

    status = await second_worker.status(token, started["process_id"], sandbox)
    assert status["status"] == "completed"
    result = await second_worker.result(token, started["process_id"], sandbox)
    assert result["stdout"] == "hello from Daytona\n"


@pytest.mark.asyncio
async def test_terminal_process_records_are_scoped_to_workspace_session(postgres_url):
    store = ProjectStore(postgres_url)
    store.create_project("terminal-scope", "Terminal scope")
    sandbox = FakeSandbox()
    token = "workspace-session-token-for-terminal-scope"
    other_token = "workspace-session-token-for-another-scope"
    store.create_workspace_session(token, "terminal-scope", sandbox.id, "/workspace")
    store.create_workspace_session(other_token, "terminal-scope", sandbox.id, "/workspace")

    terminal = DaytonaTerminal(store)
    started = await terminal.start(
        token, sandbox, "/workspace", "echo safe",
        project_id="terminal-scope",
    )
    await terminal.ensure_session(other_token, sandbox, "terminal-scope")

    with pytest.raises(ValueError, match="Unknown or inaccessible process_id"):
        await terminal.status(other_token, started["process_id"], sandbox)
    await terminal.close()
