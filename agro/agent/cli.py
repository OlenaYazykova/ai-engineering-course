"""The commands of stage 3 (homework 3): ask one question, run the task set, lint it."""

import json

from .agent import Agent


def ask_person(name: str, args: dict) -> bool:
    print(f"\n  The agent wants to run {name}:")
    for k, v in args.items():
        print(f"    {k}: {v}")
    return input("  Confirm? [y/N] ").strip().lower() in ("y", "yes", "т", "так")


def show(trace: dict) -> None:
    for c in trace["tool_calls"]:
        tries = f" ({len(c['attempts'])} attempts)" if len(c.get("attempts", [])) > 1 else ""
        via = " [mcp]" if c.get("transport") == "mcp" else ""
        print(f"  step {c['step']}: {c['name']}{via}({c['args']}) -> {c['status']}{tries}: {c['result'][:200]}")
    if trace.get("first_answer"):
        print(f"\n  first answer (failed the checks {trace['checks'].get('first')}):\n  {trace['first_answer']}")
    print(f"\n{trace['answer']}")
    print(f"\n  stop {trace['stop']} | {len(trace['steps'])} model calls | {len(trace['tool_calls'])} tool calls | "
          f"{trace['tokens_in'] + trace['tokens_out']} tokens | ${trace['usd']:.5f} | {trace['seconds']} s")


def ask(question: str, user: str = "analyst", faults: str | None = None, as_json: bool = False) -> dict:
    agent = Agent(user=user, faults=faults)
    try:
        trace = agent.session(ask_person).ask(question)
    finally:
        agent.close()
    if as_json:
        print(json.dumps({k: v for k, v in trace.items() if k != "messages"}, ensure_ascii=False, indent=1))
    else:
        show(trace)
    return trace


def lint() -> None:
    from .agent import load_descriptions, tool_specs
    from .settings import settings
    from .tasks import lint as lint_tasks
    from .tools import ARGS

    problems, notes = lint_tasks()
    try:
        tool_specs(load_descriptions(settings()["tools"]), list(ARGS))
    except ValueError as e:
        problems.append(f"tool descriptions: {e}")
    for n in notes:
        print(f"note: {n}")
    for p in problems:
        print(f"PROBLEM: {p}")
    print(f"\ntask set: {len(problems)} problem(s), {len(notes)} note(s)")
    if problems:
        raise SystemExit(1)
