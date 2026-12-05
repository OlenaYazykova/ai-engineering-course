"""Settings of the agent: config.toml [agent] over the defaults, [agent.eval] over them in the task runs.

The task runs use shorter waits ([agent.eval]): a retry after a simulated 503 does not have to wait as
long as a person would, and the faults "slow" and "timeout" must not make the task set run for hours.
"""

import os
import tomllib
from datetime import date

from ..common.settings import CACHE, DATA, ROOT

PROMPTS = ROOT / "prompts" / "agent"
AGENT_DATA = DATA / "agent"
AGENT_CACHE = CACHE / "agent"

DEFAULTS = {
    "model": "gpt4o_mini",
    "system": "v1",
    "tools": "v1",
    "mcp_tools": "v1",           # prompts/mcp/tools-<v>.json: the descriptions of the MCP tools of the field data
    "today": "",                 # "" = the real date; a fixed date makes "today" the same in every run
    "max_steps": 8,              # model calls per request
    "max_tool_calls": 12,        # tool calls per request: a model may ask for several in one step
    "max_tokens": 40_000,        # input + output tokens per request
    "max_usd": 0.02,             # cost per request
    "max_seconds": 150,          # wall time per request
    "max_repeats": 2,            # the same tool with the same arguments
    "tool_timeout": 20,          # seconds for one tool call
    "search_timeout": 120,       # search_bulletins: the reranker on CPU (~40 s for a new question)
    "retries": 2,                # extra attempts of a read-only tool after a timeout, 429 or 503
    "backoff": 1.0,              # seconds before the first retry, doubled after each one
    "answer_max_tokens": 700,
    "partial_max_tokens": 500,   # the last call that turns what was found into a partial result
    "partial_reserve_seconds": 20,   # of max_seconds, kept for that last call (tools get the rest)
    "slow_seconds": 200,         # FAULTS=slow: the tool answers after this many seconds
    "history_tokens": 3000,      # short-term memory: tokens of the earlier questions and answers of a session
}


def settings(eval_mode: bool = False) -> dict:
    with (ROOT / "config.toml").open("rb") as f:
        cfg = tomllib.load(f)
    agent = cfg.get("agent", {})
    s = DEFAULTS | {k: v for k, v in agent.items() if not isinstance(v, dict)}
    if eval_mode:
        s |= agent.get("eval", {})
    s["model"] = os.getenv("AGRO_AGENT_MODEL") or s["model"]     # e.g. the fallback model of the API on the task set
    s["model_cfg"] = cfg["models"][s["model"]]
    return s


def models() -> dict:
    """config.toml [models.*]: the clients of the models (the fallback model of the API)."""
    with (ROOT / "config.toml").open("rb") as f:
        return tomllib.load(f)["models"]


def today(s: dict) -> str:
    return s.get("today") or date.today().isoformat()
