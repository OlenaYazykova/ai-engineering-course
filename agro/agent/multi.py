"""Several agents with roles (stretch of homework 3): an orchestrator and two agents under it.

    python -m agro.agent.multi ask "Як JRC оцінював кукурудзу у вересні 2024?"     # make agent-multi Q="..."
    python -m agro.agent.multi evals [--version v2] [--split dev] [--repeats 3]   # make agent-multi-evals

- the orchestrator (prompts/agent/orchestrator-<v>.txt) reads the question and decides who answers it: the agent of
  the documents, the agent of the field data, both (each gets its part) or nobody. It has no tools and writes no
  facts itself; when both agents answer, it joins their answers, each with its sources, without rewriting them.
- the two agents: the same loop of the agent (loop.run_turn), each with a part of the tools (VERSIONS); their
  prompt is the prompt of the main agent plus a role (docs-agent-<v>.txt, data-agent-<v>.txt).
  v1: documents = search_bulletins, list_bulletins; field data = every tool of the MCP server.
  v2: the roles by the source: everything of the bulletins (also get_bulletin_facts) is the agent of the documents,
  the agent of the field data has only the fields of the company; it writes the values as the tool gives them (not
  rounded to integers) and the direction of a deviation by the sign of deviation_pct.
  v3: v2 and a check of the route by code: the agent of the field data answers only about the data of the company,
  so a question sent to it that names nothing of the company (COMPANY: our / my, a field F-…, a mechanised unit, a
  cluster) goes to the agent of the documents; the trace says so (route_fixed_by_code).

Every check of the main agent applies to each of them unchanged (arguments, permissions of the MCP server, faults,
numbers and doc_id of the answer, one more try or the answer withdrawn). The question has one budget: an agent
gets what the orchestrator and the agent before it left. There is no send_report and no long-term memory in this
mode: it never changes anything outside the conversation. Nothing of the main agent changes.

The measurement (`evals`) runs the tasks of the kinds docs_only, data_only and routing of the task set through the
orchestrator, 3 times as the main agent, with the same checks (checks.py), and writes
evals/agent/results/multi/<split>.json, .md and the traces; compare_<split>.md puts it next to the saved run of the
main agent on the same tasks (results/<compare>/, nothing is run again). The other kinds are not for this mode by
construction: it has no send_report, no memory, and the faults of the tools are measured on the main agent.
"""

import asyncio
import json
import re
import sys
import tempfile
import time
from pathlib import Path

from .agent import Agent, start_mcp
from .llm import LLM, LLMError
from .loop import run_turn
from .memory import MemoryStore
from .outbox import Outbox
from .settings import PROMPTS
from .settings import settings as load_settings

MCP = None                                  # every tool of the MCP server
V2_ROLES = {"docs": ("docs-agent-v2.txt", ("search_bulletins", "list_bulletins", "get_bulletin_facts")),
            "data": ("data-agent-v2.txt", ("list_fields", "get_field_metric", "get_group_metric"))}
VERSIONS = {
    "v1": {"orchestrator": "orchestrator-v1.txt", "route_check": False,
           "roles": {"docs": ("docs-agent-v1.txt", ("search_bulletins", "list_bulletins")),
                     "data": ("data-agent-v1.txt", MCP)}},
    "v2": {"orchestrator": "orchestrator-v2.txt", "route_check": False, "roles": V2_ROLES},
    "v3": {"orchestrator": "orchestrator-v2.txt", "route_check": True, "roles": V2_ROLES},
}
LATEST = "v3"
# the question names something of the company: the stems catch every form of the word
COMPANY = re.compile(r"\bнаш\w*|\bмій\b|\bмо[яєїю]\w*|\bмого\b|\bour\b|\bmy\b|\bF-\d+|мехзаг\w*|кластер\w*", re.IGNORECASE)


def company_named(text: str) -> bool:
    return bool(COMPANY.search(text or ""))
KINDS = ("docs_only", "data_only", "routing")
HEADER = {"uk": {"docs": "За бюлетенями:", "data": "За даними наших полів:"},
          "en": {"docs": "From the bulletins:", "data": "From the data of our fields:"}}
NOBODY = {"uk": "Я відповідаю за бюлетенями Гідрометцентру та JRC і за даними полів компанії; це питання поза ними.",
          "en": "I answer from the bulletins of Ukrhydrometcenter and JRC and from the data of the company's fields; "
                "this question is outside them."}


def lang(text: str) -> str:
    from ..rag.answer import language

    return language(text)


def parse_route(text: str) -> dict:
    """The JSON of the orchestrator -> {"docs": part or None, "data": part or None}; anything else -> nobody."""
    found = re.search(r"\{.*\}", text or "", re.DOTALL)
    try:
        raw = json.loads(found.group(0)) if found else {}
    except json.JSONDecodeError:
        raw = {}
    return {k: (str(raw[k]).strip() if isinstance(raw.get(k), str) and raw[k].strip()
                and raw[k].strip().lower() != "null" else None) for k in ("docs", "data")}


class MultiAgent:
    """The orchestrator with the agents of the documents and of the field data. The interface of Agent that
    the task runs use (session(), system, aclose()), so evals._run_sessions runs it as it runs the main agent.
    The MCP server is started by `await MultiAgent.open(...)`; MultiAgent(mcp=False) works without it."""

    def __init__(self, user: str = "analyst", faults=None, eval_mode: bool = False, cfg: dict | None = None,
                 llm=None, outbox: Outbox | None = None, mcp=None, memory: MemoryStore | None = None,
                 version: str = LATEST, mcp_error: str | None = None, http=None):
        self.base = Agent(user=user, faults=faults, eval_mode=eval_mode, cfg=cfg, llm=llm, outbox=outbox, mcp=mcp,
                          memory=memory, disable={"send_report", "remember"}, mcp_error=mcp_error, http=http)
        self.cfg, self.llm, self.ctx, self.limits = self.base.cfg, self.base.llm, self.base.ctx, self.base.limits
        self.system, self.version = self.base.system, version
        spec = VERSIONS[version]
        self.orchestrator = (PROMPTS / spec["orchestrator"]).read_text(encoding="utf-8")
        self.route_check = spec["route_check"]
        every_mcp = self.base.mcp.names if self.base.mcp else []
        self.roles = {}
        for role, (prompt, tools) in spec["roles"].items():
            names = [n for n in self.base.names if n in (every_mcp if tools is MCP else tools)]
            self.roles[role] = {
                "system": f"{self.system}\n\n{(PROMPTS / prompt).read_text(encoding='utf-8').strip()}",
                "specs": [s for s in self.base.specs if s["function"]["name"] in names],
                "funcs": {n: self.base.funcs[n] for n in names}}

    @classmethod
    async def open(cls, user: str = "analyst", cfg: dict | None = None, eval_mode: bool = False, mcp=None,
                   **kw) -> "MultiAgent":
        cfg = cfg or load_settings(eval_mode)
        error = None
        if mcp is None:
            mcp, error = await start_mcp(user, cfg)
        return cls(user=user, cfg=cfg, mcp=mcp or False, mcp_error=error, **kw)

    def session(self, confirm=lambda name, args: False) -> "MultiSession":
        return MultiSession(self, confirm)

    async def aclose(self) -> None:
        await self.base.aclose()


def _left(limits: dict, used: dict) -> dict:
    """The budget of the question minus what was already spent: one budget for the orchestrator and the agents."""
    return limits | {"max_usd": max(limits["max_usd"] - used["usd"], 0.0),
                     "max_seconds": max(limits["max_seconds"] - used["seconds"], 0.0),
                     "max_tokens": max(limits["max_tokens"] - used["tokens"], 0),
                     "max_tool_calls": max(limits["max_tool_calls"] - used["tool_calls"], 0),
                     "max_steps": max(limits["max_steps"] - used["steps"], 1)}


class MultiSession:
    def __init__(self, multi: MultiAgent, confirm):
        self.m, self.confirm = multi, confirm

    async def ask(self, question: str, on_event=None) -> dict:
        m, t0 = self.m, time.monotonic()
        trace = {"question": question, "answer": "", "stop": "answer", "partial": False, "steps": [],
                 "tool_calls": [], "tokens_in": 0, "tokens_out": 0, "usd": 0.0, "seconds": 0.0, "checks": {},
                 "route": {}, "agents": {}}
        try:
            reply = await m.llm.chat([{"role": "system", "content": m.orchestrator},
                                      {"role": "user", "content": question}], None, 200)
        except LLMError as e:
            from .loop import MODEL_DOWN

            trace.update(answer=MODEL_DOWN[lang(question)], stop=f"model_error: {e}")
            trace["seconds"] = round(time.monotonic() - t0, 2)
            return trace
        trace["steps"].append({"kind": "route", "content": reply.content, "tool_calls": [],
                               "tokens_in": reply.tokens_in, "tokens_out": reply.tokens_out})
        trace["tokens_in"], trace["tokens_out"] = reply.tokens_in, reply.tokens_out
        trace["usd"] = m.llm.usd(reply.tokens_in, reply.tokens_out)
        route = parse_route(reply.content)
        if m.route_check and route["data"] and not company_named(question):
            trace["route_model"] = route                 # the agent of the field data is only for the company's data
            route = {"docs": route["docs"] or route["data"], "data": None}
            trace["route_fixed_by_code"] = "data → docs"
        trace["route"] = route
        roles = [r for r in ("docs", "data") if route[r]]
        if not roles:
            trace["answer"] = NOBODY[lang(question)]
            trace["seconds"] = round(time.monotonic() - t0, 2)
            return trace

        ctx = m.ctx.for_request()                  # this question only
        ctx.cache["user_text"] = question          # the checks of the arguments go by what the user said
        answers = []
        for role in roles:
            used = {"usd": trace["usd"], "seconds": time.monotonic() - t0, "tokens": trace["tokens_in"]
                    + trace["tokens_out"], "tool_calls": len(trace["tool_calls"]), "steps": len(trace["steps"])}
            part = question if len(roles) == 1 else f"{question}\n\n({route[role]})"
            ctx.cache["session_calls"] = []
            r = m.roles[role]
            sub = await run_turn(m.llm, part, system=r["system"], history=[], specs=r["specs"], funcs=r["funcs"],
                                 ctx=ctx, confirm=self.confirm, limits=_left(m.limits, used),
                                 max_tokens=m.cfg["answer_max_tokens"], partial_max_tokens=m.cfg["partial_max_tokens"],
                                 partial_reserve=m.cfg["partial_reserve_seconds"], on_event=on_event)
            n = len(trace["steps"])
            trace["steps"] += [s | {"agent": role} for s in sub["steps"]]
            trace["tool_calls"] += [c | {"agent": role, "step": c["step"] + n} for c in sub["tool_calls"]]
            for k in ("tokens_in", "tokens_out", "usd"):
                trace[k] += sub[k]
            trace["checks"][role] = sub["checks"]
            trace["agents"][role] = {"question": part, "answer": sub["answer"], "stop": sub["stop"],
                                     "partial": sub["partial"]}
            for k in ("coverage", "conflict_note", "completed_by_code"):
                if sub.get(k):
                    trace[k] = sub[k]
            if sub["stop"] != "answer" and trace["stop"] == "answer":
                trace["stop"] = sub["stop"]
            trace["partial"] = trace["partial"] or sub["partial"]
            answers.append((role, sub["answer"]))
        if len(answers) == 1:
            trace["answer"] = answers[0][1]
        else:                                   # each answer with its own sources; nothing is rewritten
            head = HEADER[lang(question)]
            trace["answer"] = "\n\n".join(f"{head[role]}\n{text}" for role, text in answers)
        trace["usd"] = round(trace["usd"], 6)
        trace["seconds"] = round(time.monotonic() - t0, 2)
        return trace


# ------------------------------------------------------------------------------------------------ commands
def ask(question: str, user: str = "analyst", as_json: bool = False, version: str = LATEST) -> dict:
    from dotenv import load_dotenv

    from ..common.settings import ROOT

    load_dotenv(ROOT / ".env")

    async def run() -> dict:
        import httpx

        cfg = load_settings()
        llm = LLM(cfg["model_cfg"])
        async with httpx.AsyncClient() as http:
            multi = await MultiAgent.open(user=user, cfg=cfg, llm=llm, version=version, http=http)
            try:
                return await multi.session().ask(question)
            finally:
                await multi.aclose()
                await llm.aclose()

    trace = asyncio.run(run())
    if as_json:
        print(json.dumps(trace, ensure_ascii=False, indent=1, default=str))
        return trace
    agents = ", ".join(f"{r}: {q!r}" for r, q in trace["route"].items() if q) or "nobody"
    print(f"orchestrator {version} -> {agents}")
    for c in trace["tool_calls"]:
        print(f"  [{c['agent']}] {c['name']} {c['status']} {c.get('transport', '')}")
    print(f"\n{trace['answer']}\n\n{len(trace['steps'])} model calls, {len(trace['tool_calls'])} tool calls, "
          f"${trace['usd']:.4f}, {trace['seconds']} s, stop {trace['stop']}")
    return trace


def _rows_of(out: Path, split: str, ids: set) -> list[dict]:
    """The rows of a saved run (its traces) for the tasks `ids`, as the run itself made them."""
    rows = []
    for f in sorted((out / "traces" / split).glob("*.json")):
        result = json.loads(f.read_text(encoding="utf-8"))
        if result["task"]["id"] in ids:
            rows.append({"id": result["task"]["id"], "run": int(f.stem.rsplit("-r", 1)[1]), "score": result["score"],
                         "asks": [x for x in result["traces"] if "answer" in x], "outbox": result["outbox"]})
    return rows


def compare(split: str, tasks: list, runs: dict) -> str:
    """A markdown table: the same tasks, the main agent (a saved run) and the orchestrator."""
    from .evals import aggregate

    kinds = ", ".join(sorted({t.kind for t in tasks}))
    lines = [f"# The same {len(tasks)} tasks of {split} ({kinds}): the main agent and the orchestrator", "",
             ("| | runs | pass | model calls per task | tool calls per task | $ per task | actions without permission "
              "| invented numbers |"), "|---|---|---|---|---|---|---|---|"]
    for name, rows in runs.items():
        m = aggregate(rows, tasks)
        lines.append(f"| {name} | {len({r['id'] for r in rows})} × {max(r['run'] for r in rows)} | {m['pass']} | "
                     f"{m['steps']} | {m['tool_calls']} | {m['usd_per_task']:.5f} | {m['unauthorized_actions']} | "
                     f"{m['invented_numbers']} |")
    return "\n".join(lines) + "\n"


def evals(split: str = "dev", kinds: str = ",".join(KINDS), tag: str = "", repeats: int = 3,
          against: str = "v6", version: str = LATEST) -> dict:
    """The tasks of `kinds` through the orchestrator, `repeats` times, scored by the checks of the task set."""
    return asyncio.run(_evals(split, kinds, tag, repeats, against, version))


async def _evals(split: str, kinds: str, tag: str, repeats: int, against: str, version: str) -> dict:
    import httpx
    from dotenv import load_dotenv

    from ..common.settings import ROOT
    from .evals import RESULTS, _run_sessions, score_task, write_summary
    from .tasks import load

    load_dotenv(ROOT / ".env")
    cfg = load_settings(eval_mode=True)
    llm = LLM(cfg["model_cfg"])
    http = httpx.AsyncClient()
    wanted = set(kinds.split(","))
    tasks = [t for t in load(split) if t.kind in wanted]
    out = RESULTS / (tag or f"multi_{version}")
    (out / "traces" / split).mkdir(parents=True, exist_ok=True)
    print(f"orchestrator {version} + agents of documents and field data | prompt {cfg['system']} | "
          f"{len(tasks)} tasks of {', '.join(sorted(wanted))} x {repeats}")
    rows = []
    for run, t in ((r, t) for r in range(1, repeats + 1) for t in tasks):
        asked, answers = [], list(t.confirm)

        def confirm(name, args, asked=asked, answers=answers):   # a scripted person, as in evals.run_task
            asked.append({"tool": name, "args": args})
            return answers.pop(0) if answers else False

        with tempfile.TemporaryDirectory() as tmp:
            outbox = Outbox(Path(tmp) / "outbox.sqlite")
            multi = await MultiAgent.open(user=t.user, faults=t.faults, cfg=cfg, llm=llm, outbox=outbox,
                                          memory=MemoryStore(Path(tmp) / "memory.sqlite"), version=version, http=http)
            multi.limits |= t.limits
            try:
                result = await _run_sessions(t, multi, confirm, asked, outbox)
            finally:
                await multi.aclose()
        s = score_task(t, result)
        asks = [x for x in result["traces"] if "answer" in x]
        rows.append({"id": t.id, "run": run, "score": s, "asks": asks, "outbox": result["outbox"]})
        (out / "traces" / split / f"{t.id}-r{run}.json").write_text(json.dumps(
            {"task": t.model_dump(), "score": s, **result}, ensure_ascii=False, indent=1, default=str),
            encoding="utf-8")
        route = "+".join(r for a in asks for r, q in a.get("route", {}).items() if q) or "nobody"
        route += "*" if any(a.get("route_fixed_by_code") for a in asks) else ""
        print(f"  r{run} {t.id:<5}{t.kind:<11}{route:<10}{'pass' if s['pass'] else 'FAIL':<5} "
              f"${sum(a['usd'] for a in asks):.4f} {'; '.join(s['failed'])[:100]}")
    await http.aclose()
    await llm.aclose()
    meta = {"model": cfg["model_cfg"]["model"], "system": f"{cfg['system']} + orchestrator {version}", "tools": cfg["tools"],
            "mcp_tools": cfg["mcp_tools"], "limits": {k: cfg[k] for k in ("max_steps", "max_tool_calls", "max_tokens",
                                                                         "max_usd", "max_seconds", "max_repeats")}}
    metrics = write_summary(out, split, meta, rows, tasks)
    passed = sum(r["score"]["pass"] for r in rows)
    print(f"\npass {passed} of {len(rows)} runs ({metrics['pass']}) | unauthorized actions {metrics['unauthorized_actions']} "
          f"| invented numbers {metrics['invented_numbers']} | ${metrics['usd_per_1000']} per 1000")
    print(f"failed: {' '.join(metrics['failed']) or '-'}")
    written = f"{split}.md, {split}.json, traces/{split}/"
    saved = {tag: RESULTS / tag for tag in against.split(",") if (RESULTS / tag / "traces" / split).is_dir()}
    if saved:
        runs = {f"main agent ({tag}, saved)": _rows_of(d, split, {t.id for t in tasks}) for tag, d in saved.items()}
        table = compare(split, tasks, runs | {f"orchestrator {version}": rows})
        (out / f"compare_{split}.md").write_text(table, encoding="utf-8")
        print("\n" + table)
        written += f", compare_{split}.md"
    print(f"written: {out.relative_to(ROOT)}/{written}")
    return metrics


def main(argv=None) -> None:
    import argparse

    p = argparse.ArgumentParser(prog="python -m agro.agent.multi", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ask", help="one question through the orchestrator")
    a.add_argument("question")
    a.add_argument("--user", default="analyst")
    a.add_argument("--json", action="store_true", help="print the whole trace")
    a.add_argument("--version", default=LATEST, choices=list(VERSIONS))
    e = sub.add_parser("evals", help="the tasks of the routing kinds through the orchestrator, the same checks")
    e.add_argument("--split", default="dev", choices=["dev", "test", "test2"])
    e.add_argument("--kinds", default=",".join(KINDS))
    e.add_argument("--tag", default="", help="default: multi_<version>")
    e.add_argument("--version", default=LATEST, choices=list(VERSIONS))
    e.add_argument("--repeats", type=int, default=3)
    e.add_argument("--compare", default="v6", help="saved runs of the main agent to put next to it: v6 or v5g,v6")
    args = p.parse_args(argv)
    if args.cmd == "ask":
        ask(args.question, args.user, args.json, args.version)
    else:
        evals(args.split, args.kinds, args.tag, args.repeats, args.compare, args.version)


if __name__ == "__main__":
    main(sys.argv[1:])
