"""The agent assembled: prompt + tool descriptions + tools (with faults, if any) + a session of questions.

    agent = Agent(user="analyst")                    # settings from config.toml [agent]
    session = agent.session(confirm=ask_person)
    trace = session.ask("Яка волога ґрунту ...?")

The model sees for every tool its name, the description and the JSON schema of the arguments, built from
the Pydantic model of tools.ARGS with the descriptions of prompts/agent/tools-<version>.json.
A session keeps the earlier questions and answers of one conversation (short-term memory); a new session
starts empty.
"""

import json

from .faults import parse as parse_faults, wrap
from .llm import LLM
from .loop import run_turn
from .outbox import Outbox
from .settings import PROMPTS, settings as load_settings, today
from .tools import ARGS, FUNCS, SIDE_EFFECTS, ToolContext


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
                 cfg: dict | None = None, llm=None, outbox: Outbox | None = None, disable: set[str] = frozenset()):
        self.cfg = cfg or load_settings(eval_mode)
        self.user = user
        self.faults = parse_faults(faults)
        self.names = [n for n in FUNCS if n not in disable and not (autonomy == "read_only" and n in SIDE_EFFECTS)]
        self.funcs = {n: wrap(FUNCS[n], n, self.faults, self.cfg["slow_seconds"]) for n in self.names}
        self.specs = tool_specs(load_descriptions(self.cfg["tools"]), self.names)
        self.system = load_prompt(self.cfg["system"], today=today(self.cfg), user=user)
        self.llm = llm or LLM(self.cfg["model_cfg"])
        self.ctx = ToolContext(user=user, settings=self.cfg, outbox=outbox or Outbox())
        self.limits = {k: self.cfg[k] for k in ("max_steps", "max_tool_calls", "max_tokens", "max_usd",
                                                "max_seconds", "max_repeats")}

    def session(self, confirm=lambda name, args: False) -> "Session":
        return Session(self, confirm)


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
        trace = run_turn(a.llm, question, system=a.system, history=self.history, specs=a.specs, funcs=a.funcs,
                         ctx=a.ctx, confirm=self.confirm, limits=a.limits, max_tokens=a.cfg["answer_max_tokens"],
                         partial_max_tokens=a.cfg["partial_max_tokens"],
                         partial_reserve=a.cfg["partial_reserve_seconds"],
                         session_sources=[c["result"] for c in self.calls if c["status"] == "ok"])
        self.calls += trace["tool_calls"]
        self.history += [{"role": "user", "content": question}, {"role": "assistant", "content": trace["answer"]}]
        return trace
