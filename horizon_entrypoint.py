"""Horizon Deploy entrypoint; Horizon's gateway is responsible for user auth."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from urllib.parse import urlsplit

from daytona_mcp.nexus import SaviraNexusAPI
from daytona_mcp.server import create_server

logger = logging.getLogger(__name__)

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

nexus_api = SaviraNexusAPI()
if not nexus_api.base_url:
    logger.warning(
        "Savira Nexus integration disabled: SAVIRA_NEXUS_API_URL is missing "
        "from the FastMCP gateway deployment environment."
    )
elif not nexus_api.token:
    logger.warning(
        "Savira Nexus integration disabled: SAVIRA_NEXUS_MCP_TOKEN is missing "
        "from the FastMCP gateway deployment environment."
    )
else:
    logger.info(
        "Savira Nexus backend configured for host %s",
        urlsplit(nexus_api.base_url).hostname,
    )

mcp, _store, _runtime = create_server(database, nexus_api=nexus_api)
