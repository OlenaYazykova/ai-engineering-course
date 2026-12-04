"""A smoke test of the running service (CI: the image and Redis of compose.yaml with the fake model of
compose.smoke.yaml). It checks that the parts work together over the network: the health, the key (401), the schema
(422), an answer, the same answer from the cache of Redis, the stream (SSE), a batch job (202, then done), the limit
(429 with Retry-After).

    python -m agro.api.smoke [--url http://127.0.0.1:8000] [--key smoke-key-1]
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


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--url", default="http://127.0.0.1:8000")
    p.add_argument("--key", default="smoke-key-1")
    args = p.parse_args(argv)
    h = {"X-API-Key": args.key}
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
        codes = [c.post("/api/ask", json={"question": f"Ліміт {i}?"}, headers=h) for i in range(12)]
        limited = [r for r in codes if r.status_code == 429]
        check(bool(limited) and 0 < int(limited[0].headers["Retry-After"]) <= 60, "the limit: 429 with Retry-After")
    print("smoke test passed")


if __name__ == "__main__":
    main()
