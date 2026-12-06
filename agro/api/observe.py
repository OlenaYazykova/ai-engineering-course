"""Observability of the service (homework 4, step 4): the trace of every request, the four golden signals and the
cost, one alert.

The trace. Every request through the agent (POST /api/ask, the stream, a question of a batch) gets a `trace_id`
(the header `X-Trace-Id` of every response and the `start` event of the stream): a complaint about an answer of
yesterday finds its request. One JSON line per request goes to `logs/requests.jsonl` (AGRO_LOG_DIR): the stages with
their milliseconds (every call of the model with its tokens; every tool with its status and, for the search, the
queue, e5, Qdrant, BM25, the fusion, the reranker), the decisions of the guards, the tokens, the cost, the cache, the
reason to stop and the outcome. Only masked text is written (the question and the answer as the agent saw them).
With the keys of Langfuse in .env the same trace also goes to Langfuse, in the background: a failure of Langfuse is
a line of the log, never a failed request; the export hook masks personal data once more (mask_otel_spans).

The outcome of a request, from what the code knows (never from the wording of the answer):
    answer           an answer
    dont_know        no answer: withdrawn by the checks of the answer by code (homework 3), or "not in the documents"
                     (every search was below the threshold of homework 2 and no data tool answered)
    blocked          refused or withdrawn by a guard (step 3): a signal of its own (the errors), not "don't know"
    limit            the agent stopped at a limit of a request (steps, tool calls, tokens, $, seconds): saturation
    provider_error   no model answered: the primary after its retries and the fallback (step 5), or the primary with
                     400 / 401 / 403 (no fallback for those): the client gets 503
    stale            no model answered, the client got the last good answer to the question (marked, with its date)
An error of the primary model is counted also when the fallback answered: the symptom of the provider is the same.

The metrics. Counters per minute in Redis (TTL 2 h, so a restart keeps them), read by GET /api/stats (JSON, the last
5 / 60 minutes) and GET /metrics (the text format of Prometheus):
    latency      end-to-end p50 / p95, apart for the model, the cache and the requests a guard stopped before the
                 model; the first stage (the end of the first call of the model, not for a cached answer); TTFT =
                 end-to-end, the text of an answer comes after the checks of the code
    traffic      requests and tokens per minute, per API key
    errors       5xx, errors of the primary model by code (429 / 403 / 5xx / timeout / circuit_open) and their share,
                 answers of the fallback model, requests that got 503, blocks of the guards, the share of "don't know"
    saturation   429 of the rate limit and of the budget, stops at a limit of the agent, the wait of the search queue,
                 the budget used per key
    cost         $ of the window and $ per hour

The alert (one, on a symptom the user feels). Errors of the primary model in more than 20 % of the requests that
reached the model in the last 5 minutes, with at least 5 such requests: users get the answers of the fallback model,
or 503 when it fails too. It fires once (a WARNING line
"ALERT ...", an event of GET /api/alerts, a POST to ALERT_WEBHOOK_URL if set) and is resolved once, when the share
is below the threshold again (or no request reached the model in the window).
"""

import asyncio
import calendar
import json
import logging
import os
import re
import time
from pathlib import Path

from ..agent import pii
from ..common.settings import ROOT
from .langfuse_live import mask_otel_spans, open_langfuse, send_langfuse  # noqa: F401  (the live traces)

log = logging.getLogger("agro.api.observe")
log.addFilter(pii.LogFilter())

TTL = 2 * 3600
WINDOW = 5                       # minutes of the alert and of the default window of /api/stats
ALERT = {"name": "provider_errors", "threshold": 0.20, "min_requests": 5, "minutes": WINDOW,
         "condition": "errors of the primary model in more than 20 % of the requests that reached the model in 5 "
                      "minutes (at least 5 requests), also when the fallback model answered",
         "who": "the owner of the service: ALERT_WEBHOOK_URL (a chat) and the log of the service",
         "action": "check the balance and the workspace budget of OpenRouter and the status of the provider (the "
                   "errors by code in /api/stats: 403 = the key or the budget, 429 = the rate, 5xx / timeout = the "
                   "provider); while the primary is down the fallback model answers; if both fail, 503"}
PROVIDER_CODE = re.compile(r"HTTP (\d{3})")
CODES = ("429", "403", "5xx", "timeout", "circuit_open", "other")


def provider_code(stop: str) -> str:
    """429 / 403 / 5xx / timeout / other: what the provider answered (the reason to stop of the agent)."""
    m = PROVIDER_CODE.search(stop or "")
    if m:
        return "5xx" if m.group(1).startswith("5") else m.group(1)
    return "timeout" if "time" in (stop or "") else "other"


def clock() -> float:            # one place for the time: the demo of the alert moves it forward
    return time.time()


def minute(now: float | None = None) -> int:
    return int((clock() if now is None else now) // 60)


def log_dir() -> Path:
    return Path(os.getenv("AGRO_LOG_DIR") or ROOT / "logs")


# ------------------------------------------------------------------------------------------- one request
def outcome(trace: dict) -> str:
    stop = trace.get("stop", "")
    if stop.startswith("model_error"):
        return "provider_error"
    if stop.startswith("max_"):
        return "limit"
    if stop.startswith("blocked"):
        return "blocked"
    if (trace.get("checks") or {}).get("withdrawn"):
        return "dont_know"
    calls = trace.get("tool_calls") or []
    searches = [c for c in calls if c.get("name") == "search_bulletins" and c.get("status") == "ok"]
    data = [c for c in calls if c.get("name") != "search_bulletins" and c.get("status") == "ok"]
    if searches and not data and all(_below(c) for c in searches):
        return "dont_know"
    return "answer"


def _below(call: dict) -> bool:
    try:
        return bool(json.loads(call.get("result") or "{}").get("below_threshold"))
    except (TypeError, ValueError):
        return False


def record_of(trace_id: str, kind: str, client, resp: dict, trace: dict, model: str) -> dict:
    """The JSON line of one request: stages, tokens, cost, guards, outcome. Masked text only."""
    steps = trace.get("steps") or []
    tools = [{"name": c.get("name"), "step": c.get("step"), "ms": c.get("ms"), "status": c.get("status"),
              "transport": c.get("transport"), **({"stages": c["stages"]} if c.get("stages") else {}),
              **({"injection": True} if c.get("injection") else {}), **({"guard": c["guard"]} if c.get("guard") else {})}
             for c in trace.get("tool_calls") or []]
    guards = {"input": trace.get("guard_input") or {"decision": "pass"},
              "output": trace.get("guard_output") or {"action": "pass"},
              "checks_of_the_answer": "withdrawn" if (trace.get("checks") or {}).get("withdrawn") else
              "retried" if "second" in (trace.get("checks") or {}) else "passed"} if not resp.get("cached") else {}
    return {"trace_id": trace_id, "time": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(clock())), "kind": kind,
            "key_id": client.key_id, "user": client.user, "model": model, "cached": bool(resp.get("cached")),
            "stop": trace.get("stop", resp.get("stop")), "outcome": "stale" if resp.get("stale") else outcome(trace),
            "fallback": bool(trace.get("fallback")) and not resp.get("cached"),
            "primary_errors": [] if resp.get("cached") else list(trace.get("primary_errors") or []),
            "seconds": resp.get("seconds", trace.get("seconds", 0.0)),
            "first_stage_ms": steps[0].get("ms") if steps and not resp.get("cached") else None,
            "tokens_in": trace.get("tokens_in", 0) if not resp.get("cached") else 0,
            "tokens_out": trace.get("tokens_out", 0) if not resp.get("cached") else 0,
            "tokens_cached": trace.get("tokens_cached", 0) if not resp.get("cached") else 0,
            "usd": 0.0 if resp.get("cached") else trace.get("usd", 0.0),
            "model_calls": [{"n": i, "kind": s.get("kind"), "model": s.get("model"), "ms": s.get("ms"),
                             "tokens_in": s.get("tokens_in"),
                             "tokens_out": s.get("tokens_out"), "tokens_cached": s.get("tokens_cached")}
                            for i, s in enumerate(steps, 1)] if not resp.get("cached") else [],
            "tools": tools if not resp.get("cached") else [], "guards": guards,
            "question": pii.masked(trace.get("question") or ""), "answer": pii.masked(resp.get("answer") or "")}


def write_log(rec: dict) -> None:
    path = log_dir() / "requests.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")


async def request_done(rt, trace_id: str, kind: str, client, resp: dict, trace: dict, model: str) -> dict:
    """After a request of the agent: the log line, the metrics, the alert, Langfuse. Never raises."""
    rec = record_of(trace_id, kind, client, resp, trace, model)
    try:
        await asyncio.to_thread(write_log, rec)
    except OSError:
        log.exception("the trace log could not be written (%s)", trace_id)
    try:
        await count(rt.store.r, rec)
        await check_alert(rt)
    except Exception:                                   # noqa: BLE001 - observability never fails a request
        log.exception("metrics of %s", trace_id)
    if getattr(rt, "langfuse", None) is not None:
        task = asyncio.create_task(asyncio.to_thread(send_langfuse, rt.langfuse, rec, trace))
        rt.tasks.append(task)
        task.add_done_callback(rt.tasks.remove)
    return rec


async def count(r, rec: dict) -> None:
    m = minute()
    key, keyk = f"obs:m:{m}", f"obs:k:{m}"
    reached_model = not rec["cached"] and not (rec["stop"] or "").startswith("blocked:input")
    primary_failed = bool(rec["primary_errors"]) or rec["outcome"] in ("provider_error", "stale")
    fields = {"requests": 1, "cached": int(rec["cached"]), "model_requests": int(reached_model),
              f"outcome_{rec['outcome']}": 1, "tokens": rec["tokens_in"] + rec["tokens_out"],
              "provider_error": int(primary_failed), "fallback": int(rec["fallback"]),
              "guard_block": int((rec["stop"] or "").startswith("blocked")),
              "guard_flag": int((rec["guards"].get("input") or {}).get("decision") == "flag"),
              "guard_output": int((rec["guards"].get("output") or {}).get("action", "pass") != "pass")}
    if primary_failed:
        code = rec["primary_errors"][0] if rec["primary_errors"] else provider_code(rec["stop"])
        fields[f"provider_{code}"] = 1
    lat = "cache" if rec["cached"] else "guard" if not reached_model else "model"     # a block calls no model
    waits = [t["stages"].get("queue_ms", 0) for t in rec["tools"] if t.get("stages")]
    async with r.pipeline(transaction=True) as p:
        for f, v in fields.items():
            if v:
                p.hincrby(key, f, v)
                p.hincrby("obs:total", f, v)
        p.hincrbyfloat(key, "usd", rec["usd"])
        p.hincrbyfloat("obs:total", "usd", rec["usd"])
        p.rpush(f"obs:lat:{m}:{lat}", int(rec["seconds"] * 1000))
        if rec["first_stage_ms"] is not None:
            p.rpush(f"obs:first:{m}", int(rec["first_stage_ms"]))
        for w in waits:
            p.rpush(f"obs:queue:{m}", int(w))
        p.hincrby(keyk, f"{rec['key_id']}:requests", 1)
        p.hincrby(keyk, f"{rec['key_id']}:tokens", rec["tokens_in"] + rec["tokens_out"])
        p.hincrbyfloat(keyk, f"{rec['key_id']}:usd", rec["usd"])
        for k in (key, keyk, f"obs:lat:{m}:{lat}", f"obs:first:{m}", f"obs:queue:{m}"):
            p.expire(k, TTL)
        await p.execute()


async def count_http(r, status: int, limit: str | None) -> None:
    """Every response of the API: 429 of the rate limit or of the budget, 4xx, 5xx."""
    field = {"rate": "rate_429", "budget": "budget_429"}.get(limit or "") if status == 429 else \
        "http_5xx" if status >= 500 else "http_4xx" if status >= 400 else None
    if field:
        key = f"obs:m:{minute()}"
        async with r.pipeline(transaction=True) as p:
            p.hincrby(key, field, 1)
            p.hincrby("obs:total", field, 1)
            p.expire(key, TTL)
            await p.execute()


# ------------------------------------------------------------------------------------------- the signals
def pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    return v[min(len(v) - 1, int(round(q / 100 * (len(v) - 1))))]


async def window(r, minutes: int = WINDOW, now: float | None = None) -> dict:
    last = minute(now)
    ms = range(last - minutes + 1, last + 1)
    totals: dict = {}
    by_key: dict = {}
    lat = {"model": [], "cache": [], "guard": []}
    first, queue = [], []
    for m in ms:
        for f, v in (await r.hgetall(f"obs:m:{m}")).items():
            totals[f] = totals.get(f, 0) + float(v)
        for f, v in (await r.hgetall(f"obs:k:{m}")).items():
            k, _, what = f.rpartition(":")
            by_key.setdefault(k, {}).setdefault(what, 0)
            by_key[k][what] += float(v)
        for kind in lat:
            lat[kind] += [float(x) for x in await r.lrange(f"obs:lat:{m}:{kind}", 0, -1)]
        first += [float(x) for x in await r.lrange(f"obs:first:{m}", 0, -1)]
        queue += [float(x) for x in await r.lrange(f"obs:queue:{m}", 0, -1)]
    return {"totals": totals, "by_key": by_key, "lat": lat, "first": first, "queue": queue}


def epoch_of(stamp: str) -> float | None:
    """The time of a line of the log (UTC, "%Y-%m-%dT%H:%M:%S") as seconds of the epoch."""
    try:
        return calendar.timegm(time.strptime(stamp, "%Y-%m-%dT%H:%M:%S"))
    except (TypeError, ValueError):
        return None


async def series(r, minutes: int = 60, now: float | None = None) -> list[dict]:
    """Every minute of the window, oldest first: requests, p95 of the latency of the model, the share of the errors
    of the primary model among the requests that reached it, blocks of the guards, "don't know", $ (the sparklines
    of the interface; the same counters as stats())."""
    last = minute(now)
    out = []
    for m in range(last - minutes + 1, last + 1):
        t = {f: float(v) for f, v in (await r.hgetall(f"obs:m:{m}")).items()}
        lat = [float(x) for x in await r.lrange(f"obs:lat:{m}:model", 0, -1)]
        reached = t.get("model_requests", 0)
        out.append({"minute": time.strftime("%H:%M", time.gmtime(m * 60)), "requests": int(t.get("requests", 0)),
                    "latency_p95_ms": pct(lat, 95), "provider_errors": int(t.get("provider_error", 0)),
                    "provider_error_rate": round(t.get("provider_error", 0) / reached, 3) if reached else None,
                    "guard_blocks": int(t.get("guard_block", 0)), "dont_know": int(t.get("outcome_dont_know", 0)),
                    "usd": round(t.get("usd", 0.0), 5)})
    return out


def _ms(values: list[float]) -> dict:
    return {"n": len(values), "p50_ms": pct(values, 50), "p95_ms": pct(values, 95)}


async def stats(rt, minutes: int = WINDOW) -> dict:
    w = await window(rt.store.r, minutes)
    t = w["totals"]
    n, reached = t.get("requests", 0), t.get("model_requests", 0)
    rate = lambda a, b: round(a / b, 3) if b else None         # noqa: E731
    return {
        "window_minutes": minutes,
        "latency": {"model": _ms(w["lat"]["model"]), "cache": _ms(w["lat"]["cache"]),
                    "guard": _ms(w["lat"]["guard"]), "first_stage": _ms(w["first"]),
                    "note": "TTFT = end-to-end: the text of an answer comes after the checks of the code"},
        "traffic": {"requests": int(n), "requests_per_minute": round(n / minutes, 2), "tokens": int(t.get("tokens", 0)),
                    "tokens_per_minute": round(t.get("tokens", 0) / minutes, 1), "cached": int(t.get("cached", 0)),
                    "by_key": {k: {"requests": int(v.get("requests", 0)), "tokens": int(v.get("tokens", 0)),
                                   "usd": round(v.get("usd", 0.0), 5)} for k, v in w["by_key"].items()}},
        "errors": {"http_5xx": int(t.get("http_5xx", 0)), "provider_errors": int(t.get("provider_error", 0)),
                   "provider_errors_by_code": {c: int(t.get(f"provider_{c}", 0)) for c in CODES},
                   "provider_error_rate": rate(t.get("provider_error", 0), reached),
                   "fallback_answers": int(t.get("fallback", 0)), "stale_answers": int(t.get("outcome_stale", 0)),
                   "failed_503": int(t.get("outcome_provider_error", 0)),
                   "guard_blocks": int(t.get("guard_block", 0)), "guard_flags": int(t.get("guard_flag", 0)),
                   "guard_output": int(t.get("guard_output", 0)), "dont_know": int(t.get("outcome_dont_know", 0)),
                   "dont_know_rate": rate(t.get("outcome_dont_know", 0), n)},
        "saturation": {"rate_limit_429": int(t.get("rate_429", 0)), "budget_429": int(t.get("budget_429", 0)),
                       "limit_stops": int(t.get("outcome_limit", 0)), "search_queue_wait": _ms(w["queue"]),
                       "search_queue_now": {"waiting": rt.search_queue.waiting, "running": rt.search_queue.running},
                       "budget_used_today": await rt.store.budget_used_all()},
        "cost": {"usd": round(t.get("usd", 0.0), 5), "usd_per_hour": round(t.get("usd", 0.0) * 60 / minutes, 4)},
        "failover": {"fallback_model": getattr(getattr(rt, "fallback_llm", None), "model", None),
                     "breaker": await rt.breaker.state() if getattr(rt, "breaker", None) is not None else None},
        "alerts": await alerts(rt),
    }


async def prometheus(rt) -> str:
    total = {f: float(v) for f, v in (await rt.store.r.hgetall("obs:total")).items()}
    s = await stats(rt, WINDOW)
    lines = ["# HELP agro_requests_total Requests through the agent, by outcome.", "# TYPE agro_requests_total counter"]
    for o in ("answer", "dont_know", "blocked", "limit", "stale", "provider_error"):
        lines.append(f'agro_requests_total{{outcome="{o}"}} {int(total.get(f"outcome_{o}", 0))}')
    for name, field, what in (("agro_cached_total", "cached", "Answers from the cache."),
                              ("agro_guard_blocks_total", "guard_block", "Requests refused or withdrawn by a guard."),
                              ("agro_rate_limited_total", "rate_429", "429 of the rate limit per key."),
                              ("agro_budget_limited_total", "budget_429", "429 of the daily budget per key."),
                              ("agro_http_5xx_total", "http_5xx", "5xx responses."),
                              ("agro_tokens_total", "tokens", "Tokens of the model.")):
        lines += [f"# HELP {name} {what}", f"# TYPE {name} counter", f"{name} {int(total.get(field, 0))}"]
    lines += ["# HELP agro_provider_errors_total Errors of the primary model, by code.",
              "# TYPE agro_provider_errors_total counter"]
    lines += [f'agro_provider_errors_total{{code="{c}"}} {int(total.get(f"provider_{c}", 0))}' for c in CODES]
    lines += ["# HELP agro_fallback_answers_total Answers of the fallback model.",
              "# TYPE agro_fallback_answers_total counter", f"agro_fallback_answers_total {int(total.get('fallback', 0))}"]
    lines += ["# HELP agro_cost_usd_total The cost of the model.", "# TYPE agro_cost_usd_total counter",
              f"agro_cost_usd_total {total.get('usd', 0.0):.6f}",
              "# HELP agro_latency_seconds End-to-end latency of the last 5 minutes.", "# TYPE agro_latency_seconds gauge"]
    for kind in ("model", "cache"):
        for q in ("p50", "p95"):
            v = s["latency"][kind][f"{q}_ms"]
            if v is not None:
                lines.append(f'agro_latency_seconds{{path="{kind}",quantile="{q}"}} {v / 1000:.3f}')
    rate = s["errors"]["provider_error_rate"]
    lines += ["# HELP agro_provider_error_ratio Errors of the provider / requests to the model, last 5 minutes.",
              "# TYPE agro_provider_error_ratio gauge", f"agro_provider_error_ratio {rate if rate is not None else 0}",
              "# HELP agro_search_queue_waiting Searches waiting for the reranker now.",
              "# TYPE agro_search_queue_waiting gauge", f"agro_search_queue_waiting {rt.search_queue.waiting}",
              "# HELP agro_alert_firing An alert is firing (1) or not (0).", "# TYPE agro_alert_firing gauge",
              f'agro_alert_firing{{alert="{ALERT["name"]}"}} {int((await alert_state(rt.store.r))["firing"])}']
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------------------- the alert
async def alert_state(r) -> dict:
    raw = await r.get(f"obs:alert:{ALERT['name']}")
    return json.loads(raw) if raw else {"firing": False}


async def check_alert(rt, now: float | None = None) -> dict | None:
    """Evaluates the alert; returns the event when it fires or is resolved (once each), else None."""
    r = rt.store.r
    w = (await window(r, ALERT["minutes"], now))["totals"]
    reached, errors = w.get("model_requests", 0), w.get("provider_error", 0)
    share = errors / reached if reached else 0.0
    state = await alert_state(r)
    at = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(clock() if now is None else now))
    event = None
    if not state["firing"] and reached >= ALERT["min_requests"] and share > ALERT["threshold"]:
        event = {"alert": ALERT["name"], "status": "firing", "at": at, "share": round(share, 3),
                 "requests": int(reached), "errors": int(errors), "condition": ALERT["condition"],
                 "who": ALERT["who"], "action": ALERT["action"]}
    elif state["firing"] and (reached == 0 or (reached >= ALERT["min_requests"] and share <= ALERT["threshold"])):
        event = {"alert": ALERT["name"], "status": "resolved", "at": at, "share": round(share, 3),
                 "requests": int(reached), "errors": int(errors), "since": state.get("since")}
    if event is None:
        return None
    await r.set(f"obs:alert:{ALERT['name']}", json.dumps(
        {"firing": event["status"] == "firing", "since": at if event["status"] == "firing" else None,
         "share": event["share"]}))
    await r.lpush("obs:alerts", json.dumps(event, ensure_ascii=False))
    await r.ltrim("obs:alerts", 0, 49)
    log.warning("ALERT %s %s: the primary model failed in %s of %s requests (%.0f %%) | %s",
                ALERT["name"], event["status"].upper(), event["errors"], event["requests"], 100 * event["share"],
                ALERT["action"] if event["status"] == "firing" else "back below the threshold")
    url = os.getenv("ALERT_WEBHOOK_URL")
    if url and getattr(rt, "http", None) is not None:
        task = asyncio.create_task(_webhook(rt.http, url, event))
        rt.tasks.append(task)
        task.add_done_callback(rt.tasks.remove)
    return event


async def _webhook(http, url: str, event: dict) -> None:
    text = (f"[{event['status'].upper()}] {ALERT['name']}: the primary model failed in {event['errors']} of "
            f"{event['requests']} requests in {ALERT['minutes']} min ({100 * event['share']:.0f} %). " +
            (f"What to do: {ALERT['action']}." if event["status"] == "firing" else "Back below the threshold."))
    try:
        await http.post(url, json={"text": text, "event": event}, timeout=5)
    except Exception:                                   # noqa: BLE001 - a lost notification is a line of the log
        log.exception("the webhook of the alert failed")


async def alerts(rt) -> dict:
    r = rt.store.r
    return {"rule": {k: ALERT[k] for k in ("name", "condition", "who", "action")},
            "state": await alert_state(r), "events": [json.loads(x) for x in await r.lrange("obs:alerts", 0, -1)]}
