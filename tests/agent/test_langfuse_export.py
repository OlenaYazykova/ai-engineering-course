"""Export of a saved run to Langfuse: spans in memory, scores recorded, nothing sent over the network."""

import json

import pytest

pytest.importorskip("langfuse")

from langfuse import Langfuse
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from agro.agent import langfuse_export

RESULT = {
    "task": {"id": "AD99", "kind": "routing"},
    "score": {"pass": False, "failed": ["tool search_bulletins"], "group": {"answer": True, "path": False,
                                                                          "effects": True}, "invented": False},
    "traces": [
        {"question": "LAI на полі F-021 у липні 2023?", "answer": "LAI 3.1 [F-021]", "stop": "answer",
         "partial": False, "usd": 0.002, "seconds": 2.5, "checks": {},
         "steps": [{"kind": "model", "content": "", "tool_calls": [{"name": "get_field_metric"}],
                    "tokens_in": 1000, "tokens_out": 20},
                   {"kind": "model", "content": "LAI 3.1 [F-021]", "tool_calls": [], "tokens_in": 1200,
                    "tokens_out": 30}],
         "tool_calls": [{"name": "get_field_metric", "args": '{"field_id": "F-021"}', "status": "ok",
                         "result": '{"value": 3.1}', "transport": "mcp", "ms": 40, "step": 1},
                        {"name": "get_field_metric", "args": "{}", "status": "invalid_args", "result": "error",
                         "ms": 1, "step": 1, "guard": "period"}]},
        {"feedback": {"feedback": "down"}, "recorded": True},
    ],
}
META = {"tag": "v6", "split": "dev", "model": "openai/gpt-4o-mini", "system": "v5", "tools": "v2", "mcp_tools": "v2"}


@pytest.fixture
def lf(monkeypatch):
    spans = InMemorySpanExporter()
    client = Langfuse(public_key="pk-lf-test", secret_key="sk-lf-test", host="http://localhost:1",
                      span_exporter=spans, flush_at=1)
    scores = []
    monkeypatch.setattr(client, "create_score", lambda **kw: scores.append(kw))
    client.test_spans, client.test_scores = spans, scores
    yield client
    client.shutdown()


def test_a_task_run_becomes_a_trace_with_steps_tools_and_scores(lf):
    trace_id = langfuse_export.export_trace(lf, RESULT, META, "AD99-r1", (0.15, 0.60))
    lf.flush()
    spans = lf.test_spans.get_finished_spans()
    assert {s.context.trace_id for s in spans} == {int(trace_id, 16)}
    names = [s.name for s in spans]
    assert names.count("get_field_metric") == 2 and "model, step 1" in names and "request 1" in names
    assert "AD99" in names and "feedback" in names
    text = json.dumps([dict(s.attributes) for s in spans], ensure_ascii=False, default=str)
    assert "F-021" in text and "invalid_args" in text and "v6/dev" in text
    scores = {s["name"]: s["value"] for s in lf.test_scores}
    assert scores == {"pass": 0.0, "answer": 1.0, "path": 0.0, "effects": 1.0, "invented_numbers": 0.0}
    assert all(s["trace_id"] == trace_id for s in lf.test_scores)


def test_the_same_run_gets_the_same_trace_id(lf):
    a = langfuse_export.export_trace(lf, RESULT, META, "AD99-r1", (0.0, 0.0))
    b = langfuse_export.export_trace(lf, RESULT, META, "AD99-r1", (0.0, 0.0))
    c = langfuse_export.export_trace(lf, RESULT, META | {"tag": "v5g"}, "AD99-r1", (0.0, 0.0))
    assert a == b != c


def test_without_keys_nothing_is_sent(monkeypatch, capsys, tmp_path):
    run = tmp_path / "v6"
    (run / "traces" / "dev").mkdir(parents=True)
    monkeypatch.setattr(langfuse_export, "RESULTS", tmp_path)
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: False)
    for k in langfuse_export.KEYS:
        monkeypatch.delenv(k, raising=False)
    assert langfuse_export.export("v6") == 0
    assert "Nothing was sent" in capsys.readouterr().out
