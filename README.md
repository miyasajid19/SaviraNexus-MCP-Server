# Savira Nexus MCP

The agent-facing MCP server for Savira Nexus. It connects AI agents to the Savira Nexus Backend and provides project tools backed by persistent Daytona sandboxes. Daytona is the external sandbox provider; it is not the product or MCP server name. This folder is a sibling of `LocalFileServer`, not part of it; the local MCP remains unchanged.

## Current capabilities

- Register and list projects, then open a project to reuse or create its persistent Daytona sandbox.
- Start, stop, and restart its sandbox.
- List directories, read bounded UTF-8 text, create/write/append, replace exact text, edit line ranges, create directories, and search filenames or text patterns in the project workspace.
- Inspect metadata and delete files/directories inside the selected sandbox workspace.
- Propose single- or multi-file edits, view unified diffs, accept or reject individual changes, and safely revert applied changes from an inline MCP App.
- Watch Daytona commands live in an inline terminal panel, including the exact submitted command, sandbox working directory, running state, elapsed time, exit code, stdout/stderr, and a stop control. Commands start asynchronously, so the panel can refresh while long commands continue.
- Clone public GitHub repositories by default; clone private GitHub repositories when a GitHub App or Personal Access Token is configured.
- Explicitly clone or verify the registered GitHub repository, and check whether the running MCP deployment can authenticate to it.
- Create private or public GitHub repositories, clone/fork allowed repositories, create branches, commit selected files and push, open pull requests, and merge a pull request explicitly.
- Run terminal commands and scripts inside the selected Daytona sandbox.
- Manage Daytona sandbox state, snapshots, resources, detached forks, and sandbox creation from images.
- Open multiple interactive PTYs, discover listening ports, create expiring signed previews, read process logs, and retrieve CPU/memory/disk metrics.
- Use Daytona LSP completions and symbol queries, run common tests/linters/type checks/builds, and request computer-use screenshots or input when the sandbox has a running desktop service.
- Create/list/delete Daytona volumes and managed secrets; mount existing volumes when creating a new sandbox; redact environment values in tool responses.
- Inspect, set up, run, test, debug, review, preview, and clean up projects through structured workflow tools.
- Store project-to-sandbox IDs and task history in PostgreSQL for local and production runtimes.
- Run without client authentication for easy local/tunnel connections.

The inline diff and terminal panels use MCP Apps resources. The connected MCP client must support MCP Apps for the interactive panels; tool results and text output remain available without the UI. The command panel displays the command and working directory as separate fields; the shell changes to that directory before running the submitted command.

See [architecture.md](architecture.md) for what is implemented and what remains before full parity with all machine-specific local tools.

## Install

```powershell
cd E:\LocalFileServer-MCP\DaytonaMCP
uv sync --extra dev
```

Create `E:\LocalFileServer-MCP\DaytonaMCP\.env` from `.env.example` and set Daytona credentials. For private GitHub repositories and Git operations, configure either a GitHub App or a Personal Access Token as described below. The server loads this file even when started from another working directory. Keep it private and do not copy your local MCP's `.env` wholesale:

```dotenv
DAYTONA_API_KEY=your_daytona_api_key
DAYTONA_API_URL=https://app.daytona.io/api
DAYTONA_TARGET=us
DAYTONA_MAX_RUNNING_SANDBOXES=5
DAYTONA_IDLE_TIMEOUT_MINUTES=15
DAYTONA_IDLE_CHECK_INTERVAL_SECONDS=30
SAVIRA_DATABASE_URL=postgresql://USER:PASSWORD@HOST:5432/DATABASE
```

Set `DAYTONA_API_URL` to `https://app.daytona.io/api` without surrounding quotes in deployment environment settings. The server strips a matching pair of accidental outer quotes and rejects malformed URLs before making a Daytona request.

The MCP enforces a global running-sandbox cap with DAYTONA_MAX_RUNNING_SANDBOXES (5 by default). The cap is checked before creating or restarting a sandbox; when capacity is full, the agent must reuse an existing sandbox or wait until one stops. The count covers sandboxes registered in the shared Daytona project registry.

Project sandboxes automatically stop after the configured idle period (15 minutes by default). DAYTONA_IDLE_TIMEOUT_MINUTES controls the inactivity window; set it to 20 for twenty minutes or 0 to disable auto-stop. DAYTONA_IDLE_CHECK_INTERVAL_SECONDS controls how often the monitor checks (30 seconds by default). Sandbox filesystem, terminal, and other workspace operations reset the timer; Savira Nexus task-queue and ticket polling do not. Running tracked terminal commands and PTYs with recent input/output prevent shutdown; an idle PTY does not keep a sandbox alive forever. Auto-stop uses Daytona's reversible stop operation, not deletion: the sandbox ID, workspace path, repository checkout, and files are preserved, and the next open_project starts that same sandbox again.

### Private GitHub repositories

Create a GitHub App and install it on the source repositories and destination account. Grant **Metadata: read**, **Contents: read/write**, and **Pull requests: read/write**. To create forks, also grant **Repository creation: write**. Put these values into AWS Secrets Manager and inject them into the MCP service environment (or use a protected `.env` only for local development):

```dotenv
GITHUB_APP_ID=your_app_id
GITHUB_INSTALLATION_ID=your_installation_id
GITHUB_APP_PRIVATE_KEY=your_private_key_pem
GITHUB_ALLOWED_REPOSITORIES=owner/repository,owner/another-repository
```

Set `GITHUB_ALLOWED_REPOSITORIES=*` to allow any repository accessible to this GitHub App installation. The GitHub App itself must also be installed on those repositories. This broadens the MCP server's repository access; each generated installation token is still scoped to the specific repository used by that operation. Use the literal `*` without a backslash.

A fine-grained Personal Access Token can be configured alongside the GitHub App. Set `GH_TOKEN` (preferred) or one of the supported aliases `GITHUB_PERSONAL_ACCESS_TOKEN`, `GH_PERSONAL_ACCESS_TOKEN`, or `GITHUB_TOKEN`. `GH_TOKEN` takes precedence when more than one alias is present. Give the token access to the target repositories and the required permissions: **Contents: read/write** for push, **Pull requests: write** for PR creation and merge, and **Repository creation: write** for creating repositories. `GITHUB_ALLOWED_REPOSITORIES` is optional and enforced with PAT-only authentication. When both an App and PAT are configured, the App remains available for app-scoped operations, while user-attributed push, PR, and merge operations explicitly use the PAT. GitHub attributes those actions to the personal account that owns the token. Never commit the token or paste it into chat.

The private key stays on the MCP service. For app-scoped operations, the service mints short-lived GitHub installation tokens scoped to one allowlisted repository and only the operation's needed permissions. For user-attributed push, PR, and merge operations, the service uses `GH_TOKEN` (or its supported PAT alias). Credentials are passed per operation; they are not embedded in clone URLs, returned to the agent, or saved as Git remote credentials. Keep the GitHub App private key and PAT in a secrets manager rather than committing them or pasting them into a chat.

Configure the commit author identity in the **MCP server environment** (for local runs, the server loads these values from its project `.env` file; for hosted deployments, inject them as service environment variables):

```dotenv
GIT_USERNAME=Your GitHub display name
GIT_EMAIL=your-verified-github-email@example.com
```

`commit_and_push` passes `GIT_USERNAME` and `GIT_EMAIL` as the Git commit author/committer identity. `push_branch`, `create_pull_request`, and `merge_pull_request` authenticate with `GH_TOKEN`, so GitHub attributes the push, PR creator, and merger to the personal account that owns that token rather than the GitHub App. GitHub does not let the PR API set a separate author email; the PR actor is determined by the token. Use an email verified by GitHub (or the account's GitHub noreply address) for commits to link them to your profile. Terminal commands started through `execute_command` also receive these values as `GIT_AUTHOR_*` and `GIT_COMMITTER_*` environment variables, so shell-created commits use the same identity.

Use `check_github_repository_access(workspace_session)` to verify the credentials and repository access in the running MCP process without exposing secret values. Use `create_github_repository(workspace_session, name)` to create a new private repository with the PAT and register it to the current project. `clone_repository(workspace_session)` explicitly clones or verifies the registered repo. If the workspace already has files, the repo is placed in a `repository` subdirectory so the existing content is preserved; the MCP session then targets that checkout. `open_project` also performs this verification automatically. Use `fork_github_repository(workspace_session)` to request a GitHub fork; GitHub creates forks asynchronously. Register the returned clone URL as a new project and open it before editing. The GitHub App needs the permissions required by the app-scoped operations it performs, such as repository metadata/content access and fork creation. The personal token needs Contents read/write for push, Pull requests write for PR creation and merge, and Repository creation write plus Contents read for forks if those are performed with the PAT. Use `commit_and_push` for selected new changes or `push_branch` for already-created commits; these MCP operations use `GH_TOKEN` for pushes. Merge is a separate explicit tool call; repository branch protection and required reviews/checks remain enforced by GitHub.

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

**Deployment note:** Both server.py and horizon_entrypoint.py require a PostgreSQL connection URL. Startup fails if it is missing or is not a PostgreSQL URL; there is no alternate database or in-memory fallback. Set SAVIRA_DATABASE_URL in the local .env or deployment secrets. DAYTONA_MCP_DATABASE is supported as a compatibility alias, with SAVIRA_DATABASE_URL taking precedence.

## Usage

1. `list_projects`
2. `create_project(project_id, name, repo_url?)`
3. `open_project(project_id)` to get/create and start the project's sandbox
4. Use the `workspace_session` returned by `open_project` with file, search, and terminal tools
5. Stop the sandbox with `stop_project_sandbox` when finished; filesystem state persists in Daytona

For command monitoring, call `open_terminal_session` or run `execute_command`; the command starts asynchronously and its panel polls output from Daytona. The same command state and output are available through `list_terminal_sessions`, `get_process_status`, `get_process_output`, and `get_process_result`; `terminate_process` sends an interrupt. For visual file review, use `propose_file_edit` or `propose_file_changes`; the source files remain unchanged until accepted. `apply_file_changes` applies immediately but leaves guarded Revert actions in the diff panel. The panels include per-file accept/reject, bulk accept/reject, and revert controls.

## Tool catalog

The MCP registers **147 tools**: the original project and file tools, Daytona infrastructure and workflow tools, GitHub repository diagnostics and operations, and Savira Nexus task-coordination tools. `TOOL_REFERENCE.md` lists the current tool descriptions and input schemas.

The original **40 registered tools** remain available. The server also registers these tool groups:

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

## Savira Nexus agent integration

The MCP server exposes Savira Nexus tools for chat-scoped agent sessions, explicit task switching, and human intervention:

- nexus_start_agent_session is called at the start of each new chat. It returns available sandboxes, selectable tasks, task ownership, and a new chat session ID.
- nexus_switch_task is called only after the user chooses or explicitly switches tasks. It checkpoints and pauses the previous task, activates the selected task, and returns a workspace session for its sandbox.
- Inbox polling and task replies require the current agent session ID; the backend rejects access to any task that is not active in that session.
- Sandbox ownership is exclusive: one active agent session per sandbox. Switching tasks or pausing a task does not release the sandbox. A different agent must wait until the owner completes all tasks in that sandbox or explicitly calls `nexus_release_sandbox`.
- Explicit release checkpoints an unfinished active task as paused and preserves the Daytona filesystem. The next agent can select a task bound to that sandbox and continue from the existing files. The deprecated `take_over` flag never bypasses the sandbox lock.
- The generic `open_project` tool checks Savira Nexus ownership before opening an already-registered sandbox; occupied sandboxes should be entered through the owning session's task-selection flow.
- The five-running-sandbox cap remains enforced by Daytona MCP's local manager; it is not yet a cross-instance, account-wide reservation service.


- `nexus_register_task` binds an agent task to the sandbox in the active `workspace_session`.
- `nexus_create_ticket` creates a task-scoped human-intervention request.
- `nexus_get_ticket` retrieves ticket status and any human text response.
- `nexus_list_task_tickets` lists interventions for one task.
- `nexus_report_task_status` reports task lifecycle changes.

Configure `SAVIRA_NEXUS_API_URL` and `SAVIRA_NEXUS_MCP_TOKEN` in the MCP server environment. The token must match `SAVIRA_MCP_TOKEN` in Savira Nexus Backend. It is used only for server-to-server requests and is never returned to the agent. See [SAVIRA_NEXUS_INTEGRATION.md](SAVIRA_NEXUS_INTEGRATION.md) for the full workflow and environment setup.

Each tool derives the current Daytona sandbox ID from the open workspace session. The backend independently validates the task/sandbox pairing, so a ticket from one sandbox cannot be read or modified through another sandbox session. Agent responses contain safe ticket metadata and text only; uploaded file contents are not exposed through MCP.

Ticket polling is deliberately separate from the MCP request that creates the ticket. The agent can poll while its orchestration turn remains active. Savira Nexus cannot force an arbitrary AI client to resume after that client has already completed its turn.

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

The unit tests use fake Daytona and GitHub objects and isolated PostgreSQL schemas; they do not consume Daytona credits. Live sandboxes require credentials and are not started during tests.


## Persistent project registry

Set SAVIRA_DATABASE_URL in .env or the deployment environment to a PostgreSQL connection URL. PostgreSQL is mandatory for both local and hosted server entrypoints. DAYTONA_MCP_DATABASE is accepted as a compatibility alias, but SAVIRA_DATABASE_URL takes precedence. Daytona MCP uses its own daytona_mcp_projects and daytona_mcp_tasks tables to avoid collisions with SaviraNexus application tables. There is no alternate database backend or fallback.
