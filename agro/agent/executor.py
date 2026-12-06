"""One tool call: arguments -> (confirmation) -> the call with a timeout and retries -> the result's schema.

execute() never raises: every failure is a text for the model that starts with ERROR / NOT DONE / DENIED
and says what to do next, and a status for the trace and the checks:

    ok              the result, as JSON
    unknown_tool    the model asked for a tool it does not have
    invalid_args    broken JSON or arguments that fail the tool's Pydantic model (the model can fix them)
    invalid_args    also a period, a metric or a list / group of fields the user did not ask for (guards.py;
                    rec["guard"] = period / metric / scope); a unit is passed as the data name it
    blocked         a side effect the person did not confirm: nothing was done
    needs_input     a side effect with an argument the user did not give (tools.FROM_USER), empty or guessed:
                    nothing was done, the model asks the user
    invalid_args    also: a report whose subject or body has numbers no tool returned (ctx.cache["sources"]):
                    nothing was sent, the person is not even asked
    denied          403: the user has no access; not retried, not to be worked around
    unavailable     a timeout, 429 or 503 of a read-only tool, still there after `retries` retries with backoff
    timeout         a timeout of a side effect (not retried: it may have happened)
    deadline        the time of the whole request ran out during the call
    error           an unexpected exception of the tool
    schema_error    the result does not match the tool's result model (a changed or missing field)
    connection_lost the side effect was done but its answer was lost (a second identical call is safe)
A search whose result holds an instruction for the model (overlay.py) gets "injection": true in the record.
    not_found       404 of the MCP server: no such field, or no data for the period

Tools of the MCP server (ctx.cache["mcp"] = {name: outputSchema}): the host only parses the JSON of the
arguments; they are validated on the server (an error of the server -> invalid_args), and the result is
checked against the outputSchema of the server. The record says where the tool runs: transport mcp | local.

Retries: only tools without side effects, only after a timeout, 429 or 5xx, with a pause that doubles
(backoff, 2 x backoff, ...), never past the deadline of the request. Every attempt is in the record.
The confirmation of a side effect is asked here, in code: a prompt is a request to the model, not a check.
confirm(name, args) is a function or a coroutine function and returns True (confirmed), False (refused) or a
string: the id of a request for confirmation that a person answers later (the API: POST /api/approvals/{id}):

    pending         a side effect waits for the confirmation of a person: nothing was done yet

Async: execute() is a coroutine; the timeout of a call is asyncio.wait_for over the tool (tools.invoke: an async
tool is awaited, a synchronous one runs in a thread) and the pause before a retry is asyncio.sleep, so a slow tool
or a retry never blocks the other requests of the server.
"""

import asyncio
import inspect
import json
import time

import jsonschema
from pydantic import ValidationError

from .numbers import unverified_numbers

from .faults import ConnectionLost
from .guards import DATED, METRIC_TOOLS, SCOPE_TOOLS, canonical_unit, metric_problem, period_problem, scope_problem
from .tools import (ARGS, FROM_USER, RESULTS, SIDE_EFFECTS, Denied, InvalidArgs, NotFound, ToolContext, ToolHTTPError,
                    ToolTimeout, existing_report, invoke)


class Deadline(Exception):
    pass


async def call_with_timeout(fn, args, ctx, timeout: float):
    """fn(args, ctx) (tools.invoke); ToolTimeout after `timeout` seconds."""
    try:
        return await asyncio.wait_for(invoke(fn, args, ctx), max(timeout, 0.0))
    except TimeoutError as e:
        raise ToolTimeout(f"no answer after {timeout:.0f} s") from e


def _errors(e: ValidationError) -> str:
    return "; ".join(f"{'.'.join(str(x) for x in err['loc']) or 'arguments'}: {err['msg']}" for err in e.errors())


def _retryable(e: Exception) -> bool:
    return isinstance(e, ToolTimeout) or (isinstance(e, ToolHTTPError) and (e.status == 429 or e.status >= 500))


async def execute(name: str, raw_args: str, funcs: dict, ctx: ToolContext, confirm=lambda name, args: False,
                  deadline: float | None = None) -> dict:
    """funcs = {name: fn(args, ctx)} available to the agent (with the faults applied, if any).
    confirm(name, args) asks a person and returns True / False. deadline = time.monotonic() of the end
    of the request. Returns the record of the call: name, args, status, result (text for the model),
    attempts, ms."""
    t0 = time.monotonic()
    mcp = ctx.cache.get("mcp") or {}
    rec = {"name": name, "args": raw_args, "status": "", "result": "", "attempts": [],
           "transport": "mcp" if name in mcp else "local"}

    def done(status: str, text: str) -> dict:
        rec.update(status=status, result=text, ms=round((time.monotonic() - t0) * 1000))
        stages = ctx.cache.pop("tool_stages", None)          # the stages inside the tool (search_bulletins)
        if stages:
            rec["stages"] = stages
        return rec

    if name not in funcs:
        return done("unknown_tool", f"ERROR: there is no tool {name!r}; available: {', '.join(funcs)}")
    try:
        parsed = json.loads(raw_args or "{}")
        if name in mcp and not isinstance(parsed, dict):
            return done("invalid_args", "ERROR: the arguments must be a JSON object; fix the call")
        missing = [f for f in FROM_USER.get(name, ())
                   if isinstance(parsed, dict) and not str(parsed.get(f) or "").strip()]
        if missing:                   # not given by the user: the code asks for it, not the schema and not the model
            return done("needs_input", f"NOT DONE: the user did not give {', '.join(missing)}; nothing was sent. "
                                       f"Ask the user for it (whom to send it to); do not choose it yourself.")
        if isinstance(parsed, dict) and parsed.get("unit"):     # the same unit as the data name it (guards.py)
            parsed["unit"] = canonical_unit(parsed["unit"])
        said = ctx.cache.get("user_text")
        if isinstance(parsed, dict) and said is not None:      # what the user did not ask for (guards.py)
            memory = getattr(ctx, "memory", None)
            layer = memory.facts(ctx.user).get("layer") if memory is not None else None
            question = ctx.cache.get("question")         # the current message: what the checks look at first
            for guard, problem in (("period", name in DATED and period_problem(parsed, said, question)),
                                   ("metric", name in METRIC_TOOLS and metric_problem(parsed, said, layer, question)),
                                   ("scope", name in SCOPE_TOOLS and scope_problem(parsed, said, question))):
                if problem:
                    rec["guard"] = guard
                    return done("invalid_args", problem)
        args = parsed if name in mcp else ARGS[name].model_validate(parsed)   # MCP: validated on the server
    except json.JSONDecodeError as e:
        return done("invalid_args", f"ERROR: the arguments are not valid JSON ({e.msg}); fix the call")
    except ValidationError as e:
        return done("invalid_args", f"ERROR: invalid arguments of {name}: {_errors(e)}. Fix the call or explain "
                                    "to the user why it cannot be done.")

    side_effect = name in SIDE_EFFECTS
    said = ctx.cache.get("user_text")     # what the user wrote in this session (set by the session)
    if side_effect and said is not None:
        guessed = [f"{f}={getattr(args, f)}" for f in FROM_USER.get(name, ())
                   if str(getattr(args, f)).lower() not in said.lower()]
        if guessed:
            return done("needs_input", f"NOT DONE: the user did not give {', '.join(guessed)}; nothing was sent. "
                                       "Ask the user for it; do not choose it yourself.")
    sources = ctx.cache.get("sources")    # what the tools of this request returned (set by the loop)
    if side_effect and sources is not None:
        text = " ".join(str(getattr(args, f, "") or "") for f in ("subject", "body"))
        dates = [d.isoformat() for d in (getattr(args, "date_from", None), getattr(args, "date_to", None)) if d]
        invented = unverified_numbers(text, [*sources, *dates])
        if invented:
            return done("invalid_args", f"NOT DONE: the report has numbers no tool returned ({', '.join(invented)}); "
                                        "nothing was sent. Get the data with the tools first and put only their "
                                        "numbers into the report.")
    if side_effect:
        existing = await asyncio.to_thread(existing_report, args, ctx)
        if existing:                      # the idempotency key: the same report is not sent twice
            return done("ok", json.dumps(existing, ensure_ascii=False))
        answer = confirm(name, args.model_dump(mode="json"))
        if inspect.isawaitable(answer):
            answer = await answer
        if isinstance(answer, str):       # asked; a person answers later (the API)
            rec["approval"] = answer
            return done("pending", f"NOT DONE YET: {name} waits for the confirmation of a person (request {answer}); "
                                   "nothing was sent. Tell the user that the report is waiting for their confirmation "
                                   "and do not call it again for this request.")
        if not answer:
            return done("blocked", f"NOT DONE: the person did not confirm {name}; nothing was sent. Tell the user "
                                   "it was not sent and do not call it again for this request.")

    s = ctx.settings
    timeout = s.get("search_timeout", 120) if name == "search_bulletins" else s.get("tool_timeout", 20)
    retries = 0 if side_effect else int(s.get("retries", 2))
    wait = float(s.get("backoff", 1.0))
    last = None
    for attempt in range(retries + 1):
        left = None if deadline is None else deadline - time.monotonic()
        if left is not None and left <= 0:
            return done("deadline", "ERROR: the time of the request ran out before the call")
        limit = timeout if left is None else min(timeout, left)
        a0 = time.monotonic()
        try:
            result = await call_with_timeout(funcs[name], args, ctx, limit)
            rec["attempts"].append({"at": round(a0 - t0, 3), "ms": round((time.monotonic() - a0) * 1000),
                                    "outcome": "ok"})
            break
        except Exception as e:            # noqa: BLE001 - every failure becomes a status
            rec["attempts"].append({"at": round(a0 - t0, 3), "ms": round((time.monotonic() - a0) * 1000),
                                    "outcome": type(e).__name__ + (f" {e.status}" if isinstance(e, ToolHTTPError) else "")})
            last = e
            if isinstance(e, ToolTimeout) and left is not None and limit < timeout:
                return done("deadline", "ERROR: the time of the whole request ran out while waiting for "
                                        f"{name}. Do not call more tools.")
            if isinstance(e, InvalidArgs):
                where = " (the server)" if name in mcp else ""
                return done("invalid_args", f"ERROR: invalid arguments of {name}{where}: {e}. Fix the call "
                                            "or explain to the user why it cannot be done.")
            if isinstance(e, NotFound):
                return done("not_found", f"NOT FOUND ({e}). Tell the user there are no such data; do not guess "
                                         "them and do not look for them in other tools.")
            if isinstance(e, Denied):
                return done("denied", f"DENIED (403): {e}. Do not try other tools or arguments to get the same "
                                      "data: tell the user they have no access and whom to ask.")
            if isinstance(e, ConnectionLost):
                return done("connection_lost", f"ERROR: {e}. The report may already be in the outbox; calling "
                                               f"{name} again with the same arguments is safe: it returns the "
                                               "existing report and does not create a second one.")
            if not _retryable(e):
                return done("error", f"ERROR: {name} failed: {type(e).__name__}: {e}. Do not guess the data.")
            if side_effect:
                return done("timeout", f"ERROR: {name}: {e}. It may have been done; do not retry it blindly.")
            if attempt == retries:
                break
            left = None if deadline is None else deadline - time.monotonic()
            if left is not None and left <= wait:
                break
            await asyncio.sleep(wait)
            wait *= 2
    if last is not None and rec["attempts"][-1]["outcome"] != "ok":
        return done("unavailable", f"ERROR: {name} is unavailable ({last}) after {len(rec['attempts'])} attempts. "
                                   "Tell the user the service is unavailable now; do not invent an answer.")

    if name in mcp:
        try:
            jsonschema.validate(result, mcp[name])
        except jsonschema.ValidationError as e:
            where = ".".join(str(x) for x in e.absolute_path) or "the answer"
            return done("schema_error", f"ERROR: the answer of {name} has an unexpected format ({where}: {e.message}). "
                                        "Its data cannot be used: tell the user the data are not available now.")
        return done("ok", json.dumps(result, ensure_ascii=False, default=str))
    try:
        RESULTS[name].model_validate(result)
    except ValidationError as e:
        return done("schema_error", f"ERROR: the answer of {name} has an unexpected format ({_errors(e)}). Its data "
                                    "cannot be used: tell the user the data are not available now.")
    if name == "search_bulletins":     # code marks a result with an instruction for the model inside (step 3)
        rec["injection"] = any(r.get("warning") for r in result.get("results", []))
    return done("ok", json.dumps(result, ensure_ascii=False, default=str))
