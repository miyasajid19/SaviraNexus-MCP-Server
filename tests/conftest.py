from __future__ import annotations

import uuid
from collections import OrderedDict
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

import psycopg
import pytest
from dotenv import load_dotenv
from psycopg import sql

from daytona_mcp.database import resolve_postgres_database


@pytest.fixture
def postgres_url():
    load_dotenv(".env")
    base_url = resolve_postgres_database()
    schema = "test_daytona_" + uuid.uuid4().hex
    with psycopg.connect(base_url, connect_timeout=10) as connection:
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    parsed = urlsplit(base_url)
    query = OrderedDict(parse_qsl(parsed.query, keep_blank_values=True))
    query["options"] = f"-c search_path={schema}"
    test_url = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query, quote_via=quote), parsed.fragment))
    try:
        yield test_url
    finally:
        with psycopg.connect(base_url, connect_timeout=10) as connection:
            connection.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))
