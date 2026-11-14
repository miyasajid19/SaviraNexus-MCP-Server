# Daytona MCP Architecture

## Purpose and separation

This is a standalone MCP server in `E:\LocalFileServer-MCP\DaytonaMCP`. It does not import from or modify `LocalFileServer`. MCP clients connect to this server and its tools operate only inside Daytona sandboxes. Each registered project maps to one persistent sandbox and one project checkout. There is no local-device routing or local filesystem access in this service.

The sibling Local Filesystem MCP remains an independent product for the laptop. The Daytona MCP is the cloud coding/workspace option.

## Existing Local Filesystem MCP inspection

The local project is FastMCP 4.1.6 with tool modules for project/workspace selection, directories, bounded file reads/writes, targeted edits, filename search, terminal subprocesses, diff approval/revert, document extraction/PDF generation, SMTP email, image description, workspace skills, voice, notification, and MCP Apps UI. It binds HTTP `/mcp`; the current local endpoint has no authentication and must not be exposed as this service's cloud endpoint.

This standalone service reuses the user-facing concepts and tool names where useful, but its adapters call Daytona's SDK (`sandbox.fs` and `sandbox.process`) rather than local `Path` or local `subprocess`. Daytona sandboxes are persistent across stop/start according to Daytona's documentation. Both server entrypoints and all tests use PostgreSQL as the sole durable project registry. There is no alternate database backend or in-memory fallback.

## Runtime layout

- FastMCP API: project/file/diff/GitHub tools plus the sandbox, snapshot, PTY, preview, monitoring, LSP, validation, volume, secret, image, computer-use, and project workflow groups.
- `ProjectStore`: durable project metadata and sandbox IDs.
- `DaytonaManager`: official async Daytona SDK; reuse a saved sandbox, start it when stopped, create it only when none is registered, never delete it implicitly.
- Idle shutdown monitor: persist last project activity, stop inactive sandboxes after DAYTONA_IDLE_TIMEOUT_MINUTES, and protect running tracked terminal commands and recently active PTYs; stopping preserves the sandbox and its files for the next open_project.
- `SandboxWorkspace`: POSIX relative path checks, sensitive-name checks, bounded UTF-8 reads/writes, and operations through Daytona's filesystem service.
- `GitHubApp`: signs an App JWT on the MCP host, requests a temporary installation token limited to a configured repository and operation permissions, then passes that token only to the Daytona Git API or GitHub API.
- `FileEditStore`: session-scoped change proposals, unified diffs, per-file accept/reject, guarded revert, and multi-file change sets.
- `DaytonaTerminal`: starts shell commands asynchronously in Daytona process sessions, streams stdout/stderr into bounded in-memory records, tracks exit status, and scopes stop/output calls to the opened workspace token.
- `advanced.py`: registers additional official SDK-backed capabilities. PTYs, preview tokens, LSP handles, and validation records are scoped to the workspace session and remain in memory. Shutdown cancels watchers and closes PTYs/LSP handles without killing normal sandbox commands.
- The local/self-hosted `server.py` endpoint has no client authentication for direct/tunnel connections. Anyone who can reach its URL can call the tools, so the tunnel URL must be treated as a secret. The separate `horizon_entrypoint.py:mcp` entrypoint is intended for Horizon's managed Authentication, which must be enabled and restricted to the intended account.

## Capability parity and differences

The server registers 143 tools across the project/file, GitHub repository diagnostics and operations, Daytona infrastructure, workflow, and Savira Nexus task-coordination capabilities. `TOOL_REFERENCE.md` documents the full tool catalog and input schemas. The Daytona sandbox can run project scripts and tests without access to the user's Windows host or its Python virtual environments. Use dependencies installed in the sandbox or define a project image/snapshot.

The installed Daytona SDK supports snapshot and volume lifecycle APIs; volume mounts are supplied when creating a sandbox, not dynamically added to an existing one. Snapshot restoration therefore creates a new sandbox and does not replace the existing project association. The SDK supports LSP startup/completion/symbol methods but not hover, definition, references, diagnostics, or code actions. It exposes CPU, memory, and disk metrics but not network counters. Image build is represented by a Daytona snapshot; the SDK has no image registry list/get APIs. Computer interaction requires an already-running Daytona computer-use service; it does not create a desktop. Port discovery relies on `ss` being installed in the sandbox. `get_volume_usage` is an in-sandbox `du` estimate, not provider quota usage.

Host-device microphone capture and local playback/notification sounds cannot be provided by a cloud sandbox; they are machine-bound features. Email and image description need their own cloud SMTP/Cloudflare credentials and are not wired into this increment. GitHub App support is optional and requires App ID, installation ID, private key, repository allowlist, and a GitHub App installation with the documented permissions. Skills-over-MCP extension, OCR, and job PDF generation remain outside this server. Idle shutdown is implemented by the Daytona MCP monitor. Public HTTPS deployment, PostgreSQL, and Daytona/GitHub credentials are external setup requirements.

## Security and cost

- Local HTTP MCP requests have no authentication. Do not share the tunnel URL; anyone who obtains it can access tools and use configured Daytona/GitHub capabilities. For cloud deployment, use the Horizon entrypoint with Horizon Authentication enabled and restricted to the intended account.
- A caller selects a project ID and receives operations only against its associated Daytona sandbox.
- Workspace paths reject absolute paths and `..`; common environment files, credential filenames, SSH-key directory paths, and PEM files are blocked by file tools. This denylist does not constrain shell commands: an authorized terminal command can still read any file available inside its Daytona sandbox. Do not store secrets in the checked-out project or expose this server to untrusted callers.
- Sandbox deletion is available only via an explicit tool call with exact sandbox-ID confirmation; active tracked commands block deletion. Volume deletion similarly requires confirmation and scans current sandboxes for attached volume mounts.
- GitHub access fails closed for write operations unless the repository is in `GITHUB_ALLOWED_REPOSITORIES`, or that value contains `*`; installation tokens are requested for one repository at a time and are never returned from tools. Repository clone can use anonymous access only when no GitHub App configuration is present (for public repositories). Forking requires Repository creation write permission plus Contents read, and the GitHub App must be installed for the source and destination account.
- Diff proposals are in-memory and expire when the Daytona MCP process restarts. Accept/revert checks the current file contents before writing; Daytona's file API does not provide atomic compare-and-swap, so a simultaneous external write between check and write cannot be ruled out.
- Command monitor sessions are held in memory by the MCP process. Logs are retained up to a bounded size per stream; command records disappear on server restart even if a sandbox process continues.
- Idle shutdown activity and project settings are persisted in the project registry. The monitor only protects commands and PTYs tracked by this MCP process; the current runtime requires a single MCP instance or session affinity.
- Workspace session capabilities are stored in PostgreSQL as SHA-256 token hashes with project, sandbox, workspace-path, and expiry metadata. Each tool call checks the durable record, so sessions can be rehydrated after a worker change or server restart; revocation is consistent across workers. Diff proposals, terminal command records/output watchers, PTYs, previews, and validation state remain process-local. Until those are moved to shared storage or independently recoverable from Daytona, run a single MCP instance or use strict session affinity for those features.

## Verified Daytona API references

- Current Daytona Python SDK documentation identifies v0.231 and documents `AsyncDaytona.create/get`, `sandbox.start/stop`, and `sandbox.process.exec`: [Python SDK](https://www.daytona.io/docs/en/python-sdk/), [AsyncDaytona](https://www.daytona.io/docs/en/python-sdk/async/async-daytona/), [Sandbox lifecycle](https://www.daytona.io/docs/en/python-sdk/sync/sandbox/), [Process](https://www.daytona.io/docs/en/python-sdk/sync/process/).
- Daytona documents persistence of sandbox filesystem across stop/start: [Persistence](https://www.daytona.io/docs/en/persistence/).
- The file adapter uses official `fs.list_files`, `fs.get_file_info`, `fs.download_file`, `fs.upload_file`, `fs.create_folder`, and `fs.delete_file` APIs: [Async FileSystem](https://www.daytona.io/docs/en/python-sdk/async/async-file-system/).

## Current implementation boundary

This directory is the independent Daytona MCP implementation. It does not yet include cloud hosting, email/image/voice integrations, or every local feature. No Daytona or GitHub API call is made by unit tests. Interactive panels also depend on client-side MCP Apps support. External credentials and account setup are needed before live sandboxes or GitHub operations can run.
