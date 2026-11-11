# Daytona MCP

A standalone FastMCP server that works on projects inside persistent Daytona sandboxes. This folder is a sibling of `LocalFileServer`, not part of it; the local MCP remains unchanged.

## Current capabilities

- Register and list projects, then open a project to reuse or create its persistent Daytona sandbox.
- Start, stop, and restart its sandbox.
- List directories, read bounded UTF-8 text, create/write/append, replace exact text, edit line ranges, create directories, and search filenames or text patterns in the project workspace.
- Inspect metadata and delete files/directories inside the selected sandbox workspace.
- Propose single- or multi-file edits, view unified diffs, accept or reject individual changes, and safely revert applied changes from an inline MCP App.
- Watch Daytona commands live in an inline terminal panel, including the exact submitted command, sandbox working directory, running state, elapsed time, exit code, stdout/stderr, and a stop control. Commands start asynchronously, so the panel can refresh while long commands continue.
- Clone public GitHub repositories by default; clone private GitHub repositories when the optional GitHub App integration is configured.
- Create Git branches, commit selected files and push, push an existing branch, open pull requests, and merge a pull request explicitly.
- Run terminal commands and scripts inside the selected Daytona sandbox.
- Manage Daytona sandbox state, snapshots, resources, detached forks, and sandbox creation from images.
- Open multiple interactive PTYs, discover listening ports, create expiring signed previews, read process logs, and retrieve CPU/memory/disk metrics.
- Use Daytona LSP completions and symbol queries, run common tests/linters/type checks/builds, and request computer-use screenshots or input when the sandbox has a running desktop service.
- Create/list/delete Daytona volumes and managed secrets; mount existing volumes when creating a new sandbox; redact environment values in tool responses.
- Inspect, set up, run, test, debug, review, preview, and clean up projects through structured workflow tools.
- Store project-to-sandbox IDs durably in SQLite for single-instance development.
- Run without client authentication for easy local/tunnel connections.

The inline diff and terminal panels use MCP Apps resources. The connected MCP client must support MCP Apps for the interactive panels; tool results and text output remain available without the UI. The command panel displays the command and working directory as separate fields; the shell changes to that directory before running the submitted command.

See [architecture.md](architecture.md) for what is implemented and what remains before full parity with all machine-specific local tools.

## Install

```powershell
cd E:\LocalFileServer-MCP\DaytonaMCP
uv sync --extra dev
```

Create `E:\LocalFileServer-MCP\DaytonaMCP\.env` from `.env.example` and set Daytona credentials. For private GitHub repositories and Git operations, also configure a GitHub App as described below. The server loads this file even when started from another working directory. Keep it private and do not copy your local MCP's `.env` wholesale:

```dotenv
DAYTONA_API_KEY=your_daytona_api_key
DAYTONA_API_URL=https://app.daytona.io/api
DAYTONA_TARGET=us
```

### Private GitHub repositories

Create a GitHub App, install it only on the repositories this server should access, and grant repository permissions **Metadata: read**, **Contents: read/write**, and **Pull requests: read/write**. Put these values into AWS Secrets Manager and inject them into the MCP service environment (or use a protected `.env` only for local development):

```dotenv
GITHUB_APP_ID=your_app_id
GITHUB_INSTALLATION_ID=your_installation_id
GITHUB_APP_PRIVATE_KEY=your_private_key_pem
GITHUB_ALLOWED_REPOSITORIES=owner/repository,owner/another-repository
```

Set `GITHUB_ALLOWED_REPOSITORIES=*` to allow any repository accessible to this GitHub App installation. The GitHub App itself must also be installed on those repositories. This broadens the MCP server's repository access; each generated installation token is still scoped to the specific repository used by that operation. Use the literal `*` without a backslash.

The private key stays on the MCP service. The service mints short-lived GitHub installation tokens scoped to one allowlisted repository and only the operation's needed permissions. Tokens are passed to Daytona's Git API per operation; they are not embedded in the clone URL, returned to the agent, or saved as a Git remote credential. Keep the GitHub App private key in AWS Secrets Manager rather than committing it or pasting it into a chat.

The app needs Contents read/write for clone and push, and Pull requests write to create PRs. Merging a PR needs Contents write. Use `commit_and_push` for new changes or `push_branch` to publish commits already present in the sandbox; a shell `git push` does not use the MCP's temporary GitHub App token. Merge is a separate explicit tool call; repository branch protection and required reviews/checks remain enforced by GitHub.

The local server does not ask MCP clients for a token or OAuth login. Anyone who can reach the server (including anyone with an active public tunnel URL) can invoke its tools, so keep the URL private and stop the tunnel when finished. The app still limits file operations to Daytona workspaces; terminal commands run inside the selected Daytona sandbox.

### Horizon Deploy

For Horizon, deploy `horizon_entrypoint.py:mcp` (not `server.py`). In Horizon's deployment settings, enable **Authentication** and restrict access to your personal organization/account. Set `DAYTONA_MCP_HORIZON_AUTH_ENABLED=true` as a deployment environment variable; the entrypoint refuses to start without this acknowledgement. Horizon then handles the OAuth login, while the local bearer wrapper is not used. The GitHub repository being private protects the source; Horizon Authentication protects the deployed endpoint.

Add the Daytona and GitHub App credentials as Horizon deployment environment variables/secrets. Do not put them in the repository. After deployment, copy the `/mcp` endpoint URL into ChatGPT and choose **OAuth**. Horizon's managed OAuth endpoint must be compatible with your ChatGPT plan and workspace; if OAuth discovery fails, use Horizon's built-in MCP Inspector first and review the deployment logs.

For a local tunnel, run `server.py` and connect the tunnel URL with **No authentication**. Horizon deployments remain protected separately by Horizon's Authentication setting and the guarded `horizon_entrypoint.py:mcp` entrypoint.

## Run

```powershell
uv run python server.py
```

Endpoint: `http://127.0.0.1:8432/mcp` for local development. Production deployment must use HTTPS and a durable database. No Daytona sandbox is created at server startup.

**Deployment limit:** Horizon defaults `DAYTONA_MCP_DATABASE` to `:memory:` because its application directory may be read-only. Project-to-sandbox mappings, workspace sessions, pending diff proposals, and terminal command records are therefore lost when the process restarts or scales to zero. The Daytona sandboxes themselves persist, but the MCP may need projects registered again and can create duplicate sandboxes. Configure durable database storage before relying on Horizon for ongoing production work; SQLite on an ephemeral container path does not provide that durability.

## Usage

1. `list_projects`
2. `create_project(project_id, name, repo_url?)`
3. `open_project(project_id)` to get/create and start the project's sandbox
4. Use the `workspace_session` returned by `open_project` with file, search, and terminal tools
5. Stop the sandbox with `stop_project_sandbox` when finished; filesystem state persists in Daytona

For command monitoring, call `open_terminal_session` or run `execute_command`; the command starts asynchronously and its panel polls output from Daytona. The same command state and output are available through `list_terminal_sessions`, `get_process_status`, `get_process_output`, and `get_process_result`; `terminate_process` sends an interrupt. For visual file review, use `propose_file_edit` or `propose_file_changes`; the source files remain unchanged until accepted. `apply_file_changes` applies immediately but leaves guarded Revert actions in the diff panel. The panels include per-file accept/reject, bulk accept/reject, and revert controls.

## Tool catalog

The original **40 registered tools** remain available. The server also registers these tool groups:

`TOOL_REFERENCE.md` contains the description and complete JSON input schema for every registered tool, generated from the current FastMCP registration. The machine-readable MCP schema remains authoritative.

| Group | Tools |
|---|---|
| Sandbox lifecycle | `get_sandbox_info`, `get_sandbox_state`, `get_sandbox_resources`, `list_sandboxes`, `pause_sandbox`, `resume_sandbox`, `fork_sandbox`, `resize_sandbox`, `delete_sandbox` |
| Snapshots | `create_snapshot`, `list_snapshots`, `get_snapshot`, `get_snapshot_status`, `restore_snapshot`, `delete_snapshot` |
| Interactive terminals | `create_pty`, `send_pty_input`, `get_pty_output`, `resize_pty`, `close_pty`, `list_active_pty_sessions` |
| Ports and preview | `list_ports`, `expose_port`, `get_preview_url`, `get_port_status`, `close_port`, `get_application_preview` |
| Logs and metrics | `stream_logs`, `get_sandbox_logs`, `get_application_logs`, `get_resource_usage`, `get_cpu_usage`, `get_memory_usage`, `get_disk_usage`, `get_network_usage` |
| LSP | `lsp_initialize`, `lsp_completion`, `lsp_document_symbols`, `lsp_workspace_symbols`, `lsp_shutdown`, `lsp_hover`, `lsp_definition`, `lsp_references`, `lsp_diagnostics`, `lsp_code_actions` |
| Validation | `run_tests`, `run_linter`, `run_type_checker`, `run_build`, `get_test_results`, `get_build_results`, `analyze_test_failures` |
| Volumes and secrets | `create_volume`, `list_volumes`, `get_volume`, `mount_volume`, `unmount_volume`, `delete_volume`, `get_volume_usage`, `set_environment_variables`, `get_environment_variables`, `delete_environment_variable`, `create_secret`, `list_secrets`, `delete_secret` |
| Images and resources | `build_image`, `list_images`, `get_image`, `create_sandbox_from_image`, `configure_resources`, `configure_gpu`, `configure_region` |
| Computer use | `computer_screenshot`, `computer_click`, `computer_type`, `computer_keypress`, `computer_scroll`, `computer_get_screen_size` |
| Project workflows | `inspect_project`, `analyze_project_structure`, `setup_project`, `run_project`, `debug_project`, `test_project`, `review_changes`, `deploy_preview`, `cleanup_project` |

Lifecycle and infrastructure tools that delete resources require an exact confirmation value. `delete_sandbox` refuses while tracked commands are active and clears the project association only after Daytona confirms deletion. `delete_volume` requires the exact volume name. Environment variable values are always redacted; managed secrets return metadata only.

Examples:

```text
open_project(project_id="demo")
create_pty(workspace_session="…", cwd=".", rows=30, cols=100)
send_pty_input(workspace_session="…", pty_id="…", data="python -i\n")
create_snapshot(workspace_session="…", name="demo-checkpoint")
run_tests(workspace_session="…")
get_resource_usage(workspace_session="…")
```

## SDK limitations

- `restore_snapshot` creates a **new detached sandbox** from a matching snapshot. The SDK does not replace a project's current sandbox in place.
- Daytona supports live volume create/list/get/delete and volume attachment through `VolumeMount` **when creating a sandbox**. The installed SDK has no live mount/unmount operation; `mount_volume` and `unmount_volume` report this limitation. `get_volume_usage` is a `du` estimate for a sandbox path, not provider quota usage.
- The SDK has no image registry list/get endpoints. `build_image` creates a Daytona snapshot from a base image and build commands; snapshots are the exposed build artifact.
- LSP support in the installed SDK includes startup, completion, document symbols, and workspace/sandbox symbol search. Hover, definition, references, diagnostics, and code actions return an explicit unsupported response.
- Port discovery uses `ss -ltnH` inside the sandbox. It may be unavailable in a custom image. Signed preview URLs expire after one hour and can be revoked. The URL itself is a bearer link, so treat it as private and avoid sharing it with untrusted people.
- Daytona metrics include CPU, memory, and disk. The installed metrics model contains no network counters; `get_network_usage` reports unavailable.
- Computer tools work only when Daytona's computer-use service is running. The screenshot tool returns an MCP image; these tools do not create a GUI. Coordinates are checked against display dimensions when Daytona reports them.
- Test framework detection is heuristic. Caller-supplied commands run as provided inside the sandbox. These tools do not edit source code; arbitrary terminal commands remain available through `execute_command`.
- Added PTY buffers, LSP handles, validation history, and preview tokens are process-local. Run one MCP instance or use session affinity; a server restart loses those records while Daytona resources may continue running.

## Tests

```powershell
uv run pytest -q
```

The unit tests use fake Daytona and GitHub objects with temporary SQLite databases; they do not consume Daytona credits. Live sandboxes require credentials and are not started during tests.
