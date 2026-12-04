"""The asynchronous agent (homework 4) called from the synchronous tests: one event loop for the whole run of the
tests, so an MCP server started by a fixture is used by the tests after it in the same loop."""

import asyncio

from agro.agent.executor import execute as _execute
from agro.agent.loop import run_turn as _run_turn

LOOP = asyncio.new_event_loop()


def run(coro):
    return LOOP.run_until_complete(coro)


def execute(*args, **kw) -> dict:
    return run(_execute(*args, **kw))


def run_turn(*args, **kw) -> dict:
    return run(_run_turn(*args, **kw))


def ask(session, question: str, **kw) -> dict:
    return run(session.ask(question, **kw))
