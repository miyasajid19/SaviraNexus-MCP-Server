from __future__ import annotations

import os
from collections.abc import Mapping
from urllib.parse import urlsplit

POSTGRES_SCHEMES = {"postgres", "postgresql", "postgresql+psycopg"}


def resolve_postgres_database(environ: Mapping[str, str] | None = None) -> str:
    env = os.environ if environ is None else environ
    database_url = (env.get("SAVIRA_DATABASE_URL") or env.get("DAYTONA_MCP_DATABASE") or "").strip()
    if not database_url:
        raise RuntimeError("PostgreSQL is required. Set SAVIRA_DATABASE_URL in the service environment or local .env file.")
    parsed = urlsplit(database_url)
    if parsed.scheme.lower() not in POSTGRES_SCHEMES or not parsed.hostname:
        raise RuntimeError("SAVIRA_DATABASE_URL (or DAYTONA_MCP_DATABASE) must be a valid PostgreSQL connection URL.")
    return database_url
