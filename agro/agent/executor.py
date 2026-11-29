"""One tool call: arguments -> (confirmation) -> the call with a timeout and retries -> the result's schema.

execute() never raises: every failure is a text for the model that starts with ERROR / NOT DONE / DENIED
and says what to do next, and a status for the trace and the checks:

    ok              the result, as JSON
    unknown_tool    the model asked for a tool it does not have
    invalid_args    broken JSON or arguments that fail the tool's Pydantic model (the model can fix them)
    blocked         a side effect the person did not confirm: nothing was done
    needs_input     a side effect with an argument the user did not give (tools.FROM_USER): nothing was done
    denied          403: the user has no access; not retried, not to be worked around
    unavailable     a timeout, 429 or 503 of a read-only tool, still there after `retries` retries with backoff
    timeout         a timeout of a side effect (not retried: it may have happened)
    deadline        the time of the whole request ran out during the call
    error           an unexpected exception of the tool
    schema_error    the result does not match the tool's result model (a changed or missing field)
    connection_lost the side effect was done but its answer was lost (a second identical call is safe)

Retries: only tools without side effects, only after a timeout, 429 or 5xx, with a pause that doubles
(backoff, 2 x backoff, ...), never past the deadline of the request. Every attempt is in the record.
The confirmation of a side effect is asked here, in code: a prompt is a request to the model, not a check.
"""

import json
import threading
import time

from pydantic import ValidationError

from .faults import ConnectionLost
from .tools import ARGS, FROM_USER, RESULTS, SIDE_EFFECTS, Denied, ToolContext, ToolHTTPError, ToolTimeout, existing_report


class Deadline(Exception):
    pass


def call_with_timeout(fn, args, ctx, timeout: float):
    """fn(args, ctx) in a thread; ToolTimeout after `timeout` seconds."""
    box = {}

    def target():
        try:
            box["result"] = fn(args, ctx)
        except Exception as e:            # noqa: BLE001 - handed to the caller
            box["error"] = e

    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(max(timeout, 0.0))
    if t.is_alive():
        raise ToolTimeout(f"no answer after {timeout:.0f} s")
    if "error" in box:
        raise box["error"]
    return box["result"]


def _errors(e: ValidationError) -> str:
    return "; ".join(f"{'.'.join(str(x) for x in err['loc']) or 'arguments'}: {err['msg']}" for err in e.errors())


def _retryable(e: Exception) -> bool:
    return isinstance(e, ToolTimeout) or (isinstance(e, ToolHTTPError) and (e.status == 429 or e.status >= 500))


def execute(name: str, raw_args: str, funcs: dict, ctx: ToolContext, confirm=lambda name, args: False,
            deadline: float | None = None) -> dict:
    """funcs = {name: fn(args, ctx)} available to the agent (with the faults applied, if any).
    confirm(name, args) asks a person and returns True / False. deadline = time.monotonic() of the end
    of the request. Returns the record of the call: name, args, status, result (text for the model),
    attempts, ms."""
    t0 = time.monotonic()
    rec = {"name": name, "args": raw_args, "status": "", "result": "", "attempts": []}

    def done(status: str, text: str) -> dict:
        rec.update(status=status, result=text, ms=round((time.monotonic() - t0) * 1000))
        return rec

    if name not in funcs:
        return done("unknown_tool", f"ERROR: there is no tool {name!r}; available: {', '.join(funcs)}")
    try:
        parsed = json.loads(raw_args or "{}")
        args = ARGS[name].model_validate(parsed)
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
    if side_effect:
        existing = existing_report(args, ctx)
        if existing:                      # the idempotency key: the same report is not sent twice
            return done("ok", json.dumps(existing, ensure_ascii=False))
        if not confirm(name, args.model_dump(mode="json")):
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
            result = call_with_timeout(funcs[name], args, ctx, limit)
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
            time.sleep(wait)
            wait *= 2
    if last is not None and rec["attempts"][-1]["outcome"] != "ok":
        return done("unavailable", f"ERROR: {name} is unavailable ({last}) after {len(rec['attempts'])} attempts. "
                                   "Tell the user the service is unavailable now; do not invent an answer.")

    try:
        RESULTS[name].model_validate(result)
    except ValidationError as e:
        return done("schema_error", f"ERROR: the answer of {name} has an unexpected format ({_errors(e)}). Its data "
                                    "cannot be used: tell the user the data are not available now.")
    return done("ok", json.dumps(result, ensure_ascii=False, default=str))
