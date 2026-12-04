"""The orchestrator and its two agents on a scripted model: who gets the question, which tools each agent has,
the checks of the answer, one budget. No network, no MCP server."""

import json

import pytest

from agro.agent import multi
from agro.agent.llm import Reply, ToolCall
from agro.agent.loop import WITHDRAWN
from agro.agent.memory import MemoryStore
from agro.agent.outbox import Outbox
from agro.agent.settings import settings
from tests.aio import ask

SETTINGS = {"tool_timeout": 2, "search_timeout": 2, "retries": 2, "backoff": 0.01, "slow_seconds": 5}
SEARCH = {"best_score": 0.8, "below_threshold": False, "results": [
    {"doc_id": "en_jrc_2024-09", "title": "JRC MARS Bulletin, September 2024", "period": "2024-09",
     "section": "Crop yield forecast", "score": 0.8, "text": "Grain maize production is forecast at 26.1 Mt."}]}
FIELD = {"field_id": "F-021", "metric": "lai", "value": 3.84, "norm": 3.97, "source": "MODIS MCD15A3H"}


class ScriptedLLM:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def usd(self, i, o):
        return (i * 0.15 + o * 0.6) / 1e6

    async def chat(self, messages, specs, max_tokens):
        self.calls.append({"system": messages[0]["content"], "specs": specs})
        return self.replies.pop(0)


def route(docs=None, data=None):
    return Reply(json.dumps({"docs": docs, "data": data}, ensure_ascii=False), [], 300, 20)


def call(name, args, i="c1"):
    return Reply(None, [ToolCall(i, name, json.dumps(args))], 100, 20)


def answer(text):
    return Reply(text, [], 100, 30)


@pytest.fixture
def make(tmp_path):
    def build(replies):
        llm = ScriptedLLM(replies)
        m = multi.MultiAgent(cfg=settings(eval_mode=True) | SETTINGS, llm=llm, mcp=False,
                             outbox=Outbox(tmp_path / "outbox.sqlite"), memory=MemoryStore(tmp_path / "memory.sqlite"))
        m.roles["docs"]["funcs"]["search_bulletins"] = lambda a, c: SEARCH
        m.roles["data"]["funcs"] = {"get_field_metric": lambda a, c: FIELD}     # stands for the MCP server
        m.roles["data"]["specs"] = [{"type": "function", "function": {"name": "get_field_metric"}}]
        m.ctx.cache["mcp"] = {"get_field_metric": {}}                          # a tool of the MCP server
        return m, llm
    return build


def names(specs):
    return sorted(s["function"]["name"] for s in specs or [])


def test_the_route_is_read_from_json_and_anything_else_is_nobody():
    assert multi.parse_route('{"docs": "Що JRC?", "data": null}') == {"docs": "Що JRC?", "data": None}
    assert multi.parse_route('Ось: {"docs": "null", "data": "LAI F-021"}') == {"docs": None, "data": "LAI F-021"}
    assert multi.parse_route("не JSON") == {"docs": None, "data": None}


def test_each_role_has_only_its_tools_and_none_changes_anything(make):
    m, _ = make([])
    assert names(m.roles["docs"]["specs"]) == ["list_bulletins", "search_bulletins"]
    for role in m.roles.values():
        assert not {"send_report", "remember"} & set(role["funcs"])
    assert m.roles["docs"]["system"].startswith(m.system) and "агент бюлетенів" in m.roles["docs"]["system"]


def test_v2_gives_everything_of_the_bulletins_to_one_agent_and_v1_stays_as_it_was():
    v1, v2 = multi.VERSIONS["v1"]["roles"], multi.VERSIONS["v2"]["roles"]
    assert v1["docs"][1] == ("search_bulletins", "list_bulletins") and v1["data"][1] is multi.MCP
    assert "get_bulletin_facts" in v2["docs"][1] and "get_bulletin_facts" not in v2["data"][1]
    assert set(v2["data"][1]) == {"list_fields", "get_field_metric", "get_group_metric"}
    assert multi.VERSIONS["v3"]["roles"] == v2 and multi.VERSIONS["v3"]["route_check"]
    for spec in multi.VERSIONS.values():
        assert (multi.PROMPTS / spec["orchestrator"]).is_file()
        assert all((multi.PROMPTS / prompt).is_file() for prompt, _ in spec["roles"].values())


def test_every_form_of_a_word_of_the_company_is_found():
    for q in ("Який стан нашої сої", "по всіх наших полях", "на моїх полях", "мій мехзагін", "LAI поля F-104",
              "на полях Мехзагону 21", "у Мехзагоні 27", "кластеру 5", "our fields", "my unit"):
        assert multi.company_named(q), q
    for q in ("Яка ситуація з вологою в Полтавській області?", "Як JRC оцінював кукурудзу?", "Можливо, морози?",
              "Покажи структуровані дані бюлетеня"):
        assert not multi.company_named(q), q


def test_on_dev_every_question_about_the_company_data_names_the_company_and_no_question_about_bulletins_does():
    """The rule of v3 checked on the questions of dev only (test stays blind for it)."""
    from agro.agent.tasks import load

    named = {t.id: any(multi.company_named(step["user"]) for s in t.sessions for step in s if step.get("user"))
             for t in load("dev") if t.kind in multi.KINDS}
    data = {"AD05", "AD06", "AD08", "AD40", "AD41", "AD42", "AD43", "AD44"}       # answered from the field data
    assert {i for i, yes in named.items() if yes} == data


def test_v3_sends_a_question_without_the_company_back_to_the_agent_of_documents(make):
    m, llm = make([route(data="вологозапаси в Одеській області"),
                   call("search_bulletins", {"query": "вологозапаси Одеська"}),
                   answer("На окремих площах запаси були недостатні [en_jrc_2024-09].")])
    t = ask(m.session(), "Яким був стан вологозапасів під кукурудзою в Одеській області?")
    assert t["route_fixed_by_code"] == "data → docs" and t["route_model"]["data"] and t["route"]["data"] is None
    assert [c["agent"] for c in t["tool_calls"]] == ["docs"] and names(llm.calls[1]["specs"]) == [
        "list_bulletins", "search_bulletins"]
    m, _ = make([route(data="LAI F-021"), call("get_field_metric", {"field_id": "F-021"}),
                 answer("LAI поля F-021 — 3.84 при нормі 3.97.")])
    t = ask(m.session(), "Який LAI на полі F-021 у першій декаді липня 2023?")
    assert "route_fixed_by_code" not in t and t["route"]["data"]


def test_a_question_about_bulletins_goes_to_the_agent_of_documents_only(make):
    m, llm = make([route(docs="Як JRC оцінював кукурудзу у вересні 2024?"),
                   call("search_bulletins", {"query": "grain maize production September 2024"}),
                   answer("JRC прогнозував виробництво кукурудзи 26.1 млн т [en_jrc_2024-09].")])
    t = ask(m.session(), "Як JRC оцінював кукурудзу у вересні 2024?")
    assert t["route"] == {"docs": "Як JRC оцінював кукурудзу у вересні 2024?", "data": None}
    assert names(llm.calls[1]["specs"]) == ["list_bulletins", "search_bulletins"] and llm.calls[0]["specs"] is None
    assert [c["agent"] for c in t["tool_calls"]] == ["docs"] and t["answer"].startswith("JRC прогнозував")
    assert t["steps"][0]["kind"] == "route" and t["stop"] == "answer"


def test_the_agent_of_field_data_cannot_search_the_bulletins(make):
    m, _ = make([route(data="LAI F-021"), call("search_bulletins", {"query": "LAI"}),
                 call("get_field_metric", {"field_id": "F-021"}, "c2"), answer("LAI поля F-021 — 3.84 при нормі 3.97.")])
    t = ask(m.session(), "Який LAI на полі F-021 у першій декаді липня 2023?")
    assert [(c["name"], c["status"]) for c in t["tool_calls"]] == [("search_bulletins", "unknown_tool"),
                                                                    ("get_field_metric", "ok")]
    assert t["answer"].startswith("LAI поля F-021 — 3.84")


def test_two_parts_go_to_both_agents_and_are_joined_with_their_sources(make):
    m, _ = make([route(docs="що JRC про кукурудзу", data="LAI F-021"),
                 call("search_bulletins", {"query": "grain maize"}), answer("Виробництво 26.1 млн т [en_jrc_2024-09]."),
                 call("get_field_metric", {"field_id": "F-021"}, "c2"), answer("LAI 3.84 при нормі 3.97 (MODIS).")])
    t = ask(m.session(), "Що JRC писав про кукурудзу у вересні 2024 і який LAI на полі F-021 у липні 2023?")
    assert t["answer"] == ("За бюлетенями:\nВиробництво 26.1 млн т [en_jrc_2024-09].\n\n"
                           "За даними наших полів:\nLAI 3.84 при нормі 3.97 (MODIS).")
    assert {c["agent"] for c in t["tool_calls"]} == {"docs", "data"} and set(t["agents"]) == {"docs", "data"}


def test_a_number_from_nowhere_is_withdrawn_as_in_the_main_agent(make):
    m, _ = make([route(docs="кукурудза JRC"), call("search_bulletins", {"query": "maize"}),
                 answer("Виробництво 31.5 млн т [en_jrc_2024-09]."), answer("Виробництво 33 млн т [en_jrc_2024-09].")])
    t = ask(m.session(), "Як JRC оцінював кукурудзу у вересні 2024?")
    assert t["answer"] == WITHDRAWN["uk"] and t["checks"]["docs"]["first"]["unverified_numbers"] == ["31.5"]


def test_a_question_for_nobody_gets_no_tools_and_no_numbers(make):
    m, llm = make([route()])
    t = ask(m.session(), "Привіт!")
    assert t["answer"] == multi.NOBODY["uk"] and t["tool_calls"] == [] and len(llm.calls) == 1


def test_the_question_has_one_budget():
    limits = {"max_steps": 8, "max_tool_calls": 12, "max_tokens": 40_000, "max_usd": 0.02, "max_seconds": 150,
              "max_repeats": 2}
    left = multi._left(limits, {"usd": 0.015, "seconds": 100, "tokens": 30_000, "tool_calls": 10, "steps": 5})
    assert left == limits | {"max_usd": pytest.approx(0.005), "max_seconds": 50, "max_tokens": 10_000,
                             "max_tool_calls": 2, "max_steps": 3}


def test_the_comparison_puts_both_on_the_same_tasks():
    from agro.agent.tasks import load

    task = next(t for t in load("dev") if t.id == "AD05")
    ask = {"steps": [1, 2], "tool_calls": [{"status": "ok", "transport": "mcp"}], "tokens_in": 10, "tokens_out": 5,
           "usd": 0.002, "seconds": 1.0, "stop": "answer"}
    score = {"pass": True, "failed": [], "group": {"answer": True, "path": True, "effects": True}, "invented": False}
    row = {"id": "AD05", "run": 1, "score": score, "asks": [ask], "outbox": []}
    table = multi.compare("dev", [task], {"main agent (v6, saved)": [row], "orchestrator": [row | {"run": 2}]})
    assert "| main agent (v6, saved) | 1 × 1 | 1.0 | 2.0 | 1.0 | 0.00200 | 0 | 0.0 |" in table
    assert "| orchestrator | 1 × 2 |" in table
