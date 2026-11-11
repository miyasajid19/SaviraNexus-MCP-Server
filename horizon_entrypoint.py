"""Horizon Deploy entrypoint; Horizon's gateway is responsible for user auth."""

from __future__ import annotations

import os
from pathlib import Path

from daytona_mcp.server import create_server


if os.environ.get("DAYTONA_MCP_HORIZON_AUTH_ENABLED", "").strip().lower() != "true":
    raise RuntimeError(
        "Before deploying this entrypoint, enable Authentication in Horizon and set "
        "DAYTONA_MCP_HORIZON_AUTH_ENABLED=true in the deployment environment."
    )

project_dir = Path(__file__).resolve().parent
# Horizon's application directory can be read-only. Use in-memory storage by
# default there; self-hosted server.py keeps its local SQLite default.
database = os.environ.get("DAYTONA_MCP_DATABASE", ":memory:")
if database != ":memory:":
    database_path = Path(database)
    if not database_path.is_absolute():
        database = str((project_dir / database_path).resolve())

mcp, _store, _runtime = create_server(database)
