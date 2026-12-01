"""The agent as an MCP client of agro/mcp_server/server.py (stage 3, step 2).

    tools = MCPTools(user="analyst")      # starts the server as a subprocess (stdio), AGRO_USER=analyst
    tools.specs()                         # the tools of the server in the function-calling format of the chat API
    tools.metrics                         # the resource agro://metrics: goes into the system prompt
    tools.func("get_field_metric")        # fn(args: dict, ctx) -> dict for the executor (FAULTS, timeouts, retries)
    tools.close()

The host knows nothing about the field data: names, descriptions and argument schemas come from tools/list,
the result schemas (outputSchema) are checked by the executor. The agent loop is synchronous, so the MCP
client runs in an event loop of its own thread. Errors of the server become the exceptions of tools.py:
"403: ..." -> Denied, "404: ..." -> NotFound, "422: ..." or a validation error of the arguments -> InvalidArgs;
a lost connection -> ToolHTTPError 503 (retried, then "unavailable"), no answer in time -> ToolTimeout.
"""

import asyncio
import os
import re
import sys
import threading
from concurrent.futures import TimeoutError as FutureTimeout

from mcp import Client, StdioServerParameters

from ..common.settings import ROOT
from .tools import Denied, InvalidArgs, NotFound, ToolHTTPError, ToolTimeout

METRICS_URI = "agro://metrics"
_PREFIX = re.compile(r"^Error executing tool \S+: ")


def server_params(user: str, version: str = "v1") -> StdioServerParameters:
    """Whose data the server shows is set here, by the host, not by the model; version = the descriptions of the
    tools (prompts/mcp/tools-<version>.json)."""
    return StdioServerParameters(command=sys.executable, args=["-m", "agro.mcp_server.server"], cwd=str(ROOT),
                                 env={**os.environ, "AGRO_USER": user, "AGRO_MCP_TOOLS": version,
                                      "PYTHONPATH": str(ROOT)})


def error_of(text: str) -> Exception:
    """The text of an isError result -> the exception the executor turns into a status."""
    msg = _PREFIX.sub("", text or "").strip()
    if msg.startswith("403"):
        return Denied(msg)
    if msg.startswith("404"):
        return NotFound(msg)
    if msg.startswith("422") or "validation error" in msg:
        return InvalidArgs(msg)
    return RuntimeError(msg or "the MCP server returned an error")


class MCPTools:
    def __init__(self, user: str = "analyst", timeout: float = 20, start_timeout: float = 60, version: str = "v1"):
        self.timeout = timeout
        self.closed = False
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.client = Client(server_params(user, version))
        try:
            self._run(self.client.__aenter__(), start_timeout)
            self.tools = {t.name: t for t in self._run(self.client.list_tools(), start_timeout).tools}
            self.metrics = self._run(self.client.read_resource(METRICS_URI), start_timeout).contents[0].text
        except BaseException:
            self.loop.call_soon_threadsafe(self.loop.stop)      # the server did not start: no thread is left behind
            raise

    def _run(self, coro, timeout: float):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    @property
    def names(self) -> list[str]:
        return list(self.tools)

    def specs(self) -> list[dict]:
        """MCP tool -> {"type": "function", "function": {...}}: the schema of the server is used as is."""
        return [{"type": "function", "function": {"name": t.name, "description": t.description or "",
                                                  "parameters": t.input_schema}} for t in self.tools.values()]

    def output_schemas(self) -> dict[str, dict]:
        return {n: t.output_schema for n, t in self.tools.items() if t.output_schema}

    def call(self, name: str, args: dict, timeout: float | None = None) -> dict:
        timeout = timeout or self.timeout
        if self.closed or not self.loop.is_running():
            raise ToolHTTPError(503, "MCP server: the connection is closed")
        try:
            r = self._run(self.client.call_tool(name, args, read_timeout_seconds=timeout), timeout + 1)
        except (FutureTimeout, TimeoutError) as e:
            raise ToolTimeout(f"{name}: no answer from the MCP server after {timeout:.0f} s") from e
        except Exception as e:            # noqa: BLE001 - the connection broke
            raise ToolHTTPError(503, f"MCP server: {type(e).__name__}: {e}") from e
        if r.is_error:
            raise error_of(" ".join(c.text for c in r.content if getattr(c, "type", "") == "text"))
        return r.structured_content or {}

    def func(self, name: str):
        def call(args: dict, ctx) -> dict:
            return self.call(name, args, ctx.settings.get("tool_timeout", self.timeout))
        call.__name__ = name
        return call

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            self._run(self.client.__aexit__(None, None, None), 10)
        except Exception:                 # noqa: BLE001 - the server may be gone already
            pass
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(5)
