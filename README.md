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

## Tests

```powershell
uv run pytest -q
```

The unit tests use fake Daytona and GitHub objects with temporary SQLite databases; they do not consume Daytona credits. Live sandboxes require credentials and are not started during tests.
