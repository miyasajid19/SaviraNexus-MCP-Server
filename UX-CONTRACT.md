# Daytona MCP app interaction contract

## Tool panel lifecycle

- Tools that create a terminal or diff action return the matching `ui://daytona-mcp/...` app resource.
- The panel reads the tool input/result for its opaque `workspace_session`; it never asks the model to expose or copy this capability manually.
- All app-only tools validate the same session token and remain scoped to its project sandbox.

## Terminal panel

- `execute_command` starts a background command in the opened Daytona project's sandbox and returns its command ID promptly.
- The panel shows command, working directory, running/completed/error state, elapsed time, exit code, and stdout/stderr.
- Running commands refresh at a short interval; completed commands stop polling. Transient errors remain visible and retry with backoff.
- Stop targets only the selected command in the current workspace's Daytona process session.
- Output is rendered as plain text. Clear affects only the panel's local display; refresh retrieves the process output again.

## File diff panel

- Proposed changes do not modify files before acceptance.
- Each file has its own accept/reject state. Accept All and Reject All affect pending entries only.
- Applied edits may be reverted only when the current file still matches the applied content; conflicting edits are preserved.
- Deleted, created, and modified files are shown with operation labels and unified diffs.

## Layout and accessibility

- Panels adapt to narrow widths, use native buttons, visible focus, accessible live status, and text labels in addition to color.
- Long code and output scroll within their own region; updates do not steal scroll when the viewer has scrolled away from the end.
- Respect reduced motion and host light/dark theme notifications.
