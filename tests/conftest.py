"""Shared setup of the tests: the database of the MCP server is built from git if it is not there yet
(`make agent-db` does the same), and the in-process server of tests/mcp runs for the user analyst."""

import os

os.environ.setdefault("AGRO_USER", "analyst")


def pytest_sessionstart(session):
    from agro.mcp_server.db import DB, build

    if not DB.exists():
        build()
