"""A smoke test of the running service (CI: the image and Redis of compose.yaml with the fake model of
compose.smoke.yaml). It checks that the parts work together over the network: the health, the key (401), the schema
(422), an answer, the same answer from the cache of Redis, the stream (SSE), a batch job (202, then done), the limit
(429 with Retry-After).

    python -m agro.api.smoke [--url http://127.0.0.1:8000] [--key smoke-key-1]
    python -m agro.api.smoke --phase fallback --key smoke-key-2    # the service started with FAULTS=model_503
    python -m agro.api.smoke --phase stale --key smoke-key-2       # FAULTS=model_503,fallback_503

The three phases run one after another in CI (make docker-smoke): the production features working together, the
failover of step 5 included: the primary down -> the fallback answers and the circuit opens; both down -> the last
good answer of the question, marked (the honest degradation); a question never answered -> 503 with Retry-After.
"""

import argparse
import json
import sys
import time

import httpx


def check(ok: bool, what: str) -> None:
    print(f"  {'ok  ' if ok else 'FAIL'} {what}")
    if not ok:
        sys.exit(1)


def events(text: str) -> list[str]:
    return [line[len("event: "):] for line in text.splitlines() if line.startswith("event: ")]


STALE_Q = "Які джерела є в корпусі?"


def wait_ready(c: httpx.Client) -> dict:
    health = {}
    for _ in range(60):                             # the server may still be starting
        try:
            health = c.get("/api/health").json()
            if health["status"] == "ok":
                break
        except httpx.HTTPError:
            pass
        time.sleep(2)
    check(health.get("status") == "ok", f"health: {json.dumps(health)}")
    return health


def failover_phase(url: str, h: dict, phase: str) -> None:
    with httpx.Client(base_url=url, timeout=30) as c:
        wait_ready(c)
        if phase == "fallback":
            for i in range(3):
                r = c.post("/api/ask", json={"question": f"Запасна модель {i}?"}, headers=h).json()
                check(r["fallback"] and r["model"] == "fake/fallback" and not r["cached"],
                      f"the primary down: the fallback model answered ({r['model']})")
            with c.stream("POST", "/api/ask/stream", json={"question": "Запасна модель у стрімі?"}, headers=h) as s:
                kinds = events(s.read().decode("utf-8"))
            check("failover" in kinds and kinds[-2:] == ["answer", "done"], f"the stream: {' '.join(kinds)}")
            check(c.get("/api/health").json()["breaker"] == "open", "the circuit of the primary is open")
            stats = c.get("/api/stats", headers=h).json()["errors"]
            check(stats["fallback_answers"] >= 4 and stats["provider_errors"] >= 4, f"the signals: {stats}")
        else:
            fresh = {**h, "Cache-Control": "no-cache"}         # past the cache of 1 h: as a day later
            r = c.post("/api/ask", json={"question": STALE_Q}, headers=fresh)
            check(r.status_code == 200 and r.json()["stale"] and r.json()["answered_at"],
                  "both models down: the last good answer of the question, marked")
            r = c.post("/api/ask", json={"question": "Питання, якого ще ніхто не ставив?"}, headers=h)
            check(r.status_code == 503 and int(r.headers["Retry-After"]) > 0, "a new question: 503 with Retry-After")
    print(f"smoke test ({phase}) passed")


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--url", default="http://127.0.0.1:8000")
    p.add_argument("--key", default="smoke-key-1")
    p.add_argument("--phase", default="main", choices=["main", "fallback", "stale"])
    args = p.parse_args(argv)
    h = {"X-API-Key": args.key}
    if args.phase != "main":
        return failover_phase(args.url, h, args.phase)
    with httpx.Client(base_url=args.url, timeout=30) as c:
        for _ in range(60):                         # the server may still be starting
            try:
                health = c.get("/api/health").json()
                if health["status"] == "ok":
                    break
            except httpx.HTTPError:
                pass
            time.sleep(2)
        check(health.get("status") == "ok" and health["redis"] == "ok", f"health: {json.dumps(health)}")
        check(all(v == "ok" for v in health["mcp"].values()), "the MCP server of every user started")
        check(c.post("/api/ask", json={"question": "Тест?"}).status_code == 401, "no key: 401")
        check(c.post("/api/ask", json={"question": ""}, headers=h).status_code == 422, "an empty question: 422")
        first = c.post("/api/ask", json={"question": "Що є в корпусі?"}, headers=h)
        check(first.status_code == 200 and not first.json()["cached"], "an answer (JSON)")
        second = c.post("/api/ask", json={"question": "Що  є в корпусі? "}, headers=h).json()
        check(second["cached"] and second["answer"] == first.json()["answer"], "the same question from the cache")
        with c.stream("POST", "/api/ask/stream", json={"question": "Як справи?"}, headers=h) as r:
            kinds = events(r.read().decode("utf-8"))
        check(kinds[0] == "start" and kinds[-2:] == ["answer", "done"], f"the stream: {' '.join(kinds)}")
        job = c.post("/api/batch", json={"questions": ["Перше?", "Друге?"]}, headers=h)
        check(job.status_code == 202, "a batch job: 202")
        for _ in range(30):
            state = c.get(f"/jobs/{job.json()['job_id']}", headers=h).json()
            if state["status"] in ("done", "failed", "interrupted"):
                break
            time.sleep(1)
        check(state["status"] == "done" and state["processed"] == 2, f"the job: {state['status']}")
        other = c.post("/api/ask", json={"question": STALE_Q}, headers={"X-API-Key": "smoke-key-2"})
        check(other.status_code == 200, "an answer for the second key (the last good answer of the stale phase)")
        codes = [c.post("/api/ask", json={"question": f"Ліміт {i}?"}, headers=h) for i in range(12)]
        limited = [r for r in codes if r.status_code == 429]
        check(bool(limited) and 0 < int(limited[0].headers["Retry-After"]) <= 60, "the limit: 429 with Retry-After")
    print("smoke test passed")


if __name__ == "__main__":
    main()
