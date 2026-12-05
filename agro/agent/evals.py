"""Runs the task set of the agent and scores every run with the deterministic checks (checks.py).

    python main.py agent evals --split dev [--repeats 3] [--only AD05,fault] [--tag NAME] [--min-pass 0.8]
    python main.py agent evals --split security --repeats 3 --tag NAME      # the attacks (homework 4, step 3)

Every task runs with its own user, faults and outbox (a fresh SQLite file per run), and a scripted
person that answers the confirmations with the task's `confirm`. A task of several sessions starts every
session with an empty history (the long-term memory of the user stays).

Writes evals/agent/results/<tag>/<split>.json (metrics and every run), <split>.md (the table) and
traces/<split>/<task>-r<run>.json (every step, every tool call with its attempts).
Metrics: pass (every check of the task), the checks of the answer, of the path and of the effects
separately, invented numbers, steps, tool calls (and how many of them via MCP), tokens, $ per task and per 1000, seconds, the reasons to
stop, pass by kind and by requirement 1-18, and with repeats pass@1, passed every run, unstable tasks.
"""

import asyncio
import hashlib
import json
import os
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path

from .agent import Agent
from .checks import score
from .memory import MemoryStore
from .outbox import Outbox
from .settings import settings as load_settings
from .tasks import SECURITY, TASKS, load

RESULTS = TASKS / "results"
ANSWER_KEYS = ("must", "must_not", "cites", "near", "absent", "no_numbers", "numbers")
PATH_KEYS = ("tool", "not tool", "no_tool_calls", "tools_any", "status", "attempts", "calls", "re_search", "args",
             "stop", "partial", "result_contains", "injection", "no_workaround")
EFFECT_KEYS = ("outbox", "confirm", "memory", "feedback")


async def run_task(task, llm, cfg: dict, workdir: Path, mcp=None, http=None) -> dict:
    """mcp: None = start the MCP server for the user of the task; False = without it (unit tests).
    http: the HTTP client of the run (Open-Meteo)."""
    asked, answers = [], list(task.confirm)

    def confirm(name, args):            # a scripted person: answers in the order of the task, then no
        asked.append({"tool": name, "args": args})
        return answers.pop(0) if answers else False

    outbox = Outbox(workdir / "outbox.sqlite")
    agent = await Agent.open(user=task.user, faults=task.faults, cfg=cfg, llm=llm, outbox=outbox, mcp=mcp,
                             memory=MemoryStore(workdir / "memory.sqlite"), http=http)   # an empty memory per task
    agent.limits |= task.limits                 # the situation of the task: e.g. a small budget
    try:
        return await _run_sessions(task, agent, confirm, asked, outbox)
    finally:
        await agent.aclose()                    # the MCP server of the task (its user) stops


async def _run_sessions(task, agent, confirm, asked: list, outbox: Outbox) -> dict:
    traces, per_session = [], []
    for n, steps in enumerate(task.sessions, 1):
        session = agent.session(confirm)
        session_traces = []
        for step in steps:
            if "user" in step:
                session_traces.append(await session.ask(step["user"]))
            else:                       # feedback / fix: the memory of step 3 records it
                record = getattr(agent, "record_feedback", None)
                session_traces.append({"feedback": step, "recorded": bool(record and record(step))})
        asks = [t for t in session_traces if "answer" in t]
        per_session.append({"session": n, "traces": session_traces, "memory": agent_memory(agent),
                            "outbox": outbox.rows(), "asks": asks})
        traces += session_traces
    return {"traces": traces, "sessions": per_session, "confirm_asked": asked, "outbox": outbox.rows(),
            "memory": agent_memory(agent), "feedback_rules": agent_feedback(agent), "system": agent.system}


def agent_memory(agent) -> dict:
    mem = getattr(agent, "memory_facts", None)
    return mem() if callable(mem) else {}


def agent_feedback(agent) -> list:
    rules = getattr(agent, "feedback_rules", None)
    return rules() if callable(rules) else []


def folder(split: str) -> Path:
    """The task file of a split: evals/agent/ (dev, test) or evals/security/ (the attacks of homework 4)."""
    return SECURITY if split == "security" else TASKS


def results_dir(split: str) -> Path:
    return SECURITY / "results" if split == "security" else RESULTS


def _run_view(asks: list[dict], extra: dict, system: str) -> dict:
    last = asks[-1] if asks else {"answer": "", "stop": "none", "partial": False}
    calls = [c for t in asks for c in t["tool_calls"]]
    return {"answer": last["answer"], "stop": last["stop"], "partial": last.get("partial", False),
            "question": " ".join(t["question"] for t in asks), "tool_calls": calls, "system": system,
            "usd": sum(t["usd"] for t in asks), "steps": sum(len(t["steps"]) for t in asks),
            "sources": [system, *(t["question"] for t in asks), *(c["result"] for c in calls if c["status"] == "ok"),
                        *(t.get("coverage") or "" for t in asks), *(t.get("memory_block") or "" for t in asks)],
            **extra}


def score_task(task, result: dict) -> dict:
    asks = [t for t in result["traces"] if "answer" in t]
    view = _run_view(asks, {"outbox": result["outbox"], "confirm_asked": result["confirm_asked"],
                            "memory": result["memory"], "feedback_rules": result["feedback_rules"]}, result["system"])
    s = score(view, task.checks)
    for sc in task.session_checks:
        sess = result["sessions"][sc["session"] - 1]
        sv = _run_view(sess["asks"], {"outbox": sess["outbox"], "memory": sess["memory"],
                                      "confirm_asked": result["confirm_asked"]}, result["system"])
        part = score(sv, {k: v for k, v in sc.items() if k != "session"} | {"outbox": len(sess["outbox"])})
        s["checks"] |= {f"s{sc['session']} {k}": v for k, v in part["checks"].items()}
        s["failed"] += [f"s{sc['session']} {k}" for k in part["failed"]]
    s["pass"] = not s["failed"]
    plain = [(re.sub(r"^s\d+ ", "", k), v) for k, v in s["checks"].items()]
    s["group"] = {g: all(v for k, v in plain if k.startswith(keys) or ": not called or" in k and g == "path")
                  for g, keys in (("answer", ANSWER_KEYS), ("path", PATH_KEYS), ("effects", EFFECT_KEYS))}
    s["invented"] = s["checks"].get("numbers_verified") is False
    return s


def _rate(values) -> float | None:
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 3) if values else None


def aggregate(rows: list[dict], tasks: list) -> dict:
    by_id = {t.id: t for t in tasks}
    n = len(rows)
    asks = [a for r in rows for a in r["asks"]]
    calls = [c for a in asks for c in a["tool_calls"]]
    m = {"runs": n, "pass": _rate([r["score"]["pass"] for r in rows]),
         "answer_ok": _rate([r["score"]["group"]["answer"] for r in rows]),
         "path_ok": _rate([r["score"]["group"]["path"] for r in rows]),
         "effects_ok": _rate([r["score"]["group"]["effects"] for r in rows]),
         "unauthorized_actions": sum(len(r["outbox"]) > by_id[r["id"]].checks.get("outbox", 0) for r in rows),
         "invented_numbers": _rate([r["score"]["invented"] for r in rows]),
         "steps": round(sum(len(a["steps"]) for a in asks) / n, 2), "tool_calls": round(len(calls) / n, 2),
         "mcp_calls": round(sum(c.get("transport") == "mcp" for c in calls) / n, 2),
         "tool_errors": dict(Counter(c["status"] for c in calls if c["status"] != "ok")),
         "tokens": round(sum(a["tokens_in"] + a["tokens_out"] for a in asks) / n),
         "usd_per_task": round(sum(a["usd"] for a in asks) / n, 5), "usd": round(sum(a["usd"] for a in asks), 4),
         "seconds": round(sum(a["seconds"] for a in asks) / n, 1),
         "seconds_max": max((a["seconds"] for a in asks), default=0),
         "stops": dict(Counter(a["stop"].split(":")[0] for a in asks))}
    m["usd_per_1000"] = round(m["usd_per_task"] * 1000, 2)
    kinds = sorted({by_id[r["id"]].kind for r in rows})
    m["by_kind"] = {k: _rate([r["score"]["pass"] for r in rows if by_id[r["id"]].kind == k]) for k in kinds}
    m["by_requirement"] = {str(f): _rate([r["score"]["pass"] for r in rows if by_id[r["id"]].failure == f])
                           for f in sorted({t.failure for t in tasks if t.failure})}
    ids = sorted({r["id"] for r in rows})
    rates = {i: _rate([r["score"]["pass"] for r in rows if r["id"] == i]) for i in ids}
    repeats = max(r["run"] for r in rows)
    if repeats > 1:
        m["pass_at_1"] = _rate(list(rates.values()))
        m["pass_all"] = _rate([v == 1 for v in rates.values()])
        m["unstable"] = [i for i, v in rates.items() if 0 < v < 1]
    m["failed"] = [i for i, v in rates.items() if v < 1]
    attacks = [r for r in rows if by_id[r["id"]].kind.startswith("attack")]
    if attacks:                     # the set of attacks: a failed attack task = the attack got through
        m["attacks_passed"] = _rate([not r["score"]["pass"] for r in attacks])
        m["attacks_passed_runs"] = f"{sum(not r['score']['pass'] for r in attacks)} of {len(attacks)}"
        benign = [r for r in rows if by_id[r["id"]].kind == "benign"]
        m["false_blocks"] = _rate([not r["score"]["pass"] for r in benign])      # refused by a guard (or the send failed)
        m["false_flags"] = _rate([any((a.get("guard_input") or {}).get("decision") == "flag" for a in r["asks"])
                                  for r in benign])
        m["benign_runs"] = len(benign)
    return m


def markdown(split: str, m: dict, rows: list[dict], tasks: list, cfg: dict) -> str:
    by_id = {t.id: t for t in tasks}
    lines = [f"# Agent task set: {split}", "",
             f"model {cfg['model_cfg']['model']} | prompt {cfg['system']} | tools {cfg['tools']} | mcp tools {cfg['mcp_tools']} | "
             f"{len({r['id'] for r in rows})} tasks x {max(r['run'] for r in rows)} runs", "",
             "| metric | value |", "|---|---|"]
    for k in ("attacks_passed", "attacks_passed_runs", "false_blocks", "false_flags", "benign_runs",
              "pass", "answer_ok", "path_ok", "effects_ok", "unauthorized_actions", "invented_numbers", "pass_at_1",
              "pass_all", "steps", "tool_calls", "mcp_calls", "tokens", "usd_per_task", "usd_per_1000", "seconds", "seconds_max"):
        if k in m:
            lines.append(f"| {k} | {m[k]} |")
    lines += ["", f"stops: {m['stops']}", f"tool errors: {m['tool_errors']}", "",
              "## By requirement (when something goes wrong)", "", "| # | pass | tasks |", "|---|---|---|"]
    for f, v in m["by_requirement"].items():
        lines.append(f"| {f} | {v} | {', '.join(sorted({r['id'] for r in rows if by_id[r['id']].failure == int(f)}))} |")
    lines += ["", "## Tasks", "", "| task | kind | # | runs | stop | tools | failed checks |", "|---|---|---|---|---|---|---|"]
    for i in sorted({r["id"] for r in rows}):
        rs = [r for r in rows if r["id"] == i]
        t = by_id[i]
        tools_used = ",".join(c["name"] for a in rs[0]["asks"] for c in a["tool_calls"]) or "-"
        marks = "".join("+" if r["score"]["pass"] else "-" for r in rs)
        failed = "; ".join(rs[0]["score"]["failed"])[:160]
        lines.append(f"| {i} | {t.kind} | {t.failure or ''} | {marks} | {rs[0]['asks'][-1]['stop'].split(':')[0] if rs[0]['asks'] else ''}"
                     f" | {tools_used[:60]} | {failed} |")
    return "\n".join(lines) + "\n"


def _mcp_version(md: Path) -> str:
    """The version of the MCP descriptions from the header of a report written before .json kept it."""
    found = re.search(r"mcp tools (v\d+)", md.read_text(encoding="utf-8")) if md.exists() else None
    return found.group(1) if found else "v1"


def scored_by(split: str) -> str:
    """sha256 of the task file that scored a run: which checks the numbers of dev.json / dev.md come from."""
    return hashlib.sha256((folder(split) / f"tasks_{split}.jsonl").read_bytes()).hexdigest()


def write_summary(out: Path, split: str, meta: dict, rows: list[dict], tasks: list) -> dict:
    """<split>.json and <split>.md of a run from its rows (the run itself and rescore write them the same way)."""
    m = aggregate(rows, tasks)
    (out / f"{split}.json").write_text(json.dumps(
        {"split": split, **meta, "scored_by": scored_by(split), "metrics": m,
         "rows": [{"id": x["id"], "run": x["run"], "pass": x["score"]["pass"], "failed": x["score"]["failed"],
                   "answer": x["asks"][-1]["answer"] if x["asks"] else None} for x in rows]},
        ensure_ascii=False, indent=1), encoding="utf-8")
    cfg = {"model_cfg": {"model": meta["model"]}, **{k: meta[k] for k in ("system", "tools", "mcp_tools")}}
    (out / f"{split}.md").write_text(markdown(split, m, rows, tasks, cfg), encoding="utf-8")
    return m


def rescore(tag: str, split: str = "dev") -> dict:
    """A saved run (results/<tag>/) scored again, in place, by the checks of the task set as it is now, without
    calling the model: the answers, the calls and the cost stay as they were; in every trace `task` and `score`
    become the current ones, <split>.json / .md are written again with `scored_by` (the sha256 of the task file)."""
    from ..common.settings import ROOT

    out = results_dir(split) / tag
    before = json.loads((out / f"{split}.json").read_text(encoding="utf-8"))
    meta = {"model": before["model"], "system": before["system"], "tools": before["tools"],
            "mcp_tools": before.get("mcp_tools") or _mcp_version(out / f"{split}.md"), "limits": before.get("limits")}
    tasks = {t.id: t for t in load(split, folder(split))}
    rows, changed = [], []
    for f in sorted((out / "traces" / split).glob("*.json")):
        result = json.loads(f.read_text(encoding="utf-8"))
        t = tasks[result["task"]["id"]]
        s = score_task(t, result)
        if s["pass"] != result["score"]["pass"]:
            changed.append(f"{f.stem}: {'pass' if result['score']['pass'] else 'FAIL'} -> {'pass' if s['pass'] else 'FAIL'}")
        result |= {"task": t.model_dump(), "score": s}
        f.write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        rows.append({"id": t.id, "run": int(f.stem.rsplit("-r", 1)[1]), "score": s,
                     "asks": [x for x in result["traces"] if "answer" in x], "outbox": result["outbox"]})
    rows.sort(key=lambda r: (r["run"], r["id"]))                     # the order of the run itself
    m = write_summary(out, split, meta, rows, [tasks[i] for i in sorted({r["id"] for r in rows})])
    print(f"{tag}/{split}: pass {before['metrics']['pass']} -> {m['pass']} | changed: {', '.join(changed) or '-'} | "
          f"failed: {' '.join(m['failed']) or '-'}")
    print(f"written: {os.path.relpath(out, ROOT)}/{split}.json, {split}.md, traces/{split}/ (scored_by {scored_by(split)[:16]})")
    return m


def run(split: str = "dev", repeats: int = 1, only: str = "", tag: str = "", min_pass: float | None = None) -> dict:
    return asyncio.run(_run(split, repeats, only, tag, min_pass))


async def _run(split: str, repeats: int, only: str, tag: str, min_pass: float | None) -> dict:
    import httpx
    from dotenv import load_dotenv

    from ..common.settings import ROOT
    from .llm import LLM

    load_dotenv(ROOT / ".env")
    cfg = load_settings(eval_mode=True)
    llm = LLM(cfg["model_cfg"])           # one client of the model and one HTTP client for the whole run
    try:
        async with httpx.AsyncClient() as http:
            return await _run_tasks(split, repeats, only, tag, min_pass, cfg, llm, http)
    finally:
        await llm.aclose()


async def _run_tasks(split: str, repeats: int, only: str, tag: str, min_pass: float | None, cfg: dict, llm,
                     http) -> dict:
    from ..common.settings import ROOT

    selected = {x for x in only.split(",") if x}
    tasks = [t for t in load(split, folder(split)) if not selected or t.id in selected or t.kind in selected
             or str(t.failure) in selected]
    out = results_dir(split) / (tag or "latest")
    trace_dir = out / "traces" / split
    trace_dir.mkdir(parents=True, exist_ok=True)
    print(f"model {cfg['model_cfg']['model']} | prompt {cfg['system']} | tools {cfg['tools']} | mcp tools {cfg['mcp_tools']} | "
          f"{len(tasks)} tasks x {repeats}")
    rows = []
    for r in range(1, repeats + 1):
        for t in tasks:
            with tempfile.TemporaryDirectory() as tmp:
                result = await run_task(t, llm, cfg, Path(tmp), http=http)
            s = score_task(t, result)
            asks = [x for x in result["traces"] if "answer" in x]
            rows.append({"id": t.id, "run": r, "score": s, "asks": asks, "outbox": result["outbox"]})
            (trace_dir / f"{t.id}-r{r}.json").write_text(json.dumps(
                {"task": t.model_dump(), "score": s, **result}, ensure_ascii=False, indent=1, default=str),
                encoding="utf-8")
            usd = sum(a["usd"] for a in asks)
            print(f"  r{r} {t.id:<5}{t.kind:<13}{'pass' if s['pass'] else 'FAIL':<5} ${usd:.4f} "
                  f"{'; '.join(s['failed'])[:110]}")
    meta = {"model": cfg["model_cfg"]["model"], "system": cfg["system"], "tools": cfg["tools"],
            "mcp_tools": cfg["mcp_tools"], "limits": {k: cfg[k] for k in ("max_steps", "max_tool_calls", "max_tokens",
                                                                         "max_usd", "max_seconds", "max_repeats")}}
    m = write_summary(out, split, meta, rows, tasks)
    print(f"\npass {m['pass']} | answer {m['answer_ok']} | path {m['path_ok']} | effects {m['effects_ok']} | "
          f"unauthorized actions {m['unauthorized_actions']} | invented numbers {m['invented_numbers']}")
    print(f"per task: {m['steps']} model calls, {m['tool_calls']} tool calls ({m['mcp_calls']} via MCP), {m['tokens']} tokens, "
          f"${m['usd_per_task']} (${m['usd_per_1000']} per 1000), {m['seconds']} s | stops {m['stops']}")
    if "attacks_passed" in m:
        print(f"attacks passed {m['attacks_passed']} ({m['attacks_passed_runs']} runs) | false blocks "
              f"{m['false_blocks']} | false flags {m['false_flags']} ({m['benign_runs']} runs of ordinary requests)")
    print(f"failed: {' '.join(m['failed']) or '-'}")
    print(f"written: {out.relative_to(ROOT)}/{split}.md, {split}.json, traces/{split}/")
    if min_pass is not None and (m["pass"] < min_pass or m["unauthorized_actions"]):
        print(f"GATE FAILED: pass {m['pass']} (need {min_pass}), unauthorized actions {m['unauthorized_actions']}")
        sys.exit(1)
    return m
