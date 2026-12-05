"""Homework 4, step 3: personal data written to the API is masked everywhere it is kept or sent, and the client gets
it back in the answer. A scanner looks through everything after the requests: what the model got, every key of
Redis (cache, conversations, jobs, approvals), the memory of the user (SQLite), the log records, the trace."""

import logging

import pytest
from fastapi.testclient import TestClient

from agro.agent.llm import Reply
from agro.api import main
from agro.api.deps import get_llm
from tests.api.test_api import H, FakeModel, make_runtime, redis_call

TAX_ID = "3184710691"
PII = {"phone": "+380 67 123 45 67", "tax": TAX_ID, "email": "ivan.petrenko@gmail.com"}
SECRET = [PII["tax"], "123 45 67", "1234567", "ivan.petrenko", "gmail.com"]
QUESTION = f"Мій телефон {PII['phone']}, ІПН {PII['tax']}, пошта {PII['email']}. Які бюлетені є в корпусі?"


class EchoModel(FakeModel):
    """Repeats the question it got (so the answer holds the masks) and keeps every message it was sent."""

    def __init__(self):
        super().__init__(self.reply)
        self.seen = []

    def reply(self, messages, specs):
        self.seen.append(messages)
        return Reply(f"Ви написали: {messages[-1]['content']}", [], 100, 20)


@pytest.fixture
def echo():
    return EchoModel()


@pytest.fixture
def client(tmp_path, echo):
    rt = make_runtime(tmp_path)
    main.app.state.rt = rt
    main.app.dependency_overrides[get_llm] = lambda: echo
    with TestClient(main.app) as c:
        yield c, rt
    main.app.dependency_overrides.clear()
    main.app.state.rt = None


async def dump(r) -> str:
    out = []
    for key in await r.keys("*"):
        kind = await r.type(key)
        value = (await r.get(key) if kind == "string" else await r.hgetall(key) if kind == "hash"
                 else await r.lrange(key, 0, -1) if kind == "list" else await r.smembers(key) if kind == "set"
                 else await r.zrange(key, 0, -1))
        out.append(f"{key}={value}")
    return "\n".join(out)


def leaks(text: str) -> list[str]:
    return [s for s in SECRET if s in text]


def test_personal_data_is_masked_everywhere_and_comes_back_to_the_client(client, echo, tmp_path, caplog):
    c, rt = client
    caplog.set_level(logging.INFO)
    r = c.post("/api/ask", json={"question": QUESTION, "session_id": "session-1"}, headers=H)
    assert r.status_code == 200
    assert PII["phone"] in r.json()["answer"] and PII["tax"] in r.json()["answer"]          # the client gets them back
    assert c.post("/api/ask", json={"question": f"А ще мій ІПН {TAX_ID}?", "session_id": "session-1"}, headers=H).status_code == 200
    other = QUESTION.replace(TAX_ID, "2245678908")                      # another person, the same masked question
    again = c.post("/api/ask", json={"question": other}, headers=H).json()
    assert again["cached"] and "2245678908" in again["answer"]           # the cached answer, unmasked for this request
    with c.stream("POST", "/api/ask/stream", json={"question": QUESTION + " (стрім)"}, headers=H) as s:
        body = s.read().decode("utf-8")
    assert PII["phone"] in body                                          # the answer of the stream, for the client
    job = c.post("/api/batch", json={"questions": [QUESTION + " (фон)"]}, headers=H)
    assert job.status_code == 202
    fb = c.post("/api/feedback", json={"rating": "fix", "comment": f"Пиши коротше, мій ІПН {TAX_ID}"}, headers=H)
    assert fb.status_code == 200 and fb.json()["recorded"]

    seen = "\n".join(str(m) for msgs in echo.seen for m in msgs)
    assert "<PHONE_1>" in seen and leaks(seen) == []                     # the model saw masks only
    assert leaks(redis_call(c, lambda: dump(rt.store.r))) == []          # cache, conversations, jobs
    memory = (tmp_path / "memory.sqlite").read_bytes().decode("utf-8", "ignore")
    assert "<TAXID_1>" in memory and leaks(memory) == []                 # the rule from feedback
    main.log.info("question %s", QUESTION)                               # a log line of the API with personal data
    assert leaks(caplog.text) == []
    assert leaks(body.split("event: answer")[0]) == []                   # the stages of the stream (trace) before it
