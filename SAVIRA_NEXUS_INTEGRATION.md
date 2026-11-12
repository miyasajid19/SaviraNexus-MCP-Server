# Savira Nexus MCP Integration

This MCP server is built on Daytona's sandbox SDK. Its official product-facing name is **Savira Nexus MCP**; Daytona remains the external sandbox provider.

## Environment

Add these variables to the private environment used by the MCP server:

```dotenv
SAVIRA_NEXUS_API_URL=https://<your-deployed-backend-domain>
SAVIRA_NEXUS_MCP_TOKEN=the-same-secret-as-SAVIRA_MCP_TOKEN-on-the-backend

```

The URL must be reachable from the MCP server host. For cloud deployment, use the deployed backend's HTTPS URL. The MCP server does not need a Redis URL: the backend exclusively owns the existing Cloud Redis connection configured as SAVIRA_REDIS_URL.

The service token is only sent from this MCP server to Savira Nexus Backend in the `X-Savira-Nexus-MCP-Token` header. It is never returned in tool output and must not be exposed in client-side application code.

**Network security:** The MCP endpoint itself does not currently enforce client authentication. Keep it bound to localhost. Do not expose it with an unrestricted public tunnel. If remote access is required, protect the tunnel with zrok `--basic-auth` or an approved OAuth/access-grant policy before sharing its URL.

## Agent workflow

1. Call `open_project` and retain its `workspace_session`.
2. Call `nexus_register_task` once for each distinct unit of agent work.
3. Save the returned `task_id`.
4. Before asking for project configuration, call `nexus_check_config_files` with the required relative paths. It checks metadata only and never reads secret contents.
5. Reuse files reported as present. Create a `requested_response_type="file"` ticket only for paths reported as missing.
6. Poll `nexus_get_ticket` or `nexus_list_task_tickets` until the upload is transferred, then call `nexus_check_config_files` again before retrying the project.
7. Call `nexus_report_task_status` as the task moves through its lifecycle.
8. During execution, call `nexus_check_task_inbox` at safe checkpoints. Respond with `nexus_reply_to_task_message`, then continue the original task.

Task registration also records the project workspace path returned by the active `workspace_session`. Each later request derives the sandbox ID from that same session. The backend verifies the task ID, sandbox ID, and workspace association together. A ticket created for one task cannot be retrieved using a different task or sandbox.

For file requests, provide `requested_response_type="file"` and an explicit relative `destination_path` such as `.env` or `config/service.pem`. The operator uploads the file through Savira Nexus Dashboard or Mobile. The agent should check for existing files first and must not create a new upload ticket simply because a new task/session has started. Savira Nexus Backend then uses its Daytona SDK credentials to transfer the bytes directly into the registered sandbox. Sensitive paths are added to the project's `.gitignore` when necessary, and uploaded files receive restrictive permissions. The backend stores only file metadata and a content hash; it does not persist the file contents.

The polling tools return ticket metadata, transfer status, and human text responses only. Uploaded file contents are never returned through MCP.

## Current limitations

- The backend must be reachable and both service-token values must match.
- Background push requires VAPID public/private keys and a contact URI in the backend environment, plus HTTPS and notification permission on the client. Without those settings, the durable in-app inbox and live event stream still work while the app is open.
- Agent tools do not force an AI client to resume a completed conversation; the agent must poll while its orchestration turn is active or receive a subsequent interaction.
- Voice sessions provide safe pause coordination, durable text transcripts, browser-native continuous speech recognition, automatic speech playback for new agent messages, and barge-in that cancels playback when operator speech is recognized. This is a browser speech bridge, not a raw-audio full-duplex WebRTC transport. A provider-backed streaming speech runtime is still separate work and requires an explicit provider choice and credentials.
- Existing Daytona tools are otherwise unchanged.

## Local development endpoint

The local server can be started from this directory with `uv run python server.py`. Its current development endpoint is `http://127.0.0.1:8432/mcp`; it loads the Daytona provider credentials and Savira Nexus service URL/token from this directory's private `.env` file. The configured API URL currently points to the loopback backend on port 8011, so this MCP server and backend must run on the same PC.

The HTTP MCP server currently binds to loopback and is unauthenticated at the transport layer. Keep it on `127.0.0.1`; do not expose port 8432 through a public tunnel until bearer authentication is enforced at the MCP transport layer. The Savira Nexus backend service token still protects the MCP-to-backend API calls.


## Cooperative interruption and voice-message tools

The Nexus MCP integration now also registers:

- `nexus_request_voice_session`: request human assistance from the agent side. The backend alerts the operator and asks the task to checkpoint and pause before connecting.
- `nexus_get_task_control`: poll the task control state. On `checkpoint_and_pause`, save a checkpoint and stop all task execution before reporting `paused`. On `remain_paused`, do not resume. Only `resume_after_explicit_approval` permits restoring the checkpoint and reporting `running`.
- `nexus_list_call_messages`: retrieve operator messages for the active call, optionally using an `after_id` cursor.
- `nexus_send_call_message`: send the agent's text response to the active voice session; the mobile/dashboard client can speak it using browser TTS.

The backend rejects call connection until the agent acknowledges its pause. The operator must explicitly request resume after the call; disconnects never imply approval or resume. Call message endpoints validate task and sandbox ownership on every request.


## Per-task interactive message queue

The backend owns the existing Cloud Redis connection through SAVIRA_REDIS_URL. The Daytona MCP server does not connect to Redis directly and does not need a Redis environment variable.

The UI sends a message to POST /api/v1/tasks/{task_id}/messages. FastAPI validates the task and its Daytona sandbox, records the conversation event for the UI, and pushes the message into the sandbox-and-task-specific Redis queue. The backend exposes an authenticated agent inbox polling endpoint.

nexus_check_task_inbox is implemented inside Daytona MCP but calls the authenticated backend endpoint GET /api/v1/agent/tasks/{task_id}/inbox. The backend validates the task/sandbox binding and atomically consumes messages from the matching Redis queue. The queue key includes both the sandbox external ID and task ID, so one task or sandbox cannot consume another task's messages. Messages returned by the tool are consumed; the agent should process and reply promptly with nexus_reply_to_task_message. Replies are recorded by the backend so they appear in the UI conversation.

The agent should check its inbox between bounded work units (for example, after completing a page, test run, or build step). This is cooperative checkpoint polling: it does not preempt a currently executing model call or blocking terminal command, and it does not wake a dormant ChatGPT conversation. Redis persistence should be enabled in the Redis deployment so queued messages survive process restarts.
