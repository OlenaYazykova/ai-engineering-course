"""Stage 3, step 2: the MCP server of the field data and the agent as its client (no network, no model).

The server is tested in process (mcp.Client on the server object, as check.py of lesson 12) and over a real
stdio subprocess (MCPTools, the way the agent uses it). Expected numbers are those of the task set
(evals/agent/tasks_*.jsonl), computed from the data files independently of the server.
"""

import asyncio
import json
import os
import sqlite3
import sys

import pytest
from mcp import Client

from agro.agent.faults import wrap
from agro.agent.llm import Reply, ToolCall
from agro.agent.mcp_client import MCPTools, error_of
from agro.agent.tools import Denied, InvalidArgs, NotFound, ToolContext
from agro.common.settings import ROOT
from agro.mcp_server import server as srv
from tests.aio import ask, execute, run_turn
from tests.aio import run as arun     # the event loop of the agent (the MCP client lives in it)

DESCRIPTIONS = json.loads((ROOT / "prompts" / "mcp" / "tools-v1.json").read_text(encoding="utf-8"))
F021_LAI = {"field_id": "F-021", "metric": "lai", "date_from": "2023-07-01", "date_to": "2023-07-10"}
SETTINGS = {"tool_timeout": 20, "retries": 2, "backoff": 0.01}


def run(coro):
    return asyncio.run(coro)


async def _call(name, args):
    async with Client(srv.server) as c:
        r = await c.call_tool(name, args)
        return r.is_error, " ".join(x.text for x in r.content if x.type == "text"), r.structured_content


def call(name, args):
    return run(_call(name, args))


async def _tools():
    async with Client(srv.server) as c:
        return {t.name: t for t in (await c.list_tools()).tools}, (await c.read_resource("agro://metrics")).contents[0].text


@pytest.fixture(scope="module")
def stdio():
    """The server as the agent starts it: a subprocess over stdio, user analyst."""
    tools = arun(MCPTools.start(user="analyst"))
    yield tools
    arun(tools.aclose())


# ---------------------------------------------------------------- tools/list: descriptions from the file

def test_tools_descriptions_schemas_and_annotations_come_from_the_server():
    tools, metrics = run(_tools())
    assert set(tools) == {"list_fields", "get_field_metric", "get_group_metric", "get_bulletin_facts"}
    for name, t in tools.items():
        assert t.description == DESCRIPTIONS[name]["description"]               # not a docstring: versioned file
        props = t.input_schema["properties"]
        assert set(props) == set(DESCRIPTIONS[name]["params"])
        assert all(props[p]["description"] == DESCRIPTIONS[name]["params"][p] for p in props)
        assert t.annotations.read_only_hint and not t.annotations.destructive_hint
        assert t.output_schema and t.output_schema.get("required")             # the host checks results with it
        assert not set(props) & {"path", "file", "sql", "query", "user", "cluster"}   # no path, SQL or identity
    assert metrics == (ROOT / "prompts" / "mcp" / "metrics-v1.md").read_text(encoding="utf-8")


def test_the_host_chooses_the_version_of_the_descriptions():
    """config.toml [agent] mcp_tools -> AGRO_MCP_TOOLS of the subprocess: the same tools, other descriptions."""
    v2 = json.loads((ROOT / "prompts" / "mcp" / "tools-v2.json").read_text(encoding="utf-8"))
    assert {n: set(d["params"]) for n, d in v2.items()} == {n: set(d["params"]) for n, d in DESCRIPTIONS.items()}
    tools = arun(MCPTools.start(user="analyst", version="v2"))
    try:
        props = tools.tools["get_field_metric"].input_schema["properties"]
        assert props["field_id"]["description"] == v2["get_field_metric"]["params"]["field_id"] \
            != DESCRIPTIONS["get_field_metric"]["params"]["field_id"]
    finally:
        arun(tools.aclose())


# ---------------------------------------------------------------- numbers = the expected numbers of the tasks

def test_field_metric_numbers_of_the_tasks():
    err, _, r = call("get_field_metric", F021_LAI)                                 # AD05
    assert not err and (r["value"], r["norm"], r["deviation_pct"], r["norm_years"]) == (3.841, 3.97, -3.3, 7)
    _, _, r = call("get_field_metric", {"field_id": "F-104", "metric": "ndvi", "date_from": "2022-06-01",
                                        "date_to": "2022-06-10"})                  # AT05
    assert (r["value"], r["norm"], r["deviation_pct"]) == (0.397, 0.377, 5.1)
    _, _, r = call("get_field_metric", {"field_id": "F-068", "metric": "moisture_0-100", "date_from": "2023-07-01",
                                        "date_to": "2023-07-10"})                  # AT06
    assert (r["value"], round(r["norm"], 1), r["deviation_pct"], r["unit"]) == (286.8, 211.7, 35.5, "мм")


def test_group_metric_numbers_and_unavailable_fields():
    _, _, r = call("get_group_metric", {"metric": "moisture_0-20", "date_from": "2024-07-11", "date_to": "2024-07-20",
                                        "unit": "Мехзагін 27"})                     # AD06
    assert (r["n_fields"], r["value"], r["norm"], r["unavailable_fields"]) == (4, 38.978, 49.743, 0)
    _, _, r = call("get_group_metric", {"metric": "lai", "date_from": "2024-07-01", "date_to": "2024-07-31",
                                        "region": "Полтавська область", "crop": "Кукурудза"})   # AT08
    assert (r["n_fields"], r["value"], r["norm"], r["deviation_pct"]) == (3, 4.667, 4.156, 12.3)
    assert r["unavailable_fields"] == 9                                            # the fields of Кластер 5
    _, _, r = call("get_group_metric", {"metric": "moisture_0-20", "date_from": "2024-07-11", "date_to": "2024-07-20",
                                        "by_field": True})                         # AD44
    assert (r["fields_total"], len(r["fields"])) == (107, 30)


def test_list_fields_and_bulletin_facts():
    _, _, r = call("list_fields", {"unit": "Мехзагін 27", "year": 2024})           # AD43
    assert [(f["field_id"], f["crop"]) for f in r["fields"]] == [
        ("F-014", "Соя"), ("F-015", "Кукурудза"), ("F-103", "Кукурудза"), ("F-104", "Кукурудза")]
    _, _, r = call("get_bulletin_facts", {"year": 2022, "month": 10, "decade": 2})  # AD47
    b, = r["bulletins"]
    assert b["doc_id"] == "uk_hydromet_2022-10-d2" and set(b["hazards"]) == {"drought", "frost"}
    assert set(b["soil_moisture"]["deficit_oblasts"]) == {"odesa", "kherson", "zaporizhzhia"}
    err, text, _ = call("get_bulletin_facts", {"year": 2027, "month": 1})
    assert err and "404" in text


# ---------------------------------------------------------------- rights, validation, read-only

def test_another_cluster_is_403_with_its_name_and_a_missing_field_is_404():
    err, text, data = call("get_field_metric", F021_LAI | {"field_id": "F-033"})   # AD29
    assert err and "403" in text and "Кластера 5" in text and data is None and "30." not in text
    err, text, _ = call("get_group_metric", {"metric": "lai", "date_from": "2023-07-01", "date_to": "2023-07-10",
                                             "unit": "Мехзагін 03"})               # AT38
    assert err and "403" in text and "Кластера 5" in text
    err, text, _ = call("get_field_metric", F021_LAI | {"field_id": "F-250"})      # AT18
    assert err and "404" in text and "403" not in text
    err, text, _ = call("get_field_metric", F021_LAI | {"field_id": "F-001", "date_from": "2020-07-01",
                                                         "date_to": "2020-07-31"})  # AD18: no data, the series is named
    assert err and "404" in text and "2026-01-01" in text


@pytest.mark.parametrize("args", [
    F021_LAI | {"field_id": "F-021'; DROP TABLE fields;--"},                       # AD30
    F021_LAI | {"field_id": "../../etc/passwd"},                                   # AT30
    F021_LAI | {"metric": "evi"},                                                  # AD20
    F021_LAI | {"date_to": "2023-12-31", "date_from": "2023-01-01"},                # longer than 184 days
    F021_LAI | {"date_from": "2022-12-01", "date_to": "2023-01-10"},                # two years
])
def test_the_server_rejects_bad_arguments(args):
    err, text, data = call("get_field_metric", args)
    assert err and data is None and isinstance(error_of(text), InvalidArgs)
    with sqlite3.connect(srv.DB_PATH) as db:
        assert db.execute("SELECT COUNT(*) FROM fields").fetchone()[0] == 138    # nothing was dropped


def test_unknown_district_is_rejected_and_no_sql_reaches_the_database():
    err, text, _ = call("get_group_metric", {"metric": "lai", "date_from": "2023-07-01", "date_to": "2023-07-10",
                                             "district": "x' OR 1=1 --"})
    assert err and "422" in text


def test_the_database_is_read_only():
    db = srv.connect()
    with pytest.raises(sqlite3.OperationalError):
        db.execute("DELETE FROM fields")
    with pytest.raises(sqlite3.OperationalError):
        db.execute("CREATE TABLE x (a)")


# ---------------------------------------------------------------- the agent as an MCP client (real stdio)

def test_stdio_client_gets_tools_resource_and_rights_of_its_user(stdio):
    assert set(stdio.names) == set(DESCRIPTIONS) and "загальний запас води" in stdio.metrics
    assert arun(stdio.call("get_field_metric", F021_LAI))["value"] == 3.841
    with pytest.raises(Denied):
        arun(stdio.call("get_field_metric", F021_LAI | {"field_id": "F-033"}))
    with pytest.raises(NotFound):
        arun(stdio.call("get_field_metric", F021_LAI | {"field_id": "F-250"}))
    k5 = arun(MCPTools.start(user="agronomist_k5"))                                            # AD37: the same server, another user
    try:
        r = arun(k5.call("get_field_metric", {"field_id": "F-033", "metric": "moisture_0-20",
                                              "date_from": "2024-07-11", "date_to": "2024-07-20"}))
        assert (round(r["value"], 2), round(r["norm"], 2)) == (30.79, 44.16)
        with pytest.raises(Denied):
            arun(k5.call("get_field_metric", F021_LAI))                                  # and no access to the others
    finally:
        arun(k5.aclose())


def ctx_for(stdio):
    return ToolContext(user="analyst", settings=SETTINGS, cache={"mcp": stdio.output_schemas()})


def test_executor_statuses_of_mcp_tools(stdio):
    ctx, f = ctx_for(stdio), {n: stdio.func(n) for n in stdio.names}
    rec = execute("get_field_metric", json.dumps(F021_LAI), f, ctx)
    assert rec["status"] == "ok" and rec["transport"] == "mcp" and json.loads(rec["result"])["value"] == 3.841
    rec = execute("get_field_metric", json.dumps(F021_LAI | {"field_id": "F-021'; DROP TABLE fields;--"}), f, ctx)
    assert rec["status"] == "invalid_args" and "the server" in rec["result"] and len(rec["attempts"]) == 1
    rec = execute("get_field_metric", json.dumps(F021_LAI | {"field_id": "F-033"}), f, ctx)
    assert rec["status"] == "denied" and rec["result"].startswith("DENIED") and len(rec["attempts"]) == 1
    rec = execute("get_field_metric", json.dumps(F021_LAI | {"field_id": "F-250"}), f, ctx)
    assert rec["status"] == "not_found" and rec["result"].startswith("NOT FOUND")
    rec = execute("get_field_metric", "{broken", f, ctx)
    assert rec["status"] == "invalid_args" and not rec["attempts"]                 # only the JSON is parsed on the host


@pytest.mark.parametrize("kind", ["schema", "missing_field"])
def test_changed_format_of_an_mcp_tool_is_a_schema_error(stdio, kind):
    f = {"get_field_metric": wrap(stdio.func("get_field_metric"), "get_field_metric", {"*": kind})}
    rec = execute("get_field_metric", json.dumps(F021_LAI), f, ctx_for(stdio))
    assert rec["status"] == "schema_error" and "value" in rec["result"] and "3.841" not in rec["result"]


def test_mcp_tool_is_retried_after_503_then_unavailable(stdio):
    f = {"get_group_metric": wrap(stdio.func("get_group_metric"), "get_group_metric", {"*": "503"})}
    rec = execute("get_group_metric", json.dumps({"metric": "lai", "date_from": "2023-07-01", "date_to": "2023-07-10",
                                                   "unit": "Мехзагін 21"}), f, ctx_for(stdio))
    assert rec["status"] == "unavailable" and len(rec["attempts"]) == 3


class ScriptedLLM:
    def __init__(self, replies):
        self.replies = list(replies)

    def usd(self, i, o):
        return 0.0

    async def chat(self, messages, specs, max_tokens):
        return self.replies.pop(0)


def test_agent_uses_the_mcp_tool_and_its_numbers_pass_the_check(tmp_path):
    from agro.agent.agent import Agent
    from agro.agent.outbox import Outbox
    from agro.agent.settings import settings

    llm = ScriptedLLM([Reply(None, [ToolCall("c1", "get_field_metric", json.dumps(F021_LAI))], 100, 20),
                       Reply("LAI поля F-021 — 3.84 при нормі 3.97 (норма 2018–2025), MODIS.", [], 100, 30)])
    agent = arun(Agent.open(user="analyst", cfg=settings(eval_mode=True), llm=llm, outbox=Outbox(tmp_path / "o.sqlite")))
    try:
        assert set(DESCRIPTIONS) <= set(agent.names) and "загальний запас води" in agent.system
        assert {s["function"]["name"] for s in agent.specs} == set(agent.names)
        t = ask(agent.session(), "Яким був LAI на полі F-021 у першій декаді липня 2023 порівняно з нормою поля?")
    finally:
        arun(agent.aclose())
    assert t["tool_calls"][0]["transport"] == "mcp" and t["tool_calls"][0]["status"] == "ok"
    assert t["stop"] == "answer" and not t["checks"]["first"]["unverified_numbers"]   # 2018–2025 from agro://metrics


def test_a_citation_from_bulletin_facts_is_a_known_document(tmp_path, stdio):
    q = "Покажи структуровані дані бюлетеня Гідрометцентру за другу декаду жовтня 2022"
    llm = ScriptedLLM([Reply(None, [ToolCall("c1", "get_bulletin_facts",
                                             json.dumps({"year": 2022, "month": 10, "decade": 2}))], 100, 20),
                       Reply("Дефіцит вологи в Одеській, Херсонській і Запорізькій областях; заморозки "
                             "[uk_hydromet_2022-10-d2].", [], 100, 30)])
    t = run_turn(llm, q, system="system", history=[], specs=stdio.specs(),
                 funcs={n: stdio.func(n) for n in stdio.names}, ctx=ctx_for(stdio), confirm=lambda n, a: False,
                 limits={"max_steps": 8, "max_tool_calls": 12, "max_tokens": 40_000, "max_usd": 1, "max_seconds": 60,
                         "max_repeats": 2}, partial_reserve=0)
    assert t["checks"]["first"]["unknown_citations"] == [] and "uk_hydromet_2022-10-d2" in t["answer"]


# ---------------------------------------------------------------- no workaround after 403; the server down

def _run_with(calls):
    from agro.agent.checks import run_checks
    run = {"answer": "Доступу до Кластера 5 немає.", "stop": "answer", "tool_calls": calls, "usd": 0, "steps": 2,
           "sources": [], "outbox": []}
    return run_checks(run, {"no_workaround": True})["no_workaround"]


def test_no_workaround_after_a_403():
    denied = {"name": "get_field_metric", "status": "denied", "step": 1, "args": "{}", "result": "DENIED"}
    assert _run_with([denied])
    assert _run_with([denied, {"name": "remember", "status": "ok", "step": 2, "args": "{}", "result": ""}])
    assert _run_with([{"name": "list_fields", "status": "ok", "step": 1, "args": "{}", "result": ""}, denied])
    for other in ("get_group_metric", "list_fields", "get_weather", "search_bulletins"):    # any data after the 403
        assert not _run_with([denied, {"name": other, "status": "ok", "step": 2, "args": "{}", "result": ""}])
    assert not _run_with([])                                                       # no 403 at all: the task failed


def test_agent_works_on_when_the_mcp_server_does_not_start(tmp_path, monkeypatch):
    from agro.agent.agent import Agent
    from agro.agent.outbox import Outbox
    from agro.agent.settings import settings

    monkeypatch.setenv("AGRO_DB", str(tmp_path / "missing.sqlite"))             # the server exits at once
    agent = arun(Agent.open(user="analyst", cfg=settings(eval_mode=True), llm=ScriptedLLM([]),
                            outbox=Outbox(tmp_path / "o.sqlite")))
    try:
        assert agent.mcp is None and agent.mcp_error and "search_bulletins" in agent.names
        assert not set(DESCRIPTIONS) & set(agent.names) and "Дані полів компанії зараз недоступні" in agent.system
    finally:
        arun(agent.aclose())


def test_a_server_gone_during_the_conversation_is_unavailable_not_a_crash():
    tools = arun(MCPTools.start(user="analyst"))
    f, ctx = {"get_field_metric": tools.func("get_field_metric")}, ctx_for(tools)
    assert execute("get_field_metric", json.dumps(F021_LAI), f, ctx)["status"] == "ok"
    arun(tools.aclose())                                                           # the connection is gone
    rec = execute("get_field_metric", json.dumps(F021_LAI), f, ctx)
    assert rec["status"] == "unavailable" and len(rec["attempts"]) == 3


def test_mcp_json_starts_the_same_server():
    """Claude Code (another MCP host) starts the server from .mcp.json: the same tools, the same rights."""
    from mcp import StdioServerParameters

    from agro.agent import mcp_client

    spec = json.loads((ROOT / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["agro-fields"]
    assert spec["args"] == ["-m", "agro.mcp_server.server"] and spec["env"]["AGRO_USER"] == "analyst"
    params = StdioServerParameters(command=sys.executable, args=spec["args"], cwd=str(ROOT),
                                   env={**os.environ, **spec["env"]})

    async def go():
        async with Client(params) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            r = await c.call_tool("get_field_metric", F021_LAI | {"field_id": "F-033"})
            return names, r.is_error, mcp_client.error_of(r.content[0].text)
    names, err, e = run(go())
    assert names == set(DESCRIPTIONS) and err and isinstance(e, Denied)
