"""The failover of the model and the alert of the errors of the provider, shown without a provider and without money
(make failover-demo; make alert-demo is the same).

The service starts in this process with Redis in memory (USE_FAKEREDIS=1) and the fake models of the smoke test
(AGRO_FAKE_LLM=1: the primary `fake/smoke-test`, the fallback `fake/fallback`). FAULTS breaks them as a provider would:

    0. both models work: an answer (kept as the last good answer of its question);
    1. the primary fails (FAULTS=model_503): the fallback answers (200, `fallback: true`); after 3 errors the circuit
       opens and the calls go to the fallback at once; the alert fires on the 5th request (users still get answers);
    2. the fallback fails too (FAULTS=model_503,fallback_503): the question of 0 gets its last good answer, marked
       with its date (the honest degradation); a new question gets 503 with Retry-After;
    3. 6 minutes later both are back: the circuit lets one probe through to the primary and closes; the alert is
       resolved. (The demo does not wait the 60 s of the open circuit: it removes the key of Redis that holds it.)

    python -m agro.api.alert_demo
"""

import logging
import os


def main() -> None:
    os.environ.update({"USE_FAKEREDIS": "1", "AGRO_FAKE_LLM": "1", "FAULTS": "",
                       "API_KEYS": "demo-key:analyst", "API_RATE_PER_MINUTE": "100"})
    os.environ.setdefault("AGRO_LOG_DIR", os.path.join(".cache", "logs-alert-demo"))
    for k in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "ALERT_WEBHOOK_URL"):
        os.environ[k] = ""                            # the demo sends nothing anywhere (.env does not override these)
    from fastapi.testclient import TestClient

    from ..agent.faults import parse
    from . import main as api, observe

    logging.basicConfig(level=logging.ERROR, format="%(levelname)s %(name)s %(message)s")   # printed below instead
    now = [observe.clock()]
    observe.clock = lambda: now[0]
    h = {"X-API-Key": "demo-key"}

    def faults(spec: str) -> None:
        for agent in api.app.state.rt.agents.values():
            agent.faults = parse(spec)

    def ask(c, n: int, question: str, before: int, fresh: bool = False) -> int:
        """One request; a new event of the alert is printed right after the request that caused it."""
        r = c.post("/api/ask", json={"question": question}, headers={**h, **({"Cache-Control": "no-cache"} if fresh else {})})
        body = r.json()
        events = c.get("/api/alerts", headers=h).json()["events"]           # the newest first
        state = c.get("/api/health").json()["breaker"]
        who = (f"the last good answer of {body['answered_at']} UTC" if body.get("stale") else
               f"{body['model']}{' (fallback)' if body.get('fallback') else ''}") if r.status_code == 200 else \
            f"Retry-After {r.headers.get('Retry-After')}"
        print(f"  request {n}: {r.status_code}, {who}, circuit {state}")
        for e in events[: len(events) - before][::-1]:
            print(f"  -> ALERT {e['alert']} {e['status'].upper()}: the primary model failed in {e['errors']} of "
                  f"{e['requests']} requests in 5 min ({100 * e['share']:.0f} %)")
        return len(events)

    with TestClient(api.app) as c:
        print("0. both models work:")
        before = ask(c, 1, "Які джерела є в корпусі?", 0)
        print("1. the primary model fails every call (FAULTS=model_503):")
        faults("model_503")
        for i in range(6):
            before = ask(c, i + 1, f"Які бюлетені є в корпусі? ({i + 1})", before)
        print("2. the fallback model fails too (FAULTS=model_503,fallback_503):")
        faults("model_503,fallback_503")
        before = ask(c, 1, "Які джерела є в корпусі?", before, fresh=True)      # past the cache: as a day later
        before = ask(c, 2, "Що є в корпусі?", before)
        print("3. both are back, 6 minutes later (the 60 s of the open circuit are over):")
        faults("")
        c.portal.call(api.app.state.rt.store.r.delete, "fo:open")       # what the TTL of Redis does after 60 s
        now[0] += 6 * 60
        for i in range(5):
            before = ask(c, i + 1, f"Які джерела є? ({i + 1})", before)
        s = c.get("/api/stats?minutes=10", headers=h).json()
        e = s["errors"]
        print(f"/api/stats (10 min): errors of the primary {e['provider_errors']}, by code "
              f"{ {k: v for k, v in e['provider_errors_by_code'].items() if v} }; answers of the fallback "
              f"{e['fallback_answers']}; last good answers {e['stale_answers']}; 503 {e['failed_503']}; "
              f"the circuit {s['failover']['breaker']}")


if __name__ == "__main__":
    main()
