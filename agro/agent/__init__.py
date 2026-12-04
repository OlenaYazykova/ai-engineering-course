"""Stage 3 (homework 3): an agent over the bulletins, the field data and the weather.

    python main.py agent ask "питання"        # one question; the person confirms side effects in the terminal
    python main.py agent evals --split dev    # the task set: deterministic checks of every run
    python main.py agent lint                 # the task set and the tool descriptions, no model calls

Modules:
    settings.py   limits, timeouts and retries from config.toml [agent]
    tools.py      the tools: arguments and results as Pydantic models, the functions, the registry
    outbox.py     the side effect: reports in a local SQLite outbox, allowed recipients, idempotency key
    faults.py     FAULTS=...: replaces a tool's answer by a timeout, 429, 503, a changed format, ...
    executor.py   one tool call: arguments, confirmation, timeout, retries, the result's schema; never raises
    mcp_client.py the agent as an MCP client of agro/mcp_server/ (step 2): the tools of the field data over stdio
    llm.py        the chat model with tools (OpenRouter)
    loop.py       the agent loop: limits, the reason to stop, a partial result, the check of numbers
    numbers.py    numbers of an answer that no tool returned
    checks.py     deterministic checks of one task run
    tasks.py      the task set: the format and its lint
    evals.py      runs the task set, the metrics, the gate
The prompt and the tool descriptions live in prompts/agent/, versioned like the other prompts.
Since homework 4 the agent is asynchronous (the API serves many requests at once, agro/api/): the commands of the
terminal run it with asyncio.run, one client of the model and one HTTP client per command.
"""
