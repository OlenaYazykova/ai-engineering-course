"""Shared setup of the tests: the database of the MCP server is built from git if it is not there yet
(`make agent-db` does the same), and the in-process server of tests/mcp runs for the user analyst."""

import os

import pytest

os.environ.setdefault("AGRO_USER", "analyst")
for _k in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "ALERT_WEBHOOK_URL"):
    os.environ[_k] = ""                            # the tests send nothing anywhere (.env does not override these)


@pytest.fixture(autouse=True)
def _trace_log_in_tmp(tmp_path, monkeypatch):
    """logs/requests.jsonl of the API goes to the temporary folder of the test, not into the project."""
    monkeypatch.setenv("AGRO_LOG_DIR", str(tmp_path / "logs"))


def pytest_sessionstart(session):
    from agro.mcp_server.db import DB, build

    if not DB.exists():
        build()
