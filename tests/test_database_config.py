import pytest

from daytona_mcp.database import resolve_postgres_database


def test_requires_database_url():
    with pytest.raises(RuntimeError, match="PostgreSQL is required"):
        resolve_postgres_database({})


@pytest.mark.parametrize("value", ["./data/local.db", ":memory:", "mysql://db.example/app", "postgresql:///missing-host"])
def test_rejects_non_postgres_or_invalid_urls(value):
    with pytest.raises(RuntimeError, match="valid PostgreSQL connection URL"):
        resolve_postgres_database({"SAVIRA_DATABASE_URL": value})


def test_accepts_postgres_url():
    url = "postgresql://user:password@db.example:5432/savira"
    assert resolve_postgres_database({"SAVIRA_DATABASE_URL": url}) == url


def test_supports_legacy_environment_variable_name():
    url = "postgres://db.example/savira"
    assert resolve_postgres_database({"DAYTONA_MCP_DATABASE": url}) == url


def test_primary_environment_variable_takes_precedence():
    primary = "postgresql://primary.example/savira"
    alias = "postgresql://alias.example/savira"
    assert resolve_postgres_database({"SAVIRA_DATABASE_URL": primary, "DAYTONA_MCP_DATABASE": alias}) == primary
