"""A fake model for the smoke test of the running service in CI (AGRO_FAKE_LLM=1): no key, no cost, no index.

It answers at once, without tools. The service with it is not the product: /api/health says so (warning) and the
log of the start says so in capitals. The unit tests do not use it: they replace the model through
app.dependency_overrides[get_llm] (tests/api/).
"""

from ..agent.llm import Reply


class FakeLLM:
    def __init__(self, model: str = "fake/smoke-test"):
        self.model = model

    def usd(self, tokens_in: int, tokens_out: int) -> float:
        return 0.0

    async def chat(self, messages: list[dict], specs, max_tokens: int) -> Reply:
        question = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        return Reply(f"FAKE MODEL (smoke test): the question had {len(question.split())} words.", [], 10, 5)

    async def aclose(self) -> None:
        pass
