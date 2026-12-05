"""The chat model with tools (OpenAI-compatible API: OpenRouter). One call -> Reply.

The model and its prices come from config.toml [models.<agent.model>]. Network errors, timeouts,
429 and 5xx of the model API are retried here (the same rule as agro/common/providers.py); they are
not faults of a tool and do not count as steps of the agent.

The client is asynchronous (AsyncOpenAI) and is created once per process: in the lifespan of the API
(agro/api/main.py) or once per command of the terminal (ask, chat, evals). Its connection pool is shared
by every request; nothing blocks the event loop while the model thinks.
"""

import asyncio
import os
from dataclasses import dataclass, field


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str            # JSON text exactly as the model wrote it: it may be broken


@dataclass
class Reply:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_cached: int = 0    # of tokens_in: the prefix the provider served from its prompt cache (cheaper)
    model: str | None = None  # the model that answered (the failover of the API may switch it)


class LLMError(Exception):
    """The model API failed. retriable: a timeout, a lost connection, 429 or 5xx (another model may answer);
    not retriable: 400, 401, 403 (the request, the key or the budget of the account: another model on the same
    account would get the same). status: the HTTP status when there was one."""

    def __init__(self, message: str, retriable: bool = False, status: int | None = None):
        super().__init__(message)
        self.retriable, self.status = retriable, status


class LLM:
    def __init__(self, cfg: dict):
        from openai import AsyncOpenAI

        key = os.getenv(cfg.get("api_key_env", "OPENROUTER_API_KEY"))
        if not key:
            raise LLMError(f"{cfg.get('api_key_env', 'OPENROUTER_API_KEY')} is missing: copy .env.example to .env")
        self.cfg = cfg
        self.model = cfg["model"]
        self.max_retries = int(cfg.get("max_retries", 2))
        self.client = AsyncOpenAI(base_url=cfg["base_url"], api_key=key, timeout=float(cfg.get("timeout_s", 60)),
                                  max_retries=0)

    def usd(self, tokens_in: int, tokens_out: int) -> float:
        return (tokens_in * self.cfg.get("price_in", 0.0) + tokens_out * self.cfg.get("price_out", 0.0)) / 1_000_000

    async def chat(self, messages: list[dict], specs: list[dict] | None, max_tokens: int) -> Reply:
        import openai

        delay = 2.0
        for attempt in range(self.max_retries + 1):
            try:
                r = await self.client.chat.completions.create(
                    model=self.model, messages=messages, temperature=0, max_tokens=max_tokens,
                    **({"tools": specs, "parallel_tool_calls": True} if specs else {}))
                break
            except (openai.APITimeoutError, openai.APIConnectionError, openai.RateLimitError,
                    openai.InternalServerError) as e:
                if attempt == self.max_retries:
                    raise LLMError(f"the model API failed: {type(e).__name__}", retriable=True,
                                   status=getattr(e, "status_code", None)) from e
                await asyncio.sleep(delay)
                delay *= 2
            except openai.APIStatusError as e:
                raise LLMError(f"the model API: HTTP {e.status_code}: {e.message}", status=e.status_code,
                               retriable=e.status_code in (408, 409) or e.status_code >= 500) from e
        m = r.choices[0].message
        calls = [ToolCall(c.id, c.function.name, c.function.arguments or "") for c in (m.tool_calls or [])]
        details = getattr(r.usage, "prompt_tokens_details", None) if r.usage else None
        return Reply(m.content, calls, r.usage.prompt_tokens if r.usage else 0,
                     r.usage.completion_tokens if r.usage else 0, int(getattr(details, "cached_tokens", 0) or 0))

    async def aclose(self) -> None:
        await self.client.close()


def assistant_message(reply: Reply) -> dict:
    """The model's reply in the format the API expects back in `messages`. A call of tools without text has
    `content: null` (the OpenAI format), not "": some providers (Gemini through OpenRouter) fail with 5xx on an
    empty part of a message."""
    msg = {"role": "assistant", "content": reply.content or (None if reply.tool_calls else "")}
    if reply.tool_calls:
        msg["tool_calls"] = [{"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}}
                             for c in reply.tool_calls]
    return msg
