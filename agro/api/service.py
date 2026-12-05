"""One question through the API: the conversation, the cache, the agent, the confirmation of a side effect.

The order of the checks of a request (agro/api/main.py, then answer() here):

    the API key (401)  ->  the schema of the request (422)  ->  the rate limit (429)  ->  the budget of the day (429)
    ->  the cache  ->  the agent (homework 3: limits, tools, MCP, the checks of the answer)  ->  the answer

What may be cached (cacheable()): a complete answer of the agent to the first question of a conversation. Never:
  - an answer that started or asked for a side effect (send_report, pending, blocked) or wrote to memory (remember):
    a copy would skip the confirmation or the write;
  - a partial answer (a limit stopped the agent), a withdrawn one, an answer after an error of the model or a tool
    (unavailable, timeout, schema_error ...): the next request may succeed;
  - a question with a history: the answer depends on the earlier questions of that conversation;
  - an answer of the fallback model (failover.py): when the primary is back, the same question gets its answer.
Personal data (agro/agent/pii.py) is masked first: the masked question is what the cache key, the agent, the
history of the conversation and the trace get; only the answer to the client is unmasked, with the masks of this
request, which live only in its memory.
The key (cache_key()) holds everything the answer depends on: the question (spaces normalized), the model, the
versions of the prompt and of the tool descriptions, the rights of the user (clusters), the memory of the user
(facts and rules from feedback), the version of the index and the corpus, and the date ("today" in the prompt).
"""

import hashlib
import json
import re
import time
import uuid

from ..agent import pii
from . import failover, observe
from ..agent.executor import execute
from ..agent.loop import cited_doc_ids, text_language
from .store import utc_now

NOT_CACHED_STATUS = {"pending", "blocked", "needs_input", "unavailable", "timeout", "deadline", "error",
                     "schema_error", "connection_lost", "unknown_tool"}
SIDE_EFFECT_TOOLS = {"send_report", "remember"}
_SPACES = re.compile(r"\s+")


def normalize(question: str) -> str:
    return _SPACES.sub(" ", question).strip()


def memory_hash(agent) -> str:
    return hashlib.sha256(json.dumps([agent.memory_facts(), agent.feedback_rules()], ensure_ascii=False,
                                     sort_keys=True).encode("utf-8")).hexdigest()[:12]


STALE_NOTE = {"uk": "Модель зараз недоступна. Це остання перевірена відповідь на це питання, від {at} UTC; дані могли "
                    "змінитися, спробуйте пізніше.\n\n",
              "en": "The model is unavailable now. This is the last checked answer to this question, of {at} UTC; the "
                    "data may have changed, try again later.\n\n"}


def stale_key(question: str, agent, model: str, index_version: str) -> str:
    """The key of the last good answer: the key of the cache without the date."""
    return cache_key(question, agent, model, index_version, "")


def cache_key(question: str, agent, model: str, index_version: str, today: str) -> str:
    cfg = agent.cfg
    parts = {"q": normalize(question), "model": model, "system": cfg["system"], "tools": cfg["tools"],
             "mcp_tools": cfg["mcp_tools"], "user": agent.user, "rights": agent_rights(agent),
             "memory": memory_hash(agent), "index": index_version, "today": today}
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def agent_rights(agent) -> list[str]:
    from ..agent.settings import AGENT_DATA

    users = json.loads((AGENT_DATA / "users.json").read_text(encoding="utf-8"))
    return sorted(users.get(agent.user, {}).get("clusters", []))


def cacheable(trace: dict, had_history: bool) -> bool:
    if had_history or trace.get("stop") != "answer" or trace.get("partial"):
        return False
    if trace.get("checks", {}).get("withdrawn") or trace.get("model_error") or trace.get("fallback"):
        return False
    return not any(c["status"] in NOT_CACHED_STATUS or c["name"] in SIDE_EFFECT_TOOLS for c in trace["tool_calls"])


def sources_of(trace: dict) -> list[dict]:
    """The documents the answer cites, with their titles from what the tools returned."""
    known = {}
    for c in trace.get("tool_calls", []):
        if c["status"] != "ok" or c["name"] not in ("search_bulletins", "list_bulletins", "get_bulletin_facts"):
            continue
        try:
            data = json.loads(c["result"])
        except (json.JSONDecodeError, TypeError):
            continue
        for r in data.get("results", data.get("bulletins", [])):
            if r.get("doc_id"):
                known.setdefault(r["doc_id"], {"doc_id": r["doc_id"], "title": r.get("title"),
                                               "period": r.get("period")})
    out = []
    for d in cited_doc_ids(trace.get("answer", "")):
        if d not in {s["doc_id"] for s in out}:
            out.append(known.get(d, {"doc_id": d}))
    return out


def pending_of(trace: dict, approvals: dict) -> dict | None:
    for c in trace.get("tool_calls", []):
        if c["status"] == "pending" and c.get("approval") in approvals:
            a = approvals[c["approval"]]
            return {"id": a["id"], "tool": a["tool"], "args": a["args"]}
    return None


def response_of(trace: dict, *, trace_id: str, model: str, session_id: str | None, cached: bool,
                pending: dict | None = None) -> dict:
    return {"answer": trace["answer"], "sources": sources_of(trace), "stop": trace["stop"],
            "partial": bool(trace.get("partial")), "withdrawn": bool(trace.get("checks", {}).get("withdrawn")),
            "cached": cached, "pending_action": pending, "session_id": session_id, "trace_id": trace_id,
            "model": model, "fallback": bool(trace.get("fallback")), "seconds": trace.get("seconds", 0.0),
            "usage": {"tokens_in": trace.get("tokens_in", 0), "tokens_out": trace.get("tokens_out", 0),
                      "tokens_cached": trace.get("tokens_cached", 0), "usd": trace.get("usd", 0.0), "steps": len(trace.get("steps", [])),
                      "tool_calls": len(trace.get("tool_calls", []))}}


class SessionBusy(Exception):
    """Another question of the same conversation is running."""


async def answer(question: str, *, client, agent, llm, rt, session_id: str | None = None, on_event=None,
                 trace_id: str | None = None, use_cache: bool = True, kind: str = "ask") -> tuple[dict, dict]:
    """(the response for the client, the trace of the agent). The limits and the budget are checked before.
    use_cache=False (the header Cache-Control: no-cache): the answer is not read from the cache (it is still
    written): the benchmark measures the system, not the cache."""
    trace_id = trace_id or uuid.uuid4().hex
    question, masks = pii.mask(question)          # nothing below sees the personal data of the question
    store = rt.store
    t0 = time.monotonic()
    if session_id and not await store.session_lock(client.key_id, session_id, int(agent.cfg["max_seconds"]) + 30):
        raise SessionBusy(session_id)
    try:
        state = await store.session_get(client.key_id, session_id) if session_id else {"history": [], "calls": []}
        had_history = bool(state["history"])
        key = None if had_history else cache_key(question, agent, llm.model, rt.index_version,
                                                  utc_now().date().isoformat())
        hit = await store.cache_get(key) if key and use_cache else None
        if hit:
            trace = hit["trace"] | {"seconds": round(time.monotonic() - t0, 3)}
            if on_event:
                await on_event({"type": "cache", "hit": True})
            resp = response_of(trace, trace_id=trace_id, model=hit["model"], session_id=session_id, cached=True)
            resp["usage"] = {"tokens_in": 0, "tokens_out": 0, "tokens_cached": 0, "usd": 0.0, "steps": 0,
                             "tool_calls": 0}
        else:
            if on_event and key:
                await on_event({"type": "cache", "hit": False})
            approvals: dict = {}

            async def confirm(name: str, args: dict) -> str:
                """A side effect waits for a person: POST /api/approvals/{id}. Nothing is done here."""
                a = {"id": uuid.uuid4().hex[:16], "key_id": client.key_id, "user": client.user, "tool": name,
                     "args": args, "status": "pending", "created_at": utc_now().isoformat(timespec="seconds"),
                     "trace_id": trace_id}
                await store.approval_set(a)
                approvals[a["id"]] = a
                return a["id"]

            session = agent.session(confirm)
            session.history, session.calls = state["history"], state["calls"]
            model = failover.for_request(rt, llm, float(agent.cfg["max_seconds"]), on_event)
            trace = await session.ask(question, on_event=on_event, llm=model)
            if isinstance(model, failover.FailoverModel):         # which model answered, what the primary did
                trace |= {"fallback": model.used_fallback, "primary_errors": model.primary_errors,
                          "failover": model.events}
            resp = response_of(trace, trace_id=trace_id, model=model.model, session_id=session_id, cached=False,
                               pending=pending_of(trace, approvals))
            at = utc_now().strftime("%Y-%m-%d %H:%M")          # UTC
            if key and cacheable(trace, had_history):
                keep = {k: trace[k] for k in ("answer", "stop", "partial", "checks", "tool_calls", "seconds",
                                              "tokens_in", "tokens_out", "usd", "steps") if k in trace}
                await store.cache_set(key, {"trace": keep, "model": llm.model, "at": at})
                await store.stale_set(stale_key(question, agent, llm.model, rt.index_version),
                                      {"trace": keep, "model": llm.model, "at": at})
            elif key and trace["stop"].startswith("model_error"):     # no model answered: degrade honestly
                old = await store.stale_get(stale_key(question, agent, llm.model, rt.index_version))
                if old:
                    lang = "en" if text_language(question) == "en" else "uk"
                    resp = response_of(old["trace"] | {"seconds": round(time.monotonic() - t0, 3)},
                                       trace_id=trace_id, model=old["model"], session_id=session_id, cached=True)
                    resp |= {"answer": STALE_NOTE[lang].format(at=old["at"]) + resp["answer"],
                             "stop": "stale_cache", "stale": True, "answered_at": old["at"]}
                    resp["usage"] = {**resp["usage"], "tokens_in": 0, "tokens_out": 0, "tokens_cached": 0,
                                     "usd": trace.get("usd", 0.0)}
                    if on_event:
                        await on_event({"type": "degraded", "stale": True, "answered_at": old["at"]})
            state = {"history": session.history, "calls": session.calls}
        if session_id:
            if hit:
                state["history"] = state["history"] + [{"role": "user", "content": question},
                                                       {"role": "assistant", "content": resp["answer"]}]
            await store.session_set(client.key_id, session_id, state)
        await observe.request_done(rt, trace_id, kind, client, resp, {"question": question, **trace},
                                   hit["model"] if hit else resp["model"])  # the trace log, the metrics, the alert
        resp["answer"] = pii.unmask(resp["answer"], masks)          # the client gets the real values back
        return resp, (trace if not hit else {**trace, "cached": True})
    finally:
        if session_id:
            await store.session_unlock(client.key_id, session_id)


async def decide(approval: dict, approve: bool, agent) -> dict:
    """A person answered a request for confirmation: the side effect runs now, in code, with the checks of the
    executor (the allowed recipients, the idempotency key: a second approval does not send twice)."""
    approval = dict(approval)
    if approve:
        ctx = agent.ctx.for_request()
        rec = await execute(approval["tool"], json.dumps(approval["args"], ensure_ascii=False), agent.funcs, ctx,
                            confirm=lambda name, args: True)
        approval["result"] = {"status": rec["status"], "result": rec["result"]}
        approval["status"] = "approved"
    else:
        approval["status"] = "rejected"
        approval["result"] = {"status": "rejected", "result": "nothing was sent"}
    approval["decided_at"] = utc_now().isoformat(timespec="seconds")
    return approval
