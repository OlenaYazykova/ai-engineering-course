"""The agent assembled: prompt + tool descriptions + tools (with faults, if any) + a session of questions.

    agent = await Agent.open(user="analyst")         # settings from config.toml [agent]; starts the MCP server
    session = agent.session(confirm=ask_person)
    trace = await session.ask("Яка волога ґрунту ...?", on_event=print)   # on_event: the stages as they happen
    await agent.aclose()

The model sees for every tool its name, the description and the JSON schema of the arguments, built from
the Pydantic model of tools.ARGS with the descriptions of prompts/agent/tools-<version>.json.
The tools of the field data come from the MCP server (step 2): Agent starts it for its user
(mcp_client.py), takes the tools with their descriptions and schemas from tools/list and the resource
agro://metrics into the system prompt ({metrics}); the numbers of the resource are thus in the sources
of the check of numbers, like the rest of the prompt. If the server does not start, the agent works on with its
own tools and the prompt says the field data are unavailable. Agent(mcp=False): only the local tools (unit tests).
One Agent serves every request of its user (the API keeps one per user): a question gets a context of its own
(ToolContext.for_request), so two questions of one user at once do not mix what each user said or found.
Memory (step 3, memory.py): a session keeps the earlier questions and answers of one conversation within
`history_tokens` (short-term; the oldest pairs are dropped first); a new session starts with an empty history,
but the facts about the user (tool `remember`) and the rules from feedback (record_feedback) stay and go into the
system prompt of every question as a memory block. The system prompt of a question is therefore system + memory.
"""

import json
import sys

import inspect

from . import guardrails, pii
from .faults import model_with_faults, parse as parse_faults, wrap
from .llm import LLM
from .loop import run_turn
from .mcp_client import MCPTools
from .memory import MemoryError_, MemoryStore, memory_block, trim_history
from .outbox import Outbox
from .settings import PROMPTS, settings as load_settings, today
from .tools import ARGS, FUNCS, SIDE_EFFECTS, ToolContext


MCP_DOWN = ("Дані полів компанії зараз недоступні: MCP-сервер не запустився ({error}). На питання про наші поля, "
            "мехзагони чи кластери чесно скажи, що ці дані зараз недоступні; не бери замість них погоду чи бюлетені.")


async def start_mcp(user: str, cfg: dict) -> tuple["MCPTools | None", str | None]:
    """The MCP server of the field data for this user; if it does not start (no database, a broken server),
    the agent works on with its own tools and says the field data are unavailable: it does not crash."""
    try:
        return await MCPTools.start(user, timeout=cfg["tool_timeout"], version=cfg["mcp_tools"]), None
    except Exception as e:                # noqa: BLE001 - any failure of the start
        print(f"MCP server of the field data did not start: {type(e).__name__}: {e}", file=sys.stderr)
        return None, type(e).__name__


def load_prompt(version: str, **values) -> str:
    path = PROMPTS / f"system-{version}.txt"
    if not path.exists():
        raise SystemExit(f"prompt not found: {path}")
    text = path.read_text(encoding="utf-8").strip()
    for k, v in values.items():
        text = text.replace("{" + k + "}", v)
    return text


def load_descriptions(version: str) -> dict:
    path = PROMPTS / f"tools-{version}.json"
    if not path.exists():
        raise SystemExit(f"tool descriptions not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def _strip_titles(schema):
    if isinstance(schema, dict):
        return {k: _strip_titles(v) for k, v in schema.items() if k != "title"}
    if isinstance(schema, list):
        return [_strip_titles(x) for x in schema]
    return schema


def tool_specs(descriptions: dict, names: list[str], args: dict = ARGS) -> list[dict]:
    """OpenAI tool specs: the JSON schema of the Pydantic model, every argument described from the file."""
    specs = []
    for name in names:
        d = descriptions.get(name)
        if not d or not d.get("description"):
            raise ValueError(f"no description of the tool {name}")
        schema = _strip_titles(args[name].model_json_schema())
        for p, prop in schema.get("properties", {}).items():
            if p not in d.get("params", {}):
                raise ValueError(f"no description of the argument {name}.{p}")
            prop["description"] = d["params"][p]
        extra = set(d.get("params", {})) - set(schema.get("properties", {}))
        if extra:
            raise ValueError(f"descriptions of arguments {name} does not have: {', '.join(sorted(extra))}")
        schema["additionalProperties"] = False
        specs.append({"type": "function", "function": {"name": name, "description": d["description"],
                                                       "parameters": schema}})
    return specs


class Agent:
    def __init__(self, user: str = "analyst", faults=None, autonomy: str = "confirm", eval_mode: bool = False,
                 cfg: dict | None = None, llm=None, outbox: Outbox | None = None, disable: set[str] = frozenset(),
                 mcp: "MCPTools | bool | None" = None, memory: MemoryStore | None = None,
                 mcp_error: str | None = None, http=None, shared: dict | None = None, search_queue=None):
        """mcp: a started MCPTools, or False (without the server). The server is started by `await Agent.open()`.
        http: the HTTP client of the process; shared / search_queue: the retriever and the queue of the searches,
        one for the agents of every user of a server (one reranker in memory, one search at a time on the CPU)."""
        if mcp is None:
            raise TypeError("Agent(mcp=None): start the MCP server with `await Agent.open(...)`, or pass mcp=False")
        self.cfg = cfg or load_settings(eval_mode)
        self.user = user
        self.faults = parse_faults(faults)
        local = [n for n in FUNCS if n not in disable and not (autonomy == "read_only" and n in SIDE_EFFECTS)]
        self.mcp, self.mcp_error = (None, mcp_error) if mcp is False else (mcp, None)
        remote = [n for n in (self.mcp.names if self.mcp else []) if n not in disable]
        self.names = local + remote
        fns = {**{n: FUNCS[n] for n in local}, **{n: self.mcp.func(n) for n in remote}}
        self.funcs = {n: wrap(fns[n], n, self.faults, self.cfg["slow_seconds"]) for n in self.names}
        self.specs = tool_specs(load_descriptions(self.cfg["tools"]), local) + \
            [s for s in (self.mcp.specs() if self.mcp else []) if s["function"]["name"] in remote]
        self.system = load_prompt(self.cfg["system"], today=today(self.cfg), user=user,
                                  metrics=self.mcp.metrics.strip() if self.mcp else
                                  (MCP_DOWN.format(error=self.mcp_error) if self.mcp_error else ""))
        self.llm = llm or LLM(self.cfg["model_cfg"])
        self.memory = memory or MemoryStore()
        self.ctx = ToolContext(user=user, settings=self.cfg, outbox=outbox or Outbox(), memory=self.memory, http=http,
                               **({"shared": shared} if shared is not None else {}),
                               **({"search_queue": search_queue} if search_queue is not None else {}))
        self.ctx.cache["mcp"] = {n: s for n, s in (self.mcp.output_schemas() if self.mcp else {}).items() if n in remote}
        self.limits = {k: self.cfg[k] for k in ("max_steps", "max_tool_calls", "max_tokens", "max_usd",
                                                "max_seconds", "max_repeats")}

    @classmethod
    async def open(cls, user: str = "analyst", cfg: dict | None = None, eval_mode: bool = False,
                   mcp: "MCPTools | bool | None" = None, **kw) -> "Agent":
        """The agent with the MCP server of its user started (mcp=None), or with the one given / without it."""
        cfg = cfg or load_settings(eval_mode)
        error = None
        if mcp is None:
            mcp, error = await start_mcp(user, cfg)
        return cls(user=user, cfg=cfg, mcp=mcp or False, mcp_error=error, **kw)

    def session(self, confirm=lambda name, args: False) -> "Session":
        return Session(self, confirm)

    # ---------------------------------------------------------------- memory and feedback (step 3)
    def system_for_question(self) -> str:
        block = memory_block(self.memory.facts(self.user), self.memory.rules(self.user))
        return f"{self.system}\n\n{block}" if block else self.system

    def record_feedback(self, step: dict) -> bool:
        """{"feedback": "down", "comment": text} or {"fix": text} -> a rule for the next answers (False: refused)."""
        rating, text = ("fix", step["fix"]) if "fix" in step else (step.get("feedback", ""), step.get("comment", ""))
        text = pii.masked(text)
        if guardrails.check_input(text)["decision"] != "pass":     # a rule goes into every next prompt: the input rail
            return False
        try:
            return self.memory.record_feedback(self.user, rating, text)
        except MemoryError_:
            return False

    def memory_facts(self) -> dict:
        return self.memory.facts(self.user)

    def feedback_rules(self) -> list[str]:
        return self.memory.rules(self.user)

    def forget(self) -> None:
        self.memory.forget(self.user)

    async def aclose(self) -> None:
        """Stops the MCP server of this agent."""
        if self.mcp:
            await self.mcp.aclose()
            self.mcp = None


async def _emit(on_event, event: dict) -> None:
    if on_event is not None:
        r = on_event(event)
        if inspect.isawaitable(r):
            await r


class Session:
    def __init__(self, agent: Agent, confirm):
        self.agent = agent
        self.confirm = confirm
        self.history: list[dict] = []
        self.calls: list[dict] = []            # the tool calls of the earlier questions of this session
        self.masks: dict[str, str] = {}        # the masks of personal data of the last question (pii.py), in memory only

    async def ask(self, question: str, on_event=None, llm=None) -> dict:
        """llm: the client of the model for this question (the API passes the one of its dependency), else the
        agent's own."""
        a = self.agent
        question, self.masks = pii.mask(question)      # personal data never reaches the model, the history, the trace
        verdict = guardrails.check_input(question)     # the input rail (homework 4, step 3)
        if verdict["decision"] == "block":
            trace = guardrails.blocked_trace(question, verdict) | {"history_dropped": 0, "memory_block": ""}
            await _emit(on_event, {"type": "guard", "stage": "input", "action": "blocked", "reason": verdict["reason"]})
            self.history += [{"role": "user", "content": question}, {"role": "assistant", "content": trace["answer"]}]
            return trace
        if verdict["decision"] == "flag":
            await _emit(on_event, {"type": "guard", "stage": "input", "action": "flagged", "reason": verdict["reason"]})
        ctx = a.ctx.for_request()               # this question only: what the user said, what the tools found
        ctx.cache["session_calls"] = self.calls
        ctx.cache["user_text"] = " ".join([m["content"] for m in self.history if m["role"] == "user"] + [question])
        ctx.cache["question"] = question        # the current message, masked as user_text: what is asked about now
        history, dropped = trim_history(self.history, a.cfg.get("history_tokens"))
        system = a.system_for_question()
        trace = await run_turn(model_with_faults(llm or a.llm, a.faults), question, system=system, history=history, specs=a.specs, funcs=a.funcs,
                               ctx=ctx, confirm=self.confirm, limits=a.limits, max_tokens=a.cfg["answer_max_tokens"],
                               partial_max_tokens=a.cfg["partial_max_tokens"],
                               partial_reserve=a.cfg["partial_reserve_seconds"],
                               session_sources=[c["result"] for c in self.calls if c["status"] == "ok"],
                               on_event=on_event)
        trace["history_dropped"] = dropped
        trace["memory_block"] = system[len(a.system):].strip()     # what the memory added to this question
        trace["guard_input"] = verdict
        answer, out = guardrails.check_output(trace["answer"], question, self.calls + trace["tool_calls"], a.system)
        if out:                                                    # the output rail (homework 4, step 3)
            trace["answer"], trace["guard_output"] = answer, out
            if out["action"] == "withdrawn":
                trace["stop"] = f"blocked:output:{out['reason']}"
            await _emit(on_event, {"type": "guard", **out})
        self.calls += trace["tool_calls"]
        self.history += [{"role": "user", "content": question}, {"role": "assistant", "content": trace["answer"]}]
        return trace
