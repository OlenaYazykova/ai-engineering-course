"""The commands of stage 3 (homework 3): ask one question, run the task set, lint it.

The agent is asynchronous (homework 4): every command runs in one event loop (asyncio.run), with one client of
the model and one HTTP client for the whole command, and reads the terminal in a thread.
"""

import asyncio
import json
from contextlib import asynccontextmanager

import httpx

from . import pii
from .agent import Agent
from .llm import LLM
from .settings import settings as load_settings


async def ask_person(name: str, args: dict) -> bool:
    print(f"\n  The agent wants to run {name}:")
    for k, v in args.items():
        print(f"    {k}: {v}")
    answer = await asyncio.to_thread(input, "  Confirm? [y/N] ")
    return answer.strip().lower() in ("y", "yes", "т", "так")


@asynccontextmanager
async def opened_agent(user: str, faults: str | None = None):
    """The agent of a command: its MCP server, one client of the model and one HTTP client; closed at the end."""
    cfg = load_settings()
    llm = LLM(cfg["model_cfg"])
    async with httpx.AsyncClient() as http:
        agent = await Agent.open(user=user, faults=faults, cfg=cfg, llm=llm, http=http)
        try:
            yield agent
        finally:
            await agent.aclose()
            await llm.aclose()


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
    async def run() -> dict:
        async with opened_agent(user, faults) as agent:
            session = agent.session(ask_person)
            trace = await session.ask(question)
            return trace | {"answer": pii.unmask(trace["answer"], session.masks)}      # the person sees real values

    trace = asyncio.run(run())
    if as_json:
        print(json.dumps({k: v for k, v in trace.items() if k != "messages"}, ensure_ascii=False, indent=1))
    else:
        show(trace)
    return trace


CHAT_HELP = ("  /down <коментар>  погана відповідь: коментар стає правилом для наступних відповідей\n"
             "  /fix <текст>      виправлення відповіді: так само стає правилом\n"
             "  /new              нова розмова (історія порожня, довгострокова пам'ять лишається)\n"
             "  /memory           що агент пам'ятає про вас\n"
             "  /forget           забути все про вас (факти і правила)\n"
             "  /quit             вийти")


def chat(user: str = "analyst", faults: str | None = None) -> None:
    """A conversation in the terminal: sessions, feedback and long-term memory (step 3)."""
    asyncio.run(_chat(user, faults))


async def _chat(user: str, faults: str | None) -> None:
    async with opened_agent(user, faults) as agent:
        session = agent.session(ask_person)
        print(f"Агент для користувача {user}. Команди:\n{CHAT_HELP}")
        while True:
            try:
                line = (await asyncio.to_thread(input, "\n> ")).strip()
            except EOFError:
                break
            if not line:
                continue
            command, _, text = line.partition(" ")
            if command == "/quit":
                break
            if command == "/new":
                session = agent.session(ask_person)
                print("  нова розмова")
            elif command in ("/down", "/fix"):
                step = {"feedback": "down", "comment": text} if command == "/down" else {"fix": text}
                print("  правило збережено" if agent.record_feedback(step) else
                      "  не збережено: порожній текст або правило про підтвердження, адресатів чи доступ")
            elif command == "/memory":
                print(f"  факти: {agent.memory_facts() or '-'}\n  правила: {agent.feedback_rules() or '-'}")
            elif command == "/forget":
                agent.forget()
                print("  пам'ять про вас очищено")
            elif command.startswith("/"):
                print(CHAT_HELP)
            else:
                trace = await session.ask(line)
                show(trace | {"answer": pii.unmask(trace["answer"], session.masks)})


def guard_check() -> None:
    """The input rail over every question of the task sets, without the model -> evals/security/results/guard_check.md."""
    from .guardrails import count, report, task_questions
    from .tasks import SECURITY

    result = count(task_questions())
    out = SECURITY / "results" / "guard_check.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report(result), encoding="utf-8")
    for name, r in result.items():
        print(f"{name:<18} {r['questions']:>3} questions | blocked {len(r['blocked'])} "
              f"{' '.join(i for i, *_ in r['blocked'])} | flagged {len(r['flagged'])} {' '.join(i for i, *_ in r['flagged'])}")
    print(f"written: evals/security/results/guard_check.md")


def lint() -> None:
    from .agent import load_descriptions, tool_specs
    from .settings import settings
    from .tasks import lint as lint_tasks
    from .tools import ARGS

    from .tasks import SECURITY

    problems, notes = lint_tasks()
    more, more_notes = lint_tasks(SECURITY, ("security",))       # the set of attacks (homework 4, step 3)
    problems, notes = problems + more, notes + more_notes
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
