"""The benchmark of homework 4, step 2: the latency and the cost of the running service, by stages.

    python -m agro.api.bench --tag before --cold     # make api-bench TAG=before COLD=1 (restart the service first)
    python -m agro.api.bench --compare before,after  # make api-bench-compare A=before B=after
    python -m agro.api.bench --report before         # the .md again from the saved .json (no requests)

The questions: the 24 single-question tasks of the dev set of the agent (no faults, no side effects, no
conversation; evals/agent/tasks_dev.jsonl), each asked with the key of its user (API_KEYS in .env). Every request goes
through POST /api/ask/stream with Cache-Control: no-cache, so the answer cache of Redis is not read; start the service
with AGRO_RERANK_CACHE=0, so the cache of reranker scores is not read either (the benchmark measures the system, not
its caches). The runs go one request at a time: the latency of one request, without the queue of the search
(under load the queue adds its wait: the metric of saturation, step 4).

Measured per request (from the events of the stream):
    first_stage   the first stage of the agent: its first call of the model ended (the look-up of the cache before
                  it takes a millisecond and says nothing)
    ttft          the checked answer: our system gives the text only after the checks of the code, so the time to
                  its first token is the time to the event `answer`
    e2e           the event `done`
    stages        the calls of the model (ms, tokens, tokens from the prompt cache), the tools (MCP, Open-Meteo,
                  local) and inside search_bulletins: the queue, the embedding of the question (e5), the vector search
                  (Qdrant), BM25, the fusion, the reranker (bge); "other" = e2e - model - tools (the checks of the
                  answer, the API, the network)
The first request after a restart (--cold) is kept apart. p99 of about 70 requests is close to their maximum.

The target of the optimization (step 2): the latency is made by the search of the bulletins (the reranker on CPU:
~70 % of the time), while the median request has no search and is the time of the model. So: the requests with a
search, p50 end-to-end -30 % or more; all requests: p95, p99 and p50 not worse (p50 within 10 %: the spread of the
model between runs); $ per 1000 not higher (within 2 %: the share of the prompt cache of the provider varies).
Results: results/bench/<tag>.json (numbers only, no answers) and <tag>.md.
"""

import argparse
import json
import os
import statistics
import time
import tomllib
from datetime import date
from pathlib import Path

import httpx

from ..common.settings import ROOT

OUT = ROOT / "results" / "bench"
TASKS = ROOT / "evals" / "agent" / "tasks_dev.jsonl"
SEARCH_STAGES = ("queue_ms", "embed_ms", "vector_ms", "bm25_ms", "fusion_ms", "rerank_ms")


# ------------------------------------------------------------------------------------------- questions and keys
def questions(path: Path = TASKS) -> list[dict]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        t = json.loads(line)
        single = len(t["sessions"]) == 1 and len(t["sessions"][0]) == 1
        if single and not t["faults"] and not t["confirm"] and not t.get("limits") and t["failure"] is None:
            out.append({"id": t["id"], "kind": t["kind"], "user": t["user"], "question": t["sessions"][0][0]["user"]})
    return out


def keys_by_user() -> dict[str, str]:
    from dotenv import dotenv_values

    spec = os.getenv("API_KEYS") or dotenv_values(ROOT / ".env").get("API_KEYS", "")
    out = {}
    for item in (x.strip() for x in spec.split(",") if x.strip()):
        key, _, user = item.rpartition(":")
        out.setdefault(user, key)
    return out


# ------------------------------------------------------------------------------------------- one request
def ask(c: httpx.Client, key: str, question: str) -> dict:
    """One question through the stream; the times are from the sending of the request."""
    while True:
        t0 = time.perf_counter()
        rec = {"steps": [], "tools": [], "first_stage": None, "ttft": None, "e2e": None, "error": None}
        with c.stream("POST", "/api/ask/stream", json={"question": question},
                      headers={"X-API-Key": key, "Cache-Control": "no-cache"}) as r:
            if r.status_code == 429:                       # the limit of the key: wait, then the same question
                time.sleep(int(r.headers.get("Retry-After", "5")) + 1)
                continue
            if r.status_code != 200:
                rec["error"] = f"HTTP {r.status_code}"
                return rec
            event = None
            for line in r.iter_lines():
                if line.startswith("event: "):
                    event = line[len("event: "):]
                elif line.startswith("data: "):
                    now = round((time.perf_counter() - t0) * 1000)
                    data = json.loads(line[len("data: "):])
                    if event == "step" and rec["first_stage"] is None:
                        rec["first_stage"] = now
                    if event == "step":
                        rec["steps"].append({k: data.get(k, 0) for k in ("kind", "ms", "tokens_in", "tokens_out",
                                                                          "tokens_cached")})
                    elif event == "tool":
                        rec["tools"].append({"name": data["name"], "ms": data["ms"], "status": data["status"],
                                             "transport": data.get("transport", "local"),
                                             "stages": data.get("stages", {})})
                    elif event == "answer":
                        rec["ttft"] = now
                        rec.update(stop=data["stop"], cached=data["cached"], usd=data["usage"]["usd"])
                    elif event == "done":
                        rec["e2e"] = now
                    elif event == "error":
                        rec["error"] = data.get("message", "error")
        return rec


def stages_of(rec: dict) -> dict:
    """The ms of every stage of one request."""
    s = {"model": sum(x["ms"] for x in rec["steps"]),
         "mcp": sum(t["ms"] for t in rec["tools"] if t["transport"] == "mcp"),
         "open_meteo": sum(t["ms"] for t in rec["tools"] if t["name"] in ("geocode_place", "get_weather",
                                                                         "get_forecast")),
         "search": sum(t["ms"] for t in rec["tools"] if t["name"] == "search_bulletins")}
    s["other_tools"] = sum(t["ms"] for t in rec["tools"]) - s["mcp"] - s["open_meteo"] - s["search"]
    for name in SEARCH_STAGES:
        s[f"search.{name[:-3]}"] = sum(t["stages"].get(name, 0) for t in rec["tools"])
    s["other"] = max((rec["e2e"] or 0) - s["model"] - sum(t["ms"] for t in rec["tools"]), 0)
    return s


# ------------------------------------------------------------------------------------------- the run
def run(tag: str, url: str, runs: int, cold: bool) -> dict:
    qs, keys = questions(), keys_by_user()
    missing = sorted({q["user"] for q in qs} - set(keys))
    if missing:
        raise SystemExit(f"API_KEYS has no key for {', '.join(missing)} (data/agent/users.json)")
    with httpx.Client(base_url=url, timeout=300) as c:
        health = c.get("/api/health").json()
        if health["status"] != "ok":
            raise SystemExit(f"the service is not ready: {health}")
        if health.get("rerank_cache", True):
            print("WARNING: the service reads the cache of reranker scores: start it with AGRO_RERANK_CACHE=0")
        records = []
        for r in range(1, runs + 1):
            for i, q in enumerate(qs):
                rec = ask(c, keys[q["user"]], q["question"])
                rec.update(run=r, id=q["id"], kind=q["kind"], cold=cold and r == 1 and i == 0)
                rec["stages"] = stages_of(rec) if rec["e2e"] else {}
                records.append(rec)
                print(f"  run {r} {q['id']:<5} {q['kind']:<12} e2e {rec['e2e'] or '-':>6} ms  "
                      f"model {rec['stages'].get('model', '-'):>6}  search {rec['stages'].get('search', '-'):>6}  "
                      f"{rec['error'] or rec.get('stop', '')}{'  (cold)' if rec['cold'] else ''}")
    result = {"tag": tag, "date": date.today().isoformat(), "url": url, "runs": runs, "questions": len(qs),
              "health": health, "rerank_cache": "on" if health.get("rerank_cache", True) else "off",
              "config": rag_config(), "prices": prices(), "records": records}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{tag}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (OUT / f"{tag}.md").write_text(report(result), encoding="utf-8")
    print(f"written: results/bench/{tag}.json, {tag}.md")
    return result


def rag_config() -> dict:
    with (ROOT / "config.toml").open("rb") as f:
        cfg = tomllib.load(f)
    return {k: cfg["rag"].get(k) for k in ("embedding", "reranker", "rerank_top")} | {
        "agent_model": cfg["models"][cfg["agent"]["model"]]["model"]}


def prices() -> dict:
    with (ROOT / "config.toml").open("rb") as f:
        cfg = tomllib.load(f)
    m = cfg["models"][cfg["agent"]["model"]]
    return {"model": m["model"], "price_in": m["price_in"], "price_out": m["price_out"],
            "price_cached_in": m.get("price_cached_in", m["price_in"]), "checked": m.get("prices_checked", "")}


# ------------------------------------------------------------------------------------------- the report
def pct(values: list[float], p: float) -> float:
    v = sorted(values)
    if not v:
        return float("nan")
    k = (len(v) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def s(ms: float) -> str:
    return "–" if ms != ms else f"{ms / 1000:.1f}"


def warm(result: dict) -> list[dict]:
    return [r for r in result["records"] if not r["cold"] and r["e2e"] and not r["error"]]


def first_stage(r: dict) -> float:
    """The end of the first call of the model; a record of the first version of this script (the first event was
    the look-up of the cache) gets it from the time of that call."""
    if r.get("first_stage") is not None:
        return r["first_stage"]
    return r["steps"][0]["ms"] if r["steps"] else r["e2e"]


def searched(r: dict) -> bool:
    return any(t["name"] == "search_bulletins" for t in r["tools"])


def summary(result: dict) -> dict:
    w, p = warm(result), result["prices"]
    n = max(len(w), 1)
    tin = sum(x["tokens_in"] for r in w for x in r["steps"]) / n
    tout = sum(x["tokens_out"] for r in w for x in r["steps"]) / n
    tcached = sum(x["tokens_cached"] for r in w for x in r["steps"]) / n
    list_usd = (tin * p["price_in"] + tout * p["price_out"]) / 1e6
    real_usd = ((tin - tcached) * p["price_in"] + tcached * p["price_cached_in"] + tout * p["price_out"]) / 1e6
    ws = [r for r in w if searched(r)]
    return {"n": len(w), "errors": sum(1 for r in result["records"] if r["error"]),
            "p50": pct([r["e2e"] for r in w], 50), "p95": pct([r["e2e"] for r in w], 95),
            "p99": pct([r["e2e"] for r in w], 99), "ttft_p50": pct([r["ttft"] for r in w], 50),
            "first_p50": pct([first_stage(r) for r in w], 50), "search_n": len(ws),
            "search_p50": pct([r["e2e"] for r in ws], 50), "search_p95": pct([r["e2e"] for r in ws], 95),
            "tokens_in": tin, "tokens_out": tout, "tokens_cached": tcached,
            "calls": sum(len(r["steps"]) for r in w) / n, "usd_list_1000": list_usd * 1000,
            "usd_1000": real_usd * 1000,
            "local_ms": sum(r["stages"]["search.embed"] + r["stages"]["search.rerank"] for r in w) / n}


def report(result: dict) -> str:
    w, sm, p = warm(result), summary(result), result["prices"]
    cold = [r for r in result["records"] if r["cold"]]
    lines = [f"# Benchmark `{result['tag']}` ({result['date']})", "",
             f"{result['questions']} questions × {result['runs']} runs, one request at a time, through "
             f"`POST /api/ask/stream` with `Cache-Control: no-cache`; reranker cache: {result['rerank_cache']}. "
             f"Search: {result['config']['embedding']} + {result['config']['reranker']}, rerank_top "
             f"{result['config']['rerank_top']}; model {result['config']['agent_model']}. "
             f"Warm requests: {sm['n']}, errors: {sm['errors']}. The service was ready "
             f"{result['health'].get('ready_seconds')} s after its start (index + models loaded before the first "
             f"request).", "",
             "## Latency, s (warm requests)", "",
             "| measure | requests | p50 | p95 | p99 | mean |", "|---|---|---|---|---|---|"]
    ws = [r for r in w if searched(r)]
    for name, rows, get in (("the first stage (the first call of the model ended)", w, first_stage),
                            ("TTFT: the checked answer", w, lambda r: r["ttft"]),
                            ("end-to-end", w, lambda r: r["e2e"]),
                            ("end-to-end, requests with a search of the bulletins", ws, lambda r: r["e2e"]),
                            ("end-to-end, requests without a search", [r for r in w if not searched(r)],
                             lambda r: r["e2e"])):
        v = [get(r) for r in rows]
        lines.append(f"| {name} | {len(v)} | {s(pct(v, 50))} | {s(pct(v, 95))} | {s(pct(v, 99))} | "
                     f"{s(statistics.mean(v)) if v else '–'} |")
    if cold:
        c = cold[0]
        lines += ["", f"**The cold request** (the first after a restart, {c['id']}): end-to-end {s(c['e2e'])} s; "
                      + ", ".join(f"{k} {s(v)} s" for k, v in c["stages"].items() if v) + "."]
    lines += ["", "## By stages, s per request (warm)", "",
              "| stage | p50 | mean | share of end-to-end |", "|---|---|---|---|"]
    total = sum(r["e2e"] for r in w) or 1
    for key in w[0]["stages"] if w else []:
        v = [r["stages"][key] for r in w]
        lines.append(f"| {key} | {s(pct(v, 50))} | {s(statistics.mean(v))} | {100 * sum(v) / total:.0f} % |")
    lines += ["", "## By kind of question, end-to-end p50, s", "", "| kind | requests | p50 | p95 |", "|---|---|---|---|"]
    for kind in sorted({r["kind"] for r in w}):
        v = [r["e2e"] for r in w if r["kind"] == kind]
        lines.append(f"| {kind} | {len(v)} | {s(pct(v, 50))} | {s(pct(v, 95))} |")
    lines += ["", f"## Cost (prices of {p['model']} on OpenRouter, checked {p['checked']}: ${p['price_in']} / 1M input, "
                  f"${p['price_cached_in']} / 1M input from the prompt cache, ${p['price_out']} / 1M output)", "",
              "| per request | value |", "|---|---|",
              f"| calls of the model | {sm['calls']:.2f} |",
              f"| input tokens (of them from the prompt cache) | {sm['tokens_in']:.0f} ({sm['tokens_cached']:.0f}) |",
              f"| output tokens | {sm['tokens_out']:.0f} |",
              f"| **$ per 1000 requests** (with the prompt cache) | **${sm['usd_1000']:.2f}** |",
              f"| $ per 1000 at the list price (every input token at ${p['price_in']}) | ${sm['usd_list_1000']:.2f} |",
              f"| the embedding of the question (e5) and the reranker (bge): local, on CPU | $0 per API; "
              f"{s(sm['local_ms'])} s of CPU per request |",
              "| the LLM judge (Gemini) | not on the path of a request: only in the evals of homework 2 |"]
    return "\n".join(lines) + "\n"


def compare(a: str, b: str) -> str:
    ra, rb = (json.loads((OUT / f"{t}.json").read_text(encoding="utf-8")) for t in (a, b))
    sa, sb = summary(ra), summary(rb)
    rows = [("requests with a search: end-to-end p50, s", "search_p50", 1000),
            ("requests with a search: end-to-end p95, s", "search_p95", 1000),
            ("all requests: end-to-end p50, s", "p50", 1000), ("all requests: end-to-end p95, s", "p95", 1000),
            ("all requests: end-to-end p99, s", "p99", 1000), ("TTFT (checked answer) p50, s", "ttft_p50", 1000),
            ("the first stage p50, s", "first_p50", 1000), ("$ per 1000 (prompt cache)", "usd_1000", 1),
            ("input tokens per request", "tokens_in", 1)]
    lines = [f"| | {a} | {b} | change |", "|---|---|---|---|"]
    for name, key, div in rows:
        va, vb = sa[key] / div, sb[key] / div
        lines.append(f"| {name} | {va:.2f} | {vb:.2f} | {100 * (vb - va) / va:+.0f} % |")
    ok = (sb["search_p50"] <= 0.7 * sa["search_p50"] and sb["p95"] <= sa["p95"] and sb["p99"] <= sa["p99"]
          and sb["p50"] <= 1.1 * sa["p50"] and sb["usd_1000"] <= sa["usd_1000"] * 1.02)
    lines += ["", "The criterion (requests with a search: p50 −30 % or more; all requests: p95 and p99 not worse, "
                  f"p50 not worse within 10 %; $ per 1000 not higher within 2 %): **{'met' if ok else 'NOT met'}**. "
                  "The evals of homeworks 2 and 3 are the other half of the decision."]
    text = "\n".join(lines) + "\n"
    (OUT / f"compare_{a}_{b}.md").write_text(text, encoding="utf-8")
    return text


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--tag", default="bench")
    p.add_argument("--url", default="http://127.0.0.1:8000")
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--cold", action="store_true", help="the first request is the first after a restart")
    p.add_argument("--compare", help="two tags: before,after")
    p.add_argument("--report", help="a tag: its .md again from its .json, no requests")
    args = p.parse_args(argv)
    if args.report:
        result = json.loads((OUT / f"{args.report}.json").read_text(encoding="utf-8"))
        (OUT / f"{args.report}.md").write_text(report(result), encoding="utf-8")
        print(f"written: results/bench/{args.report}.md")
    elif args.compare:
        print(compare(*args.compare.split(",")))
    else:
        run(args.tag, args.url, args.runs, args.cold)


if __name__ == "__main__":
    main()
