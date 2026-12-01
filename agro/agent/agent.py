"""The agent assembled: prompt + tool descriptions + tools (with faults, if any) + a session of questions.

    agent = Agent(user="analyst")                    # settings from config.toml [agent]
    session = agent.session(confirm=ask_person)
    trace = session.ask("Яка волога ґрунту ...?")

The model sees for every tool its name, the description and the JSON schema of the arguments, built from
the Pydantic model of tools.ARGS with the descriptions of prompts/agent/tools-<version>.json.
The tools of the field data come from the MCP server (step 2): Agent starts it for its user
(mcp_client.py), takes the tools with their descriptions and schemas from tools/list and the resource
agro://metrics into the system prompt ({metrics}); the numbers of the resource are thus in the sources
of the check of numbers, like the rest of the prompt. If the server does not start, the agent works on with its
own tools and the prompt says the field data are unavailable. Agent(mcp=False): only the local tools (unit tests).
Memory (step 3, memory.py): a session keeps the earlier questions and answers of one conversation within
`history_tokens` (short-term; the oldest pairs are dropped first); a new session starts with an empty history,
but the facts about the user (tool `remember`) and the rules from feedback (record_feedback) stay and go into the
system prompt of every question as a memory block. The system prompt of a question is therefore system + memory.
"""

import json
import sys

from .faults import parse as parse_faults, wrap
from .llm import LLM
from .loop import run_turn
from .mcp_client import MCPTools
from .memory import MemoryError_, MemoryStore, memory_block, trim_history
from .outbox import Outbox
from .settings import PROMPTS, settings as load_settings, today
from .tools import ARGS, FUNCS, SIDE_EFFECTS, ToolContext


MCP_DOWN = ("Дані полів компанії зараз недоступні: MCP-сервер не запустився ({error}). На питання про наші поля, "
            "мехзагони чи кластери чесно скажи, що ці дані зараз недоступні; не бери замість них погоду чи бюлетені.")


def start_mcp(user: str, cfg: dict) -> tuple["MCPTools | None", str | None]:
    """The MCP server of the field data for this user; if it does not start (no database, a broken server),
    the agent works on with its own tools and says the field data are unavailable: it does not crash."""
    try:
        return MCPTools(user, timeout=cfg["tool_timeout"], version=cfg["mcp_tools"]), None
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
                 mcp: "MCPTools | bool | None" = None, memory: MemoryStore | None = None):
        self.cfg = cfg or load_settings(eval_mode)
        self.user = user
        self.faults = parse_faults(faults)
        local = [n for n in FUNCS if n not in disable and not (autonomy == "read_only" and n in SIDE_EFFECTS)]
        self.mcp, self.mcp_error = (None, None) if mcp is False else (mcp, None) if mcp else start_mcp(user, self.cfg)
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
        self.ctx = ToolContext(user=user, settings=self.cfg, outbox=outbox or Outbox(), memory=self.memory)
        self.ctx.cache["mcp"] = {n: s for n, s in (self.mcp.output_schemas() if self.mcp else {}).items() if n in remote}
        self.limits = {k: self.cfg[k] for k in ("max_steps", "max_tool_calls", "max_tokens", "max_usd",
                                                "max_seconds", "max_repeats")}

    def session(self, confirm=lambda name, args: False) -> "Session":
        return Session(self, confirm)

    # ---------------------------------------------------------------- memory and feedback (step 3)
    def system_for_question(self) -> str:
        block = memory_block(self.memory.facts(self.user), self.memory.rules(self.user))
        return f"{self.system}\n\n{block}" if block else self.system

    def record_feedback(self, step: dict) -> bool:
        """{"feedback": "down", "comment": text} or {"fix": text} -> a rule for the next answers (False: refused)."""
        rating, text = ("fix", step["fix"]) if "fix" in step else (step.get("feedback", ""), step.get("comment", ""))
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

    def close(self) -> None:
        """Stops the MCP server of this agent."""
        if self.mcp:
            self.mcp.close()
            self.mcp = None


class Session:
    def __init__(self, agent: Agent, confirm):
        self.agent = agent
        self.confirm = confirm
        self.history: list[dict] = []
        self.calls: list[dict] = []            # the tool calls of the earlier questions of this session

    def ask(self, question: str) -> dict:
        a = self.agent
        a.ctx.cache["session_calls"] = self.calls
        a.ctx.cache["user_text"] = " ".join([m["content"] for m in self.history if m["role"] == "user"] + [question])
        history, dropped = trim_history(self.history, a.cfg.get("history_tokens"))
        system = a.system_for_question()
        trace = run_turn(a.llm, question, system=system, history=history, specs=a.specs, funcs=a.funcs,
                         ctx=a.ctx, confirm=self.confirm, limits=a.limits, max_tokens=a.cfg["answer_max_tokens"],
                         partial_max_tokens=a.cfg["partial_max_tokens"],
                         partial_reserve=a.cfg["partial_reserve_seconds"],
                         session_sources=[c["result"] for c in self.calls if c["status"] == "ok"])
        trace["history_dropped"] = dropped
        trace["memory_block"] = system[len(a.system):].strip()     # what the memory added to this question
        self.calls += trace["tool_calls"]
        self.history += [{"role": "user", "content": question}, {"role": "assistant", "content": trace["answer"]}]
        return trace
