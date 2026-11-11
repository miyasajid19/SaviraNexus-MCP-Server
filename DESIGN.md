---
version: alpha
colors:
  canvas: "#111318"
  panel: "#191C23"
  raised: "#20242D"
  text: "#E9EDF4"
  muted: "#A1A9B7"
  border: "#343A46"
  running: "#45C98B"
  error: "#FF6B72"
  action: "#77AAFF"
typography:
  sans:
    fontFamily: "system-ui, Segoe UI, sans-serif"
  code:
    fontFamily: "ui-monospace, SFMono-Regular, Consolas, monospace"
rounded:
  control: "7px"
  panel: "9px"
spacing:
  compact: "6px"
  standard: "10px"
  roomy: "14px"
components:
  commandPanel:
    surface: "panel"
    status: "running"
  diffLine:
    added: "#183427"
    removed: "#3A2226"
---

## Overview

These are compact MCP app panels for people reviewing code changes and watching commands inside a Daytona sandbox. They extend the Local Filesystem MCP's dark graphite terminal and diff language so the two MCPs feel familiar. The single signature is an evidence-first command header: exact command, sandbox path, elapsed time, status, and exit code remain visible above the output.

## Colors

Use graphite surfaces and muted labels to keep long logs readable. Green indicates a live/running command, blue marks neutral completion/action, red is reserved for errors and removed code. Keep diff additions and deletions as low-intensity row tints.

## Typography

Use the system UI font for controls and labels. Use a compact monospace face for commands, paths, IDs, and terminal output. Keep user-facing labels in sentence case.

## Layout

The terminal panel is a single-column console with a horizontal process selector, a stable metadata row, controls, and independently scrollable stdout/stderr. At narrow widths metadata wraps to two columns and commands wrap safely.

The diff panel puts file identity and approval state above a scrollable unified diff. Each file in a change set owns its actions; global actions remain separate.

## Elevation & Depth

Use border and surface contrast rather than shadows. Keep the panel stable while its output updates.

## Shapes

Use 7px controls and 9px panel corners. Avoid pill shapes except for compact status badges.

## Components

Status changes use text and color. Output is inserted as text, never interpreted as HTML. Polling pauses for completed commands and backs off on connection errors. Diff operations use explicit accept/reject; revert is available only after an applied change.

## Do's and Don'ts

- Do show the exact command and working directory reported for the Daytona process.
- Do preserve scroll position unless the viewer is already at the bottom.
- Do keep a visible stop control for running commands.
- Don't imply these commands run on the user's computer; they run inside Daytona.
- Don't hide errors in a generic toast or silently replace output.
