"""The failover of the model (homework 4, step 5): the primary model, then a fallback model, then an honest 503.

    a call of the model ->  the circuit is closed (or this process got the one probe of a half-open circuit)
                             -> the primary model (openai/gpt-4o-mini, its own retries with backoff)
                        ->  a timeout, a lost connection, 429 or 5xx of the primary, or the circuit is open
                             -> the fallback model (config.toml [api] fallback_model: mistralai/mistral-small-3.2-24b-instruct,
                                through the same OpenRouter), with the time left of the request, not a new timeout
                        ->  400, 401, 403 of the primary (a wrong request, the key, the budget of the account):
                             no fallback: the same account would get the same answer; the request ends with 503
                        ->  the fallback failed too: 503 + Retry-After (the API), the alert of step 4 fires

The circuit breaker lives in Redis, one for every process of the service: after `failures` retriable errors of the
primary in `window` seconds it is open for `open_seconds` (the calls go to the fallback at once, without waiting for
the retries of the primary); then it is half-open: one call of all the processes (SET NX) tries the primary; a
success closes the circuit, a failure opens it again.

Not covered: a failure of the account or of OpenRouter itself (403 of the budget, OpenRouter down) stops both models:
the service answers 503 and the alert of step 4 fires. The next step: a fallback through a second provider with its
own key (e.g. Google AI Studio).

An answer of the fallback model is not cached, is marked (`model`, `fallback: true`, a `failover` event of the stream)
and costs at its prices; the guardrails and the checks of the answer by code are the same for it.
"""

import asyncio
import logging
import re
import time

from ..agent.llm import LLMError

log = logging.getLogger("agro.api.failover")
HTTP = re.compile(r"HTTP (\d{3})")


def error_code(e: Exception) -> str:
    """429 / 403 / 5xx / timeout / other: what the provider answered."""
    status = getattr(e, "status", None)
    if status is None:
        m = HTTP.search(str(e))
        status = int(m.group(1)) if m else None
    if status is not None:
        return "5xx" if status >= 500 else str(status)
    text = str(e).lower()
    return "timeout" if "time" in text else "429" if "ratelimit" in text else "5xx" if "internalserver" in text \
        else "other"


class Breaker:
    """The circuit breaker of the primary model in Redis: closed, open, half-open (one probe for all processes)."""

    def __init__(self, r, failures: int = 3, window: int = 60, open_seconds: int = 60):
        self.r, self.failures, self.window, self.open_seconds = r, failures, window, open_seconds

    async def state(self) -> str:
        if await self.r.exists("fo:open"):
            return "open"
        return "half_open" if await self.r.exists("fo:tripped") else "closed"

    async def allow_primary(self) -> bool:
        st = await self.state()
        if st == "closed":
            return True
        if st == "half_open":                       # the one probe of every process: who sets the key tries
            return bool(await self.r.set("fo:probe", "1", nx=True, ex=self.open_seconds))
        return False

    async def success(self) -> None:
        if await self.r.exists("fo:tripped"):
            await self.r.delete("fo:tripped", "fo:probe", "fo:failures")
            log.warning("FAILOVER the circuit of the primary model is closed again")

    async def failure(self) -> None:
        async with self.r.pipeline(transaction=True) as p:
            p.incr("fo:failures")
            p.expire("fo:failures", self.window)
            n, _ = await p.execute()
        if int(n) >= self.failures or await self.r.exists("fo:tripped"):
            async with self.r.pipeline(transaction=True) as p:
                p.set("fo:open", "1", ex=self.open_seconds)
                p.set("fo:tripped", "1")
                p.delete("fo:probe")
                await p.execute()
            log.warning("FAILOVER the circuit of the primary model is open for %s s: the fallback model answers",
                        self.open_seconds)


class FailoverModel:
    """The client of the model for one request: the primary, the fallback, the breaker, the deadline of the request.
    It looks like a client of the model to the agent (chat, usd, model)."""

    def __init__(self, primary, fallback, breaker: Breaker, deadline: float, on_event=None):
        self.primary, self.fallback, self.breaker, self.deadline = primary, fallback, breaker, deadline
        self.on_event = on_event
        self.last = primary
        self.used_fallback = False
        self.primary_errors: list[str] = []         # the code of every failed call of the primary (or circuit_open)
        self.events: list[dict] = []

    @property
    def model(self) -> str:
        return self.last.model

    def usd(self, tokens_in: int, tokens_out: int) -> float:
        return self.last.usd(tokens_in, tokens_out)   # the prices of the model that gave the last reply

    def with_faults(self, faults: dict) -> "FailoverModel":
        """FAULTS=model_503 / model_timeout / model_403 break the primary, fallback_503 / fallback_timeout the
        fallback (agro/agent/faults.py)."""
        from ..agent.faults import FaultyModel

        if faults.get("model"):
            k = faults["model"]
            self.primary = FaultyModel(self.primary, k[-1] if isinstance(k, list) else k)
        if faults.get("fallback") and self.fallback is not None:
            k = faults["fallback"]
            self.fallback = FaultyModel(self.fallback, k[-1] if isinstance(k, list) else k)
        return self

    async def _emit(self, event: dict) -> None:
        self.events.append(event)
        if self.on_event is not None:
            r = self.on_event(event)
            if asyncio.iscoroutine(r):
                await r

    async def chat(self, messages, specs, max_tokens):
        if await self.breaker.allow_primary():
            try:
                reply = await self.primary.chat(messages, specs, max_tokens)
                await self.breaker.success()
                self.last, reply.model = self.primary, self.primary.model
                return reply
            except LLMError as e:
                self.primary_errors.append(error_code(e))
                if not getattr(e, "retriable", False):
                    raise                               # 400 / 401 / 403: the fallback would get the same
                await self.breaker.failure()
                reason = f"the primary model failed ({error_code(e)})"
        else:
            self.primary_errors.append("circuit_open")
            reason = "the circuit of the primary model is open"
        if self.fallback is None:
            raise LLMError(f"{reason}; no fallback model", retriable=True)
        left = self.deadline - time.monotonic()
        if left < 1:
            raise LLMError(f"{reason}; no time left for the fallback model", retriable=True)
        await self._emit({"type": "failover", "from": self.primary.model, "to": self.fallback.model, "reason": reason})
        try:
            reply = await asyncio.wait_for(self.fallback.chat(messages, specs, max_tokens), timeout=left)
        except asyncio.TimeoutError as e:
            raise LLMError("the fallback model: no answer in the time left of the request", retriable=True) from e
        self.last, self.used_fallback, reply.model = self.fallback, True, self.fallback.model
        return reply


def for_request(rt, llm, max_seconds: float, on_event=None):
    """The client of the model of one request of the API: the failover when a fallback model is configured."""
    if getattr(rt, "fallback_llm", None) is None:
        return llm
    return FailoverModel(llm, rt.fallback_llm, rt.breaker, time.monotonic() + max_seconds, on_event)
