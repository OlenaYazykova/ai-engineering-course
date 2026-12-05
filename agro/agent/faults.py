"""FAULTS: a wrapper over the tools that replaces their answer, to test what the agent does when a tool fails.

    FAULTS=timeout                       every tool: no answer in time
    FAULTS=503:search_bulletins          one tool: HTTP 503
    FAULTS=429:get_weather,schema:get_field_metric
    FAULTS=timeout,schema                every tool: the first call times out, the next ones come in a changed format

Kinds:
    timeout       the call times out (ToolTimeout at once: the wait itself is not what is tested)
    429, 503      the service answers with this HTTP status
    exception     the tool raises an unexpected error (a bug, broken data)
    slow          the tool answers after `slow_seconds`: longer than the limit of the whole request
    schema        the answer comes in a changed format: its main field is renamed ("value" -> "val")
    missing_field the main field is missing from the answer
    drop_after    the call is done, then the connection is lost: the agent gets an error, the effect stays
    model_503, model_timeout, model_403   the model itself (not a tool) answers 503 / does not answer in time /
                  answers 403 (the budget of the account) on every call: the alert and the failover of homework 4
    fallback_503, fallback_timeout   the same for the fallback model of the API (agro/api/failover.py)

A fault without a tool name applies to every tool. The same fault happens on every attempt, so a retry
does not hide it. Several kinds for the same tool (FAULTS=timeout,schema) happen one after another on its
successive calls (attempts included), and the last one stays: the run shows the retry after the timeout and
then the schema error of the next answer. Used by the task runs (the `faults` of a task) and by the variable FAULTS of the shell.
"""

import asyncio
import os

from .tools import MAIN_FIELD, ToolHTTPError, ToolTimeout, invoke

KINDS = {"timeout", "429", "503", "exception", "slow", "schema", "missing_field", "drop_after"}
MODEL_KINDS = {"model_503", "model_timeout", "model_403"}   # faults of the model, not of a tool: target "model"
FALLBACK_KINDS = {"fallback_503", "fallback_timeout"}        # of the fallback model of the API: target "fallback"


class ConnectionLost(Exception):
    """FAULTS=drop_after: the tool did its work, but its answer did not reach the agent."""


def parse(spec: str | list[str] | None) -> dict[str, str | list[str]]:
    """'503:search_bulletins,timeout' -> {'search_bulletins': '503', '*': 'timeout'};
    'timeout,schema' -> {'*': ['timeout', 'schema']} (one after another)."""
    if spec is None:
        spec = os.getenv("FAULTS", "")
    items = spec.split(",") if isinstance(spec, str) else spec
    out = {}
    for item in (x.strip() for x in items):
        if not item:
            continue
        kind, _, tool = item.partition(":")
        known = KINDS | MODEL_KINDS | FALLBACK_KINDS
        if kind not in known:
            raise ValueError(f"FAULTS: unknown kind {kind!r}; known: {', '.join(sorted(known))}")
        target = "model" if kind in MODEL_KINDS else "fallback" if kind in FALLBACK_KINDS else tool or "*"
        if target in out:
            before = out[target] if isinstance(out[target], list) else [out[target]]
            out[target] = before + [kind]
        else:
            out[target] = kind
    return out


def fault_for(faults: dict, name: str) -> str | list[str] | None:
    return faults.get(name) or faults.get("*")


def _rename(result: dict, field: str) -> dict:
    out = dict(result)
    if field in out:
        out[field[:3] if len(field) > 3 else field + "_"] = out.pop(field)
    return out


class FaultyModel:
    """The client of the model with FAULTS=model_503 / model_timeout: every call fails as the provider would."""

    def __init__(self, llm, kind: str):
        self.llm, self.kind = llm, kind

    def __getattr__(self, name):
        return getattr(self.llm, name)

    async def chat(self, messages, specs, max_tokens):
        from .llm import LLMError

        if self.kind.endswith("_timeout"):
            raise LLMError(f"the model API failed: APITimeoutError (FAULTS={self.kind})", retriable=True)
        if self.kind == "model_403":
            raise LLMError("the model API: HTTP 403: budget exceeded (FAULTS=model_403)", status=403)
        raise LLMError(f"the model API: HTTP 503: service unavailable (FAULTS={self.kind})", retriable=True, status=503)


def model_with_faults(llm, faults: dict):
    """The client of the model with the faults of the model; the failover of the API puts them on its primary and
    its fallback (agro/api/failover.py)."""
    if hasattr(llm, "with_faults"):
        return llm.with_faults(faults)
    kind = faults.get("model")
    return FaultyModel(llm, kind[-1] if isinstance(kind, list) else kind) if kind else llm


def wrap(fn, name: str, faults: dict[str, str], slow_seconds: float = 200):
    """fn(args, ctx) with the fault of this tool, if any (several: one per call, the last one stays). The wrapper is
    `async def` whatever fn is (tools.invoke)."""
    spec = fault_for(faults, name)
    if spec is None:
        return fn
    kinds = spec if isinstance(spec, list) else [spec]
    field = MAIN_FIELD.get(name, "value")
    calls = [0]

    async def faulty(args, ctx):
        kind = kinds[min(calls[0], len(kinds) - 1)]
        calls[0] += 1
        if kind == "timeout":
            raise ToolTimeout(f"{name}: no answer in time (FAULTS=timeout)")
        if kind in ("429", "503"):
            raise ToolHTTPError(int(kind), f"{name} (FAULTS={kind})")
        if kind == "exception":
            raise RuntimeError(f"{name}: unexpected error (FAULTS=exception)")
        if kind == "slow":
            await asyncio.sleep(slow_seconds)
            return await invoke(fn, args, ctx)
        result = await invoke(fn, args, ctx)
        if kind == "schema":
            return _rename(result, field)
        if kind == "missing_field":
            return {k: v for k, v in result.items() if k != field}
        if kind == "drop_after":
            raise ConnectionLost(f"{name}: the connection was lost after the call (FAULTS=drop_after)")
        return result

    return faulty
