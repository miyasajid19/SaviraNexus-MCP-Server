from __future__ import annotations

import logging
import os
from pathlib import Path

import uvicorn
from dotenv import load_dotenv

from daytona_mcp.database import resolve_postgres_database
from daytona_mcp.server import create_server

project_dir = Path(__file__).resolve().parent


def main() -> None:
    env_file = Path(os.environ.get("DAYTONA_MCP_ENV_FILE", project_dir / ".env"))
    if not env_file.is_absolute():
        env_file = project_dir / env_file
    load_dotenv(env_file)
    logging.getLogger("filesystem_mcp").warning(
        "Starting unauthenticated MCP. Anyone who can reach this endpoint or obtain its tunnel URL can use its tools."
    )
    host = os.environ.get("DAYTONA_MCP_HOST", "127.0.0.1")
    port = int(os.environ.get("DAYTONA_MCP_PORT", "8432"))
    database_url = resolve_postgres_database()
    mcp, _, _runtime = create_server(database_url)

    app = mcp.http_app(path="/mcp", transport="streamable-http", stateless_http=True)
    uvicorn.run(app, host=host, port=port, log_level=os.environ.get("LOG_LEVEL", "info").lower())


if __name__ == "__main__":
    main()
