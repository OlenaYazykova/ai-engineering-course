"""The alert of the errors of the provider, shown without a provider and without money (make alert-demo).

The service starts in this process with Redis in memory (USE_FAKEREDIS=1) and the fake model of the smoke test
(AGRO_FAKE_LLM=1), and FAULTS=model_503 makes every call of the model fail as the provider would. Seven requests
-> 503; the alert fires on the 5th, once (the WARNING line ALERT ... and the event of GET /api/alerts; with
ALERT_WEBHOOK_URL a message). Then the provider is back, the clock moves 6 minutes, five requests -> 200, and the
alert is resolved, once.

    python -m agro.api.alert_demo
"""

import json
import logging
import os


def main() -> None:
    os.environ.update({"USE_FAKEREDIS": "1", "AGRO_FAKE_LLM": "1", "FAULTS": "model_503",
                       "API_KEYS": "demo-key:analyst", "API_RATE_PER_MINUTE": "100"})
    os.environ.setdefault("AGRO_LOG_DIR", os.path.join(".cache", "logs-alert-demo"))
    for k in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "ALERT_WEBHOOK_URL"):
        os.environ[k] = ""                            # the demo sends nothing anywhere (.env does not override these)
    from fastapi.testclient import TestClient

    from . import main as api, observe

    logging.basicConfig(level=logging.ERROR, format="%(levelname)s %(name)s %(message)s")   # the alert: printed below
    now = [observe.clock()]
    observe.clock = lambda: now[0]
    h = {"X-API-Key": "demo-key"}

    def ask(c, n: int, question: str, before: int) -> int:
        """One request; a new event of the alert is printed right after the request that caused it. Returns the
        number of events now."""
        r = c.post("/api/ask", json={"question": question}, headers=h)
        events = c.get("/api/alerts", headers=h).json()["events"]           # the newest first
        print(f"  request {n}: {r.status_code}, X-Trace-Id {r.headers['X-Trace-Id'][:12]}")
        for e in events[: len(events) - before][::-1]:
            print(f"  -> ALERT {e['alert']} {e['status'].upper()}: {e['errors']} of {e['requests']} requests to the "
                  f"model in 5 min failed at the provider ({100 * e['share']:.0f} %)")
        return len(events)

    with TestClient(api.app) as c:
        print("the provider fails every call (FAULTS=model_503):")
        before = 0
        for i in range(7):
            before = ask(c, i + 1, f"Які бюлетені є в корпусі? ({i + 1})", before)
        print(json.dumps(c.get("/api/alerts", headers=h).json(), ensure_ascii=False, indent=1))
        for agent in api.app.state.rt.agents.values():
            agent.faults = {}
        now[0] += 6 * 60
        print("\nthe provider answers again, 6 minutes later:")
        for i in range(5):
            before = ask(c, i + 1, f"Що є в корпусі? ({i + 1})", before)
        a = c.get("/api/alerts", headers=h).json()
        print(f"state: {a['state']}\nevents: " + ", ".join(f"{e['status']} at {e['at']}" for e in a["events"][::-1]))
        s = c.get("/api/stats?minutes=10", headers=h).json()
        print(f"/api/stats (10 min): errors {s['errors']}")


if __name__ == "__main__":
    main()
