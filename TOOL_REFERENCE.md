# Daytona MCP Tool Reference

Generated from FastMCP registrations (143 tools). The MCP `tools/list` response is authoritative for machine-readable schemas.

## `list_projects`

List configured projects and their persistent Daytona sandbox IDs.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {},
  "type": "object"
}
```

## `create_project`

Register a project. Its Daytona sandbox is created only by open_project.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "default_branch": {
      "default": "main",
      "type": "string"
    },
    "name": {
      "type": "string"
    },
    "project_id": {
      "type": "string"
    },
    "repo_url": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    }
  },
  "required": [
    "project_id",
    "name"
  ],
  "type": "object"
}
```

## `open_project`

Open/create the project's persistent Daytona sandbox; returns session token.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "project_id": {
      "type": "string"
    }
  },
  "required": [
    "project_id"
  ],
  "type": "object"
}
```

## `start_project_sandbox`

Start or create the Daytona sandbox associated with a project.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "project_id": {
      "type": "string"
    }
  },
  "required": [
    "project_id"
  ],
  "type": "object"
}
```

## `stop_project_sandbox`

Stop the project's Daytona sandbox. Daytona retains its filesystem.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "project_id": {
      "type": "string"
    }
  },
  "required": [
    "project_id"
  ],
  "type": "object"
}
```

## `restart_project_sandbox`

Restart the project's Daytona sandbox.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "project_id": {
      "type": "string"
    }
  },
  "required": [
    "project_id"
  ],
  "type": "object"
}
```

## `list_directory`

List entries in a project directory inside Daytona.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "path": {
      "default": ".",
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `get_file_info`

Get metadata for a file or directory in Daytona.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "path": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "path"
  ],
  "type": "object"
}
```

## `delete_file`

Delete an item inside the Daytona project workspace, optionally recursively.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "path": {
      "type": "string"
    },
    "recursive": {
      "default": false,
      "type": "boolean"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "path"
  ],
  "type": "object"
}
```

## `read_file`

Read UTF-8 text or selected 1-based lines from a Daytona project file.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "end_line": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "max_bytes": {
      "default": 2000000,
      "type": "integer"
    },
    "path": {
      "type": "string"
    },
    "start_line": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "path"
  ],
  "type": "object"
}
```

## `write_file`

Write or append UTF-8 text inside the Daytona project.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "content": {
      "type": "string"
    },
    "mode": {
      "default": "overwrite",
      "type": "string"
    },
    "path": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "path",
    "content"
  ],
  "type": "object"
}
```

## `create_directory`

Create a directory under the Daytona project workspace.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "path": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "path"
  ],
  "type": "object"
}
```

## `replace_text`

Replace an exact text block in a file without rewriting it manually.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "new_text": {
      "type": "string"
    },
    "old_text": {
      "type": "string"
    },
    "path": {
      "type": "string"
    },
    "replace_all": {
      "default": false,
      "type": "boolean"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "path",
    "old_text",
    "new_text"
  ],
  "type": "object"
}
```

## `edit_file_lines`

Replace an inclusive 1-based line range with new text.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "end_line": {
      "type": "integer"
    },
    "path": {
      "type": "string"
    },
    "replacement": {
      "type": "string"
    },
    "start_line": {
      "type": "integer"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "path",
    "start_line",
    "end_line",
    "replacement"
  ],
  "type": "object"
}
```

## `search_files`

Search project filenames and optionally regex-match UTF-8 file contents.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "content_pattern": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "max_results": {
      "default": 100,
      "type": "integer"
    },
    "pattern": {
      "default": "*",
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `open_terminal_session`

Open the live terminal panel for commands running in this Daytona project.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `execute_command`

Start a shell command asynchronously in Daytona. Its live output appears in the terminal panel.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "command": {
      "type": "string"
    },
    "cwd": {
      "default": ".",
      "type": "string"
    },
    "label": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "command"
  ],
  "type": "object"
}
```

## `list_terminal_sessions`

List commands owned by this open Daytona workspace for the terminal app.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `terminal_ui_read_output`

Read new command output bytes for the live Daytona terminal panel.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "max_bytes": {
      "default": 65536,
      "type": "integer"
    },
    "process_id": {
      "type": "string"
    },
    "stderr_offset": {
      "default": 0,
      "type": "integer"
    },
    "stdout_offset": {
      "default": 0,
      "type": "integer"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "process_id"
  ],
  "type": "object"
}
```

## `terminal_ui_stop_process`

Send Ctrl+C to one running Daytona command from the terminal panel.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "process_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "process_id"
  ],
  "type": "object"
}
```

## `get_process_status`

Get the status, exact command, working directory, and exit code for a Daytona command.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "process_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "process_id"
  ],
  "type": "object"
}
```

## `get_process_output`

Fetch incremental stdout and stderr output for a Daytona command.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "max_bytes": {
      "default": 65536,
      "type": "integer"
    },
    "process_id": {
      "type": "string"
    },
    "stderr_offset": {
      "default": 0,
      "type": "integer"
    },
    "stdout_offset": {
      "default": 0,
      "type": "integer"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "process_id"
  ],
  "type": "object"
}
```

## `terminate_process`

Interrupt one running command in the current Daytona workspace.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "process_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "process_id"
  ],
  "type": "object"
}
```

## `get_process_result`

Get final status and bounded output tails for a Daytona command.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "process_id": {
      "type": "string"
    },
    "tail_chars": {
      "default": 65536,
      "type": "integer"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "process_id"
  ],
  "type": "object"
}
```

## `propose_file_edit`

Show an existing file's proposed replacement as a diff; the file stays unchanged until accepted.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "file_path": {
      "type": "string"
    },
    "proposed_content": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "file_path",
    "proposed_content"
  ],
  "type": "object"
}
```

## `propose_file_changes`

Prepare create, modify, or delete changes for up to 100 files without applying them.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "changes": {
      "items": {
        "additionalProperties": true,
        "type": "object"
      },
      "type": "array"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "changes"
  ],
  "type": "object"
}
```

## `apply_file_changes`

Apply a multi-file change set immediately and open the diff panel with safe revert controls.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "changes": {
      "items": {
        "additionalProperties": true,
        "type": "object"
      },
      "type": "array"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "changes"
  ],
  "type": "object"
}
```

## `get_file_change_set`

Retrieve all proposed file changes and their current resolution states.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "change_set_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "change_set_id"
  ],
  "type": "object"
}
```

## `accept_file_edit`

Apply one pending file edit after verifying the source file has not changed.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "change_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "change_id"
  ],
  "type": "object"
}
```

## `reject_file_edit`

Reject one pending file edit without changing the project file.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "change_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "change_id"
  ],
  "type": "object"
}
```

## `revert_file_edit`

Safely undo one accepted file edit if its applied content is still present.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "change_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "change_id"
  ],
  "type": "object"
}
```

## `accept_all_file_changes`

Accept each pending change in a multi-file change set.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "change_set_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "change_set_id"
  ],
  "type": "object"
}
```

## `reject_all_file_changes`

Reject each pending change in a multi-file change set.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "change_set_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "change_set_id"
  ],
  "type": "object"
}
```

## `revert_all_file_changes`

Safely undo accepted changes in a multi-file change set.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "change_set_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "change_set_id"
  ],
  "type": "object"
}
```

## `get_file_diff`

Retrieve one proposed file change and render its diff review panel.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "change_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "change_id"
  ],
  "type": "object"
}
```

## `create_git_branch`

Create and check out a new branch in the project's GitHub checkout.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "branch": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "branch"
  ],
  "type": "object"
}
```

## `commit_and_push`

Commit selected changed paths and push the current branch to the scoped GitHub repository. The commit author is read from the FastMCP Cloud environment variables `GIT_USERNAME` and `GIT_EMAIL`; callers must not supply author identity arguments.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "files": {"items": {"type": "string"}, "type": "array"},
    "message": {"type": "string"},
    "workspace_session": {"type": "string"}
  },
  "required": ["workspace_session", "files", "message"],
  "type": "object"
}
```

## `push_branch`

Push already committed changes using a short-lived GitHub App token.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "branch": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `create_pull_request`

Open a GitHub pull request from a pushed branch. This does not merge it. Requires `GIT_USERNAME` and `GIT_EMAIL` to be configured and expects the branch commits to use that identity. GitHub attributes the PR creator to the GitHub App installation; the variables control commit author identity, not the API actor.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "base": {
      "type": "string"
    },
    "body": {
      "default": "",
      "type": "string"
    },
    "draft": {
      "default": false,
      "type": "boolean"
    },
    "head": {
      "type": "string"
    },
    "title": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "head",
    "base",
    "title"
  ],
  "type": "object"
}
```

## `merge_pull_request`

Merge a GitHub pull request when explicitly requested; branch rules still apply.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "expected_head_sha": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "merge_method": {
      "default": "squash",
      "type": "string"
    },
    "pull_number": {
      "type": "integer"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "pull_number"
  ],
  "type": "object"
}
```

## `nexus_check_config_files`

Check whether required project config files already exist in this sandbox.

This checks file metadata only and never reads or returns file contents.
Call before requesting .env or config uploads. Create a file ticket only
for paths reported as missing; after upload, check again before retrying.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "required_paths": {
      "items": {
        "type": "string"
      },
      "type": "array"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "required_paths"
  ],
  "type": "object"
}
```

## `nexus_register_task`

Register the current agent task in Savira Nexus and bind it to this exact Daytona sandbox.

Call once when starting a distinct unit of work. Save the returned task_id and
use it for every ticket and status update belonging to this task.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "agent_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "description": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "title": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "title"
  ],
  "type": "object"
}
```

## `nexus_create_ticket`

Create a human-intervention ticket in Savira Nexus for this task and sandbox.

The backend verifies that task_id belongs to the sandbox in workspace_session.
The operator is notified by Savira Nexus when notification delivery is configured.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "category": {
      "default": "general",
      "enum": [
        "configuration_file",
        "secret_required",
        "file_upload",
        "human_decision",
        "voice_requested",
        "technical_assistance",
        "general"
      ],
      "type": "string"
    },
    "description": {
      "type": "string"
    },
    "destination_path": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "priority": {
      "default": "normal",
      "enum": [
        "low",
        "normal",
        "high",
        "urgent"
      ],
      "type": "string"
    },
    "requested_response_type": {
      "default": "text",
      "enum": [
        "text",
        "file",
        "voice",
        "approval"
      ],
      "type": "string"
    },
    "task_id": {
      "type": "string"
    },
    "title": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "task_id",
    "title",
    "description"
  ],
  "type": "object"
}
```

## `nexus_get_ticket`

Check a human-intervention ticket and retrieve any text response from the operator.

Poll this tool after creating a ticket. Uploaded files are never returned here;
the response contains ticket metadata and safe text response fields only.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "task_id": {
      "type": "string"
    },
    "ticket_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "task_id",
    "ticket_id"
  ],
  "type": "object"
}
```

## `nexus_list_task_tickets`

List intervention tickets belonging to this task and current Daytona sandbox.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "task_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "task_id"
  ],
  "type": "object"
}
```

## `nexus_report_task_status`

Report the current state of this task to Savira Nexus.

The backend checks both task_id and the current Daytona sandbox before updating.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "status": {
      "enum": [
        "created",
        "running",
        "waiting_for_human",
        "waiting_for_approval",
        "pause_requested",
        "paused",
        "resume_requested",
        "completed",
        "failed",
        "cancelled"
      ],
      "type": "string"
    },
    "task_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "task_id",
    "status"
  ],
  "type": "object"
}
```

## `nexus_request_voice_session`

Request a human voice session for this task.

Savira Nexus notifies the operator and asks the agent to checkpoint and pause.
The agent must report paused before the operator can connect. A dropped call
never grants permission to resume.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "reason": {
      "default": "I need human assistance.",
      "type": "string"
    },
    "task_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "task_id"
  ],
  "type": "object"
}
```

## `nexus_get_task_control`

Poll this task's control state frequently, especially while running or during a voice session.

If control is checkpoint_and_pause, persist a checkpoint, stop launching commands,
wait for in-flight commands to finish or cancel them safely, and report status=paused
only after the process is genuinely quiescent. If control is remain_paused, do not
resume. Resume only when control is resume_after_explicit_approval; report status=running
after restoring the checkpoint. A lost call is never permission to resume.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "task_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "task_id"
  ],
  "type": "object"
}
```

## `nexus_list_call_messages`

Fetch operator messages in an active voice session. Use after_id to poll incrementally.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "after_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "call_id": {
      "type": "string"
    },
    "task_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "task_id",
    "call_id"
  ],
  "type": "object"
}
```

## `nexus_send_call_message`

Send a text response to the operator's active voice session for browser speech output.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "call_id": {
      "type": "string"
    },
    "content": {
      "type": "string"
    },
    "task_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "task_id",
    "call_id",
    "content"
  ],
  "type": "object"
}
```

## `nexus_claim_next_task`

Claim the oldest queued Savira Nexus task assigned to this Daytona sandbox.

Call this from an agent worker polling loop. A returned task is marked running;
execute its description in the returned sandbox workspace and report completed
or failed with nexus_report_task_status.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `nexus_check_task_inbox`

Consume messages sent by the operator to this running task.

Call at safe checkpoints during long-running work. Messages are atomically
consumed from this task's sandbox-scoped durable Redis queue. Returned
messages are removed from the pending queue and should be processed promptly.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "limit": {
      "default": 20,
      "type": "integer"
    },
    "task_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "task_id"
  ],
  "type": "object"
}
```

## `nexus_reply_to_task_message`

Reply to the operator in this task's dashboard conversation.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "content": {
      "type": "string"
    },
    "task_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "task_id",
    "content"
  ],
  "type": "object"
}
```

## `get_sandbox_info`

Return Daytona sandbox identity, state, resources, target, and labels.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `get_sandbox_state`

Return current and desired Daytona sandbox state.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `get_sandbox_resources`

Return the resources Daytona reports for this sandbox.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `list_sandboxes`

List Daytona sandboxes visible to the configured Daytona account.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "limit": {
      "default": 50,
      "type": "integer"
    },
    "state_filter": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    }
  },
  "type": "object"
}
```

## `pause_sandbox`

Pause the current sandbox; supported by Daytona for eligible sandbox classes.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `resume_sandbox`

Resume a paused or stopped sandbox and wait for Daytona to report it started.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `fork_sandbox`

Fork the current sandbox into a separate Daytona sandbox.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `resize_sandbox`

Resize sandbox CPU/RAM/disk/GPU using Daytona Resources; account quotas apply.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "cpu": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "disk_gib": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "gpu": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "gpu_type": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "memory_gib": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `delete_sandbox`

Permanently delete the project sandbox; confirm_sandbox_id must exactly match its ID.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "confirm_sandbox_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "confirm_sandbox_id"
  ],
  "type": "object"
}
```

## `create_snapshot`

Create a named snapshot of the current sandbox using Daytona's snapshot API.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "name": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "name"
  ],
  "type": "object"
}
```

## `list_snapshots`

List Daytona snapshots, optionally filtered by source sandbox ID.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "limit": {
      "default": 50,
      "type": "integer"
    },
    "page": {
      "default": 1,
      "type": "integer"
    },
    "source_sandbox_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    }
  },
  "type": "object"
}
```

## `get_snapshot`

Retrieve snapshot metadata by Daytona snapshot name.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "name": {
      "type": "string"
    }
  },
  "required": [
    "name"
  ],
  "type": "object"
}
```

## `get_snapshot_status`

Return current snapshot metadata/state as reported by Daytona.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "name": {
      "type": "string"
    }
  },
  "required": [
    "name"
  ],
  "type": "object"
}
```

## `restore_snapshot`

Create a new sandbox from a snapshot (SDK has no in-place restore); confirm exact name.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "confirm_snapshot_name": {
      "type": "string"
    },
    "name": {
      "type": "string"
    },
    "new_sandbox_name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "name",
    "confirm_snapshot_name"
  ],
  "type": "object"
}
```

## `delete_snapshot`

Delete a Daytona snapshot after exact-name confirmation.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "confirm_snapshot_name": {
      "type": "string"
    },
    "name": {
      "type": "string"
    }
  },
  "required": [
    "name",
    "confirm_snapshot_name"
  ],
  "type": "object"
}
```

## `create_pty`

Create an interactive PTY in a project workspace; optional command replaces the shell.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "cols": {
      "default": 100,
      "type": "integer"
    },
    "command": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "cwd": {
      "default": ".",
      "type": "string"
    },
    "rows": {
      "default": 30,
      "type": "integer"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `send_pty_input`

Send keyboard input to an active PTY owned by this workspace session.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "data": {
      "type": "string"
    },
    "pty_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "pty_id",
    "data"
  ],
  "type": "object"
}
```

## `get_pty_output`

Read buffered PTY output. Output buffer is bounded to 500,000 characters.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "max_chars": {
      "default": 65536,
      "type": "integer"
    },
    "pty_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "pty_id"
  ],
  "type": "object"
}
```

## `resize_pty`

Change interactive PTY dimensions.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "cols": {
      "type": "integer"
    },
    "pty_id": {
      "type": "string"
    },
    "rows": {
      "type": "integer"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "pty_id",
    "rows",
    "cols"
  ],
  "type": "object"
}
```

## `close_pty`

Kill and disconnect an interactive PTY created by this server.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "pty_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "pty_id"
  ],
  "type": "object"
}
```

## `list_active_pty_sessions`

List active PTYs created through this MCP server for a workspace session.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `list_ports`

Discover listening TCP ports using ss inside the sandbox; unavailable tools return an error.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `expose_port`

Request the actual Daytona preview link for a listening application port.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "port": {
      "type": "integer"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "port"
  ],
  "type": "object"
}
```

## `get_preview_url`

Retrieve a fresh Daytona preview URL for the specified port.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "port": {
      "type": "integer"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "port"
  ],
  "type": "object"
}
```

## `get_port_status`

Check whether the port is currently listening inside the sandbox.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "port": {
      "type": "integer"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "port"
  ],
  "type": "object"
}
```

## `close_port`

Expire the signed Daytona preview URL previously issued for a port.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "port": {
      "type": "integer"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "port"
  ],
  "type": "object"
}
```

## `get_application_preview`

Return listening status and the actual preview URL for an application port.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "port": {
      "type": "integer"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "port"
  ],
  "type": "object"
}
```

## `stream_logs`

Retrieve the next bounded chunk of stdout/stderr from a tracked command.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "max_bytes": {
      "default": 65536,
      "type": "integer"
    },
    "process_id": {
      "type": "string"
    },
    "stderr_offset": {
      "default": 0,
      "type": "integer"
    },
    "stdout_offset": {
      "default": 0,
      "type": "integer"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "process_id"
  ],
  "type": "object"
}
```

## `get_sandbox_logs`

Return logs for commands tracked by this MCP session; Daytona has no aggregate sandbox log API here.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "tail_chars": {
      "default": 65536,
      "type": "integer"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `get_application_logs`

Return tracked process logs; app logs require an app process created through this server.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "process_id": {
      "type": "string"
    },
    "tail_chars": {
      "default": 65536,
      "type": "integer"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "process_id"
  ],
  "type": "object"
}
```

## `get_resource_usage`

Return the latest CPU, memory, and disk metrics supplied by Daytona.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `get_cpu_usage`

Return Daytona-reported CPU count and use percentage.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `get_memory_usage`

Return Daytona-reported memory totals, use, and cache values.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `get_disk_usage`

Return Daytona-reported disk totals and use.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `get_network_usage`

Explain that this installed Daytona SDK exposes no network-usage metrics.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `lsp_initialize`

Start Daytona's LSP server for a supported language and project path.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "language_id": {
      "default": "python",
      "type": "string"
    },
    "path": {
      "default": ".",
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `lsp_completion`

Return LSP completion suggestions at a zero-based line and character position.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "character": {
      "type": "integer"
    },
    "line": {
      "type": "integer"
    },
    "path": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "path",
    "line",
    "character"
  ],
  "type": "object"
}
```

## `lsp_document_symbols`

Return LSP symbols declared in a workspace document.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "path": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "path"
  ],
  "type": "object"
}
```

## `lsp_workspace_symbols`

Search symbols in the LSP workspace.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "query": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "query"
  ],
  "type": "object"
}
```

## `lsp_shutdown`

Stop and release the workspace LSP server.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `lsp_hover`

Report unsupported hover: SDK exposes no hover method.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "character": {
      "type": "integer"
    },
    "line": {
      "type": "integer"
    },
    "path": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "path",
    "line",
    "character"
  ],
  "type": "object"
}
```

## `lsp_definition`

Report unsupported definition lookup: SDK exposes no definition method.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "character": {
      "type": "integer"
    },
    "line": {
      "type": "integer"
    },
    "path": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "path",
    "line",
    "character"
  ],
  "type": "object"
}
```

## `lsp_references`

Report unsupported reference lookup: SDK exposes no references method.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "character": {
      "type": "integer"
    },
    "line": {
      "type": "integer"
    },
    "path": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "path",
    "line",
    "character"
  ],
  "type": "object"
}
```

## `lsp_diagnostics`

Report unsupported diagnostics: SDK exposes no diagnostics method.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "path": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "path"
  ],
  "type": "object"
}
```

## `lsp_code_actions`

Report unsupported code actions: SDK exposes no code-actions method.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "character": {
      "type": "integer"
    },
    "line": {
      "type": "integer"
    },
    "path": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "path",
    "line",
    "character"
  ],
  "type": "object"
}
```

## `run_tests`

Detect common test runners or execute a caller-specified test command asynchronously.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "command": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "cwd": {
      "default": ".",
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `run_linter`

Run a detected or explicitly specified linter without modifying source files.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "command": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "cwd": {
      "default": ".",
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `run_type_checker`

Run a detected or specified type-check command asynchronously.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "command": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "cwd": {
      "default": ".",
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `run_build`

Run a detected or specified build command asynchronously.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "command": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "cwd": {
      "default": ".",
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `get_test_results`

Return final or current output for a tracked validation run.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "process_id": {
      "type": "string"
    },
    "tail_chars": {
      "default": 65536,
      "type": "integer"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "process_id"
  ],
  "type": "object"
}
```

## `get_build_results`

Return final or current output for a tracked build run.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "process_id": {
      "type": "string"
    },
    "tail_chars": {
      "default": 65536,
      "type": "integer"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "process_id"
  ],
  "type": "object"
}
```

## `analyze_test_failures`

Extract common failure lines from captured test output; it does not guess beyond output.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "process_id": {
      "type": "string"
    },
    "tail_chars": {
      "default": 65536,
      "type": "integer"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "process_id"
  ],
  "type": "object"
}
```

## `create_volume`

Create a Daytona persistent volume.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "name": {
      "type": "string"
    }
  },
  "required": [
    "name"
  ],
  "type": "object"
}
```

## `list_volumes`

List Daytona volumes visible to the configured account.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {},
  "type": "object"
}
```

## `get_volume`

Retrieve volume metadata by name.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "name": {
      "type": "string"
    }
  },
  "required": [
    "name"
  ],
  "type": "object"
}
```

## `mount_volume`

Explain that live volume mounting is unavailable; Daytona mounts volumes at sandbox creation.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "mount_path": {
      "type": "string"
    },
    "volume_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "volume_id",
    "mount_path"
  ],
  "type": "object"
}
```

## `unmount_volume`

Explain that live volume unmount is unavailable in the installed SDK.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "mount_path": {
      "type": "string"
    },
    "volume_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "volume_id",
    "mount_path"
  ],
  "type": "object"
}
```

## `delete_volume`

Delete a Daytona volume after exact-name confirmation.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "confirm_volume_name": {
      "type": "string"
    },
    "name": {
      "type": "string"
    }
  },
  "required": [
    "name",
    "confirm_volume_name"
  ],
  "type": "object"
}
```

## `get_volume_usage`

Estimate bytes beneath a project path; Daytona SDK has no volume-specific usage endpoint.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "path": {
      "default": ".",
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `set_environment_variables`

Set sandbox environment variables; values are never returned.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "variables": {
      "additionalProperties": {
        "type": "string"
      },
      "type": "object"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "variables"
  ],
  "type": "object"
}
```

## `get_environment_variables`

List variable names; values are always redacted to avoid leaking secrets.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "names": {
      "anyOf": [
        {
          "items": {
            "type": "string"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `delete_environment_variable`

Remove a sandbox environment variable by name.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "name": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "name"
  ],
  "type": "object"
}
```

## `create_secret`

Create a Daytona managed secret; response contains metadata only, never the value.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "description": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "hosts": {
      "anyOf": [
        {
          "items": {
            "type": "string"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "name": {
      "type": "string"
    },
    "value": {
      "type": "string"
    }
  },
  "required": [
    "name",
    "value"
  ],
  "type": "object"
}
```

## `list_secrets`

List managed secret metadata; SDK secret model omits plaintext secret values.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "cursor": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "limit": {
      "default": 50,
      "type": "integer"
    }
  },
  "type": "object"
}
```

## `delete_secret`

Delete a Daytona managed secret after exact ID confirmation.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "confirm_secret_id": {
      "type": "string"
    },
    "secret_id": {
      "type": "string"
    }
  },
  "required": [
    "secret_id",
    "confirm_secret_id"
  ],
  "type": "object"
}
```

## `build_image`

Build a Daytona snapshot from a base image and bounded build commands.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "base_image": {
      "type": "string"
    },
    "commands": {
      "anyOf": [
        {
          "items": {
            "type": "string"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "entrypoint": {
      "anyOf": [
        {
          "items": {
            "type": "string"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "name": {
      "type": "string"
    }
  },
  "required": [
    "name",
    "base_image"
  ],
  "type": "object"
}
```

## `list_images`

Report that Daytona SDK exposes no image registry listing API.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {},
  "type": "object"
}
```

## `get_image`

Report image lookup limitation; Daytona accepts image references during sandbox/snapshot creation.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "image": {
      "type": "string"
    }
  },
  "required": [
    "image"
  ],
  "type": "object"
}
```

## `create_sandbox_from_image`

Create a detached sandbox from an image reference and explicit resources.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "cpu": {
      "default": 2,
      "type": "integer"
    },
    "disk_gib": {
      "default": 8,
      "type": "integer"
    },
    "image": {
      "type": "string"
    },
    "memory_gib": {
      "default": 4,
      "type": "integer"
    },
    "project_id": {
      "type": "string"
    },
    "target": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "volume_mounts": {
      "anyOf": [
        {
          "items": {
            "additionalProperties": {
              "type": "string"
            },
            "type": "object"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    }
  },
  "required": [
    "image",
    "project_id"
  ],
  "type": "object"
}
```

## `configure_resources`

Configure CPU/RAM/disk using Daytona's resize operation.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "cpu": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "disk_gib": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "memory_gib": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `configure_gpu`

Request a GPU resize; actual availability is determined by Daytona's response.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "gpu": {
      "type": "integer"
    },
    "gpu_type": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "gpu"
  ],
  "type": "object"
}
```

## `configure_region`

Explain region immutability: target is selected at sandbox creation, not mutable in place.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "target": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "target"
  ],
  "type": "object"
}
```

## `computer_get_screen_size`

Get display geometry when Daytona computer-use is available and running.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `computer_screenshot`

Capture a real Daytona desktop screenshot as base64 image data when GUI support is active.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `computer_click`

Click a coordinate on the active Daytona desktop after display bounds validation.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "button": {
      "default": "left",
      "type": "string"
    },
    "double": {
      "default": false,
      "type": "boolean"
    },
    "workspace_session": {
      "type": "string"
    },
    "x": {
      "type": "integer"
    },
    "y": {
      "type": "integer"
    }
  },
  "required": [
    "workspace_session",
    "x",
    "y"
  ],
  "type": "object"
}
```

## `computer_type`

Type text using Daytona computer-use keyboard after checking GUI availability.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "text": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "text"
  ],
  "type": "object"
}
```

## `computer_keypress`

Press a key or key chord through Daytona computer-use.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "key": {
      "type": "string"
    },
    "modifiers": {
      "anyOf": [
        {
          "items": {
            "type": "string"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "key"
  ],
  "type": "object"
}
```

## `computer_scroll`

Scroll the active Daytona desktop at a validated screen coordinate.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "amount": {
      "default": 1,
      "type": "integer"
    },
    "direction": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    },
    "x": {
      "type": "integer"
    },
    "y": {
      "type": "integer"
    }
  },
  "required": [
    "workspace_session",
    "x",
    "y",
    "direction"
  ],
  "type": "object"
}
```

## `inspect_project`

Inspect project files, package manager, scripts, and likely run entry points.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `analyze_project_structure`

Return a bounded recursive project tree using Daytona filesystem listing.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "depth": {
      "default": 3,
      "type": "integer"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `setup_project`

Inspect package markers and optionally run an explicitly requested setup command.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "command": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `run_project`

Inspect the project and start a caller-specified application command.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "command": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "port": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `debug_project`

Summarize tracked process status and captured output for debugging.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "process_id": {
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "process_id"
  ],
  "type": "object"
}
```

## `test_project`

Run the test workflow and return a structured execution report.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "command": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "cwd": {
      "default": ".",
      "type": "string"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `review_changes`

Review working tree status using Daytona Git; reports changed paths only.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session"
  ],
  "type": "object"
}
```

## `deploy_preview`

Start the requested preview server and return status; call again after it binds to get URL.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "command": {
      "type": "string"
    },
    "port": {
      "type": "integer"
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "command",
    "port"
  ],
  "type": "object"
}
```

## `cleanup_project`

Stop or delete project sandbox; deletion requires exact sandbox ID confirmation.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "action": {
      "type": "string"
    },
    "confirm_sandbox_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "workspace_session": {
      "type": "string"
    }
  },
  "required": [
    "workspace_session",
    "action"
  ],
  "type": "object"
}
```

## `clone_repository`

Clone or verify the repository registered to this project, without overwriting workspace files.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "workspace_session": {"type": "string"}
  },
  "required": ["workspace_session"],
  "type": "object"
}
```

## `check_github_repository_access`

Check whether the running MCP process can authenticate to the project's registered GitHub repository. Never returns credentials.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "workspace_session": {"type": "string"}
  },
  "required": ["workspace_session"],
  "type": "object"
}
```

## `create_github_repository`

Create a new private or public GitHub repository with a Personal Access Token and register it to the currently open project. The project must not already have a registered repository.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "auto_init": {"default": true, "type": "boolean"},
    "description": {"default": "", "type": "string"},
    "name": {"type": "string"},
    "organization": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": null},
    "private": {"default": true, "type": "boolean"},
    "workspace_session": {"type": "string"}
  },
  "required": ["workspace_session", "name"],
  "type": "object"
}
```

## `fork_github_repository`

Request a GitHub fork of the repository registered to this project. Fork creation is asynchronous.

**Input schema**

```json
{
  "additionalProperties": false,
  "properties": {
    "default_branch_only": {"default": false, "type": "boolean"},
    "name": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": null},
    "organization": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": null},
    "workspace_session": {"type": "string"}
  },
  "required": ["workspace_session"],
  "type": "object"
}
```
