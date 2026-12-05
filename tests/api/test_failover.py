"""Homework 4, step 5: the failover of the model, without network. The primary fails (FAULTS=model_503 or a scripted
error) -> the fallback answers, marked and not cached; 400 / 401 / 403 -> no fallback, 503; both fail -> 503; the
circuit breaker opens after 3 errors, sends the calls to the fallback at once, lets one probe through and closes."""

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from agro.agent.llm import LLMError, Reply
from agro.api import failover, main
from agro.api.deps import get_llm
from tests.aio import run
from tests.api.test_api import H, FakeModel, ask, make_runtime


class Fallback(FakeModel):
    model = "test/fallback-model"

    def __init__(self):
        super().__init__(lambda messages, specs: Reply("Відповідь запасної моделі.", [], 100, 20))

    def usd(self, i, o):                              # its own prices: half of the primary
        return (i * 0.075 + o * 0.3) / 1e6


def down(status=503, retriable=True):
    return lambda messages, specs: LLMError(f"the model API: HTTP {status}", retriable=retriable, status=status)


@pytest.fixture
def svc(tmp_path, monkeypatch):
    """The API with a fallback model and the breaker in (fake) Redis; `primary` is the scripted primary model."""
    primary, fallback = FakeModel(), Fallback()
    rt = make_runtime(tmp_path, rate_per_minute=100)
    rt.fallback_llm, rt.breaker = fallback, failover.Breaker(rt.store.r, failures=3, window=60, open_seconds=60)
    main.app.state.rt = rt
    main.app.dependency_overrides[get_llm] = lambda: primary
    with TestClient(main.app) as c:
        yield c, rt, primary, fallback
    main.app.dependency_overrides.clear()
    main.app.state.rt = None


def test_the_fallback_answers_marked_not_cached_at_its_prices(svc):
    c, rt, primary, fallback = svc
    primary.script = down(503)
    for _ in range(2):
        r = ask(c, "Які бюлетені є в корпусі?")
        assert r.status_code == 200 and r.json()["fallback"] and r.json()["model"] == "test/fallback-model"
        assert not r.json()["cached"]                                       # never cached
    assert r.json()["usage"]["usd"] == pytest.approx(fallback.usd(100, 20), abs=1e-6)     # not 2.7e-5 of the primary
    with c.stream("POST", "/api/ask/stream", json={"question": "Що є в корпусі?"}, headers=H) as s:
        body = s.read().decode("utf-8")
    assert body.index("event: failover") < body.index("event: answer") and '"to": "test/fallback-model"' in body


def test_403_of_the_primary_has_no_fallback_and_is_503(svc):
    c, rt, primary, fallback = svc
    primary.script = down(403, retriable=False)                 # the key or the budget of the account
    r = ask(c)
    assert r.status_code == 503 and "Retry-After" in r.headers and fallback.calls == 0


def test_both_models_down_is_an_honest_503(svc, monkeypatch):
    c, rt, primary, fallback = svc
    for agent in rt.agents.values():
        agent.faults = {"model": "model_503", "fallback": "fallback_503"}
    r = ask(c)
    assert r.status_code == 503 and r.headers["Retry-After"]


def test_the_circuit_opens_skips_the_primary_lets_one_probe_and_closes(svc):
    c, rt, primary, fallback = svc
    primary.script = down(503)
    for _ in range(3):
        assert ask(c, f"Питання {_}?").json()["fallback"]
    assert run(rt.breaker.state()) == "open" and primary.calls == 3
    r = ask(c, "Питання 4?")
    assert r.json()["fallback"] and primary.calls == 3                  # open: the primary is not even tried
    stats = c.get("/api/stats", headers=H).json()
    assert stats["errors"]["provider_errors_by_code"]["circuit_open"] == 1 and stats["failover"]["breaker"] == "open"
    run(rt.store.r.delete("fo:open"))                                    # 60 s later: half-open
    assert run(rt.breaker.state()) == "half_open"
    assert run(rt.breaker.allow_primary()) and not run(rt.breaker.allow_primary())   # one probe for every process
    run(rt.store.r.delete("fo:probe"))
    primary.script = lambda messages, specs: Reply("Основна модель знову відповідає.", [], 100, 20)
    r = ask(c, "Питання 5?")
    assert not r.json()["fallback"] and r.json()["model"] == FakeModel.model
    assert run(rt.breaker.state()) == "closed"
    assert c.get("/api/health").json()["breaker"] == "closed"


def test_the_fallback_gets_the_time_left_of_the_request_not_a_new_timeout():
    class Slow(Fallback):
        async def chat(self, messages, specs, max_tokens):
            await asyncio.sleep(5)

    class Open:                                       # a breaker that is open: straight to the fallback
        async def allow_primary(self):
            return False

    m = failover.FailoverModel(FakeModel(), Slow(), Open(), deadline=time.monotonic() + 1.5)
    t0 = time.monotonic()
    with pytest.raises(LLMError, match="time left"):
        run(m.chat([{"role": "user", "content": "q"}], None, 10))
    assert time.monotonic() - t0 < 2.5 and m.primary_errors == ["circuit_open"]
    late = failover.FailoverModel(FakeModel(), Fallback(), Open(), deadline=time.monotonic() + 0.5)
    with pytest.raises(LLMError, match="no time left"):
        run(late.chat([{"role": "user", "content": "q"}], None, 10))


def test_the_alert_counts_the_errors_of_the_primary_also_when_the_fallback_answered(svc):
    c, rt, primary, fallback = svc
    primary.script = down(503)
    codes = [ask(c, f"Питання {i}?").status_code for i in range(5)]
    alerts = c.get("/api/alerts", headers=H).json()
    assert codes == [200] * 5 and alerts["state"]["firing"]             # users got answers, the primary is down
    s = c.get("/api/stats", headers=H).json()["errors"]
    assert s["provider_errors"] == 5 and s["fallback_answers"] == 5 and s["failed_503"] == 0
    assert s["provider_errors_by_code"]["5xx"] == 3 and s["provider_errors_by_code"]["circuit_open"] == 2


def test_both_down_gives_the_last_good_answer_marked_then_503_for_a_new_question(svc):
    c, rt, primary, fallback = svc
    assert ask(c, "Що є в корпусі?").json()["stale"] is False            # a good answer: kept for 7 days
    for agent in rt.agents.values():
        agent.faults = {"model": "model_503", "fallback": "fallback_503"}
    r = c.post("/api/ask", json={"question": "Що є в корпусі?"}, headers={**H, "Cache-Control": "no-cache"})
    body = r.json()
    assert r.status_code == 200 and body["stale"] and body["stop"] == "stale_cache" and body["answered_at"]
    assert body["answer"].startswith("Модель зараз недоступна") and "Відповідь агента" in body["answer"]
    assert ask(c, "Питання, якого не було?").status_code == 503             # nothing to fall back on
    s = c.get("/api/stats", headers=H).json()["errors"]
    assert s["stale_answers"] == 1 and s["failed_503"] == 1


def test_redis_down_is_503_with_the_reason_not_500(svc, monkeypatch):
    from redis.exceptions import ConnectionError as RedisConnectionError

    c, rt, primary, fallback = svc

    async def down(*args, **kwargs):
        raise RedisConnectionError("Connection refused")
    monkeypatch.setattr(rt.store, "count_request", down)
    r = ask(c)
    assert r.status_code == 503 and "Redis" in r.json()["detail"] and r.headers["Retry-After"]
    assert primary.calls == 0                                             # fail closed: no unchecked request runs
    monkeypatch.setattr(rt.store.r, "ping", down)
    assert c.get("/api/health").json()["redis"].startswith("error")
