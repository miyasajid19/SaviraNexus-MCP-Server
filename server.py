from __future__ import annotations

import logging
import os
from pathlib import Path

import uvicorn
from dotenv import load_dotenv

from daytona_mcp.server import create_server


def main() -> None:
    project_dir = Path(__file__).resolve().parent
    env_file = Path(os.environ.get("DAYTONA_MCP_ENV_FILE", project_dir / ".env"))
    if not env_file.is_absolute():
        env_file = project_dir / env_file
    load_dotenv(env_file)
    logging.getLogger("filesystem_mcp").warning(
        "Starting unauthenticated MCP. Anyone who can reach this endpoint or obtain its tunnel URL can use its tools."
    )
    host = os.environ.get("DAYTONA_MCP_HOST", "127.0.0.1")
    port = int(os.environ.get("DAYTONA_MCP_PORT", "8432"))
    # PostgreSQL is the durable source of truth when configured. Import the
    # previous local SQLite registry once (idempotently) to preserve sandbox IDs.
    database = os.environ.get("SAVIRA_DATABASE_URL") or os.environ.get(
        "DAYTONA_MCP_DATABASE", "./data/daytona-mcp.sqlite3"
    )
    legacy_sqlite = project_dir / "data" / "daytona-mcp.sqlite3"
    if "://" not in database and database != ":memory:":
        database_path = Path(database)
        if not database_path.is_absolute():
            database = str((project_dir / database_path).resolve())
    mcp, _, _runtime = create_server(
        database,
        legacy_sqlite_path=legacy_sqlite if "://" in database else None,
    )
    app = mcp.http_app(path="/mcp", transport="streamable-http", stateless_http=True)
    uvicorn.run(app, host=host, port=port, log_level=os.environ.get("LOG_LEVEL", "info").lower())


if __name__ == "__main__":
    main()
