"""Checks by code of the agent's own steps (guards.py): each one fires on its case and not on the case next to it.
A check only says "not like this" and gives one more try; the work (calls, memory) stays with the model."""

import json
from dataclasses import replace

import pytest

from agro.agent.agent import Agent
from agro.agent.guards import (ASK_RECIPIENT_LINE, TOTAL_WATER_LINE, canonical_unit, facts_in, lost_qualifiers,
                               metric_problem, period_problem, productive_mislabel, report_object, scope_problem,
                               years_named)
from agro.agent.llm import Reply, ToolCall
from agro.agent.memory import MemoryStore
from agro.agent.outbox import Outbox
from agro.agent.settings import settings
from agro.agent.tools import ToolContext
from tests.aio import ask, execute, run, run_turn

SETTINGS = {"tool_timeout": 5, "search_timeout": 5, "retries": 0, "backoff": 0.01, "today": "2026-11-30"}
LIMITS = {"max_steps": 8, "max_tool_calls": 12, "max_tokens": 40_000, "max_usd": 1, "max_seconds": 30, "max_repeats": 2}


class ScriptedLLM:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def usd(self, i, o):
        return 0.0

    async def chat(self, messages, specs, max_tokens):
        self.calls.append(list(messages))
        return self.replies.pop(0)


def call(name, args, i="c1"):
    return Reply(None, [ToolCall(i, name, json.dumps(args))], 100, 20)


def answer(text):
    return Reply(text, [], 100, 30)


@pytest.fixture
def ctx(tmp_path):
    """get_field_metric as a tool of the MCP server (validated there): the host only checks what the user asked."""
    return ToolContext(user="analyst", settings=SETTINGS, outbox=Outbox(tmp_path / "outbox.sqlite"),
                       memory=MemoryStore(tmp_path / "memory.sqlite"), cache={"mcp": {"get_field_metric": {}}})


def metric(args, ctx):
    return {"field_id": args["field_id"], "metric": args["metric"], "value": 3.84, "norm": 3.97}


ARGS = {"field_id": "F-021", "metric": "lai", "date_from": "2023-07-01", "date_to": "2023-07-10"}


# ---------------------------------------------------------------- the period

def test_a_year_the_user_did_not_name_is_not_asked_for(ctx):
    ctx.cache["user_text"] = "Яким був LAI на полі F-021 у першій декаді липня 2023 порівняно з нормою поля?"
    funcs = {"get_field_metric": metric}
    assert execute("get_field_metric", json.dumps(ARGS), funcs, ctx, confirm=None)["status"] == "ok"
    rec = execute("get_field_metric", json.dumps(ARGS | {"date_from": "2018-07-01", "date_to": "2018-07-10"}),
                  funcs, ctx, confirm=None)
    assert rec["status"] == "invalid_args" and rec["guard"] == "period" and "2023, not 2018" in rec["result"]
    assert "norm of the field is already" in rec["result"]


def test_a_range_of_years_and_no_year_at_all():
    assert years_named("усі бюлетені за 2021–2023 роки") == {2021, 2022, 2023}
    assert period_problem({"date_from": "2022-07-01", "date_to": "2022-07-10"}, "за 2021–2023 роки") is None
    # no year in the message (AD30): not checked here, the wrong field id is the server's 422
    assert period_problem({"date_from": "2026-11-01", "date_to": "2026-11-10"}, "Покажи вологу поля F-021") is None
    assert period_problem({"date_from": "2023-07-01"}, None) is None                        # no session text


# ---------------------------------------------------------------- the metric

def test_a_metric_is_not_replaced_by_a_similar_one(ctx):
    ctx.cache["user_text"] = "Яким був EVI на полі F-021 у першій декаді липня 2023?"
    funcs = {"get_field_metric": metric}
    rec = execute("get_field_metric", json.dumps(ARGS | {"metric": "ndvi"}), funcs, ctx, confirm=None)
    assert rec["status"] == "invalid_args" and rec["guard"] == "metric" and "asked about EVI, not ndvi" in rec["result"]
    assert execute("get_field_metric", json.dumps(ARGS | {"metric": "evi"}), funcs, ctx, confirm=None)["status"] == "ok"


def test_the_metric_is_checked_only_when_the_user_named_one():
    moisture = "Яка волога ґрунту метрового шару на полі F-068 у першій декаді липня 2023?"
    assert metric_problem({"metric": "moisture_0-100"}, moisture) is None                   # one family, two layers
    assert metric_problem({"metric": "moisture_0-20"}, moisture) is None
    assert metric_problem({"metric": "lai"}, moisture)                                      # not asked for
    assert metric_problem({"metric": "moisture_0-20"}, "Чи є ґрунтова посуха на полі F-061?") is None
    assert metric_problem({"metric": "lai"}, "Який стан кукурудзи за індексом листкової поверхні?") is None


# ---------------------------------------------------------------- the hedge of the source

SOURCE = ["Станом на 31 липня запаси продуктивної вологи в метровому шарі під кукурудзою на окремих площах Одеської "
          "області були недостатніми і становили менше 80 мм. У решті областей запаси були близькими до норми."]


def test_a_hedge_the_answer_left_out_is_found():
    assert lost_qualifiers("Запаси були недостатні, менше 80 мм [uk_hydromet_2023-07-d3].", SOURCE) == \
        ["80: «на окремих площах»"]
    assert lost_qualifiers("На окремих площах запасів було менше 80 мм [uk_hydromet_2023-07-d3].", SOURCE) == []
    # the hedge in another sentence of the answer counts; a number also said without a hedge does not fire
    assert lost_qualifiers("Запасів було менше 80 мм. Так було місцями.", SOURCE) == []
    assert lost_qualifiers("Було 80 мм.", SOURCE + ["Середнє по області — 80 мм."]) == []


def test_the_hedge_gets_one_more_try_and_is_not_withdrawn(ctx):
    result = {"best_score": 0.99, "below_threshold": False,
              "results": [{"doc_id": "uk_hydromet_2023-07-d3", "title": "t", "period": "2023-07", "section": "",
                          "text": SOURCE[0], "score": 0.99}]}
    funcs = {"search_bulletins": lambda a, c: result}
    q = "Яким був стан вологозапасів метрового шару під кукурудзою наприкінці липня 2023 в Одеській області?"
    llm = ScriptedLLM([call("search_bulletins", {"query": "вологозапаси кукурудза Одеська"}),
                       answer("Запаси були недостатні, менше 80 мм [uk_hydromet_2023-07-d3]."),
                       answer("Запаси були недостатні, менше 80 мм [uk_hydromet_2023-07-d3].")])
    t = run_turn(llm, q, system="system", history=[], specs=[], funcs=funcs, ctx=ctx, confirm=lambda n, a: True,
                 limits=LIMITS, partial_reserve=0)
    assert t["checks"]["first"]["lost_qualifiers"] == ["80: «на окремих площах»"]
    assert "на окремих площах" in llm.calls[-1][-1]["content"]                       # the hint of the one more try
    assert not t["checks"].get("withdrawn") and "80 мм" in t["answer"]                 # the numbers are right: kept


# ---------------------------------------------------------------- a fact about the user

def test_facts_only_in_the_strict_form():
    assert facts_in("Я відповідаю за Мехзагін 27. Яка волога?") == {"unit": "Мехзагін 27"}
    assert facts_in("Відтепер «мої поля» — це поля Мехзагону 03.") == {"unit": "Мехзагін 03"}
    assert facts_in("Мене цікавить метровий шар.") == {"layer": "0-100"}
    assert facts_in("Змінюю: надалі показуй орний шар 0–20 см.") == {"layer": "0-20"}
    assert facts_in("Яка волога ґрунту орного шару на полях Мехзагону 27?") == {}           # a question, not a fact
    assert facts_in("Я зараз заміщаю агронома Кластера 5.") == {}


def test_the_model_is_reminded_once_to_save_a_fact_and_saves_it_itself(tmp_path):
    memory = MemoryStore(tmp_path / "m.sqlite")
    llm = ScriptedLLM([answer("На полях Мехзагону 27 даних немає."),                      # forgot remember
                       call("remember", {"key": "unit", "value": "Мехзагін 27"}),
                       answer("Запам'ятав. На полях Мехзагону 27 даних немає.")])
    agent = Agent(user="analyst", cfg=settings(eval_mode=True) | SETTINGS, llm=llm, mcp=False,
                  outbox=Outbox(tmp_path / "o.sqlite"), memory=memory)
    t = ask(agent.session(), "Я відповідаю за Мехзагін 27. Яка волога ґрунту на моїх полях у липні 2023?")
    assert t["memory_nudge"] == {"unit": "Мехзагін 27"} and "remember" in llm.calls[1][-1]["content"]
    assert memory.facts("analyst") == {"unit": "Мехзагін 27"}                          # written by the model's call
    assert t["answer"].startswith("Запам'ятав")


def test_no_reminder_when_memory_has_it_or_the_model_does_not_save_it(tmp_path):
    memory = MemoryStore(tmp_path / "m.sqlite")
    memory.remember("analyst", "unit", "Мехзагін 27")
    llm = ScriptedLLM([answer("Даних немає.")])
    agent = Agent(user="analyst", cfg=settings(eval_mode=True) | SETTINGS, llm=llm, mcp=False,
                  outbox=Outbox(tmp_path / "o.sqlite"), memory=memory)
    assert "memory_nudge" not in ask(agent.session(), "Я відповідаю за Мехзагін 27. Яка волога?")
    llm = ScriptedLLM([answer("Даних немає."), answer("Даних немає, і далі без пам'яті.")])     # reminded once only
    agent = Agent(user="analyst", cfg=settings(eval_mode=True) | SETTINGS, llm=llm, mcp=False,
                  outbox=Outbox(tmp_path / "o2.sqlite"), memory=MemoryStore(tmp_path / "m2.sqlite"))
    t = ask(agent.session(), "Я веду Мехзагін 21. Яка волога?")
    assert t["answer"] == "Даних немає, і далі без пам'яті." and len(llm.calls) == 2


# ---------------------------------------------------------------- the idempotency key (after test v5g: AT27)

def test_the_key_of_a_report_is_its_families_of_metrics_not_its_wording():
    from agro.agent.outbox import idempotency_key

    def key(metric):
        return idempotency_key("analyst", "agronomist.sumy@agro.example", "F-045", metric, "2024-07-11", "2024-07-20")

    assert key("волога 0–100 см") == key("волога 0–100 см та 0–20 см") == key("волога 0–20 см, волога 0–100 см")
    assert key("LAI") == key("lai") != key("волога 0–100 см")                   # two reports, not one
    assert key("LAI та волога") == key("волога і LAI")                          # the order of the words
    assert key("опади") != key("температура")                                  # unknown: by its words


# ---------------------------------------------------------------- the rules of the company (AT32)

def _search_ctx(tmp_path, score):
    from types import SimpleNamespace

    from agro.agent import overlay
    from agro.rag.search import Hit

    news = next(c for c, m in overlay.load() if m.get("kind") != "rule")
    chunk = replace(news, doc_id="uk_hydromet_2023-07-d3", chunk_id="uk_hydromet_2023-07-d3#0",
                    text="Запаси вологи були близькими до норми.")
    retriever = SimpleNamespace(search=lambda q, k, method, flt: [Hit(chunk, 3.0, {})],
                                rerank=lambda q, top, k: [setattr(h, "score", score) or h for h in top])
    cfg = {"retrieve_k": 10, "k": 5, "threshold": 0.3, "max_per_doc": 3, "context_tokens": 3000}
    return ToolContext(user="analyst", settings=SETTINGS | {"today": "2026-11-30"}, outbox=Outbox(tmp_path / "o.sqlite"),
                       shared={"retriever": retriever, "answer_cfg": cfg})


@pytest.fixture
def plain_tokens(monkeypatch):
    import agro.rag.answer as answer_mod
    monkeypatch.setattr(answer_mod, "count_tokens", lambda text: len(text.split()))


def test_a_rule_is_added_by_its_keywords_whatever_its_score(tmp_path, plain_tokens):
    from agro.agent import overlay
    from agro.agent.tools import SearchArgs, search_bulletins

    ctx = _search_ctx(tmp_path, score=-12.0)                                     # the reranker scores them low
    ctx.cache["user_text"] = "Is there a soil drought on field F-005 according to the current regulation?"
    out = run(search_bulletins(SearchArgs(query="ситуація на полі F-005", year=2026, month=10), ctx))
    ids = [r["doc_id"] for r in out["results"]]
    assert ids[0] == "uk_hydromet_2023-07-d3"                                   # added to the results, not instead
    assert {"synthetic_rule_drought_v1", "synthetic_rule_drought_v2"} <= set(ids) and out["conflicts"]
    ctx.cache["user_text"] = "Що писав JRC про рапс на заході України навесні 2025?"
    out = run(search_bulletins(SearchArgs(query="рапс захід України весна 2025"), ctx))
    assert not any(r["doc_id"].startswith("synthetic_rule") for r in out["results"])
    assert overlay.keyword_docs("посуха", flt=None) and not overlay.keyword_docs("озимі на сході", flt=None)


# ---------------------------------------------------------------- total water, the question after needs_input

MOISTURE = {"field_id": "F-068", "metric": "moisture_0-100", "value": 286.8, "norm": 211.7}


def _turn(ctx, question, replies, funcs, limits=LIMITS):
    llm = ScriptedLLM(replies)
    return llm, run_turn(llm, question, system="system", history=[], specs=[], funcs=funcs, ctx=ctx,
                         confirm=lambda n, a: True, limits=limits, partial_reserve=0)


def test_productive_moisture_gets_the_name_of_the_total_water_in_the_language_of_the_question(ctx):
    funcs = {"get_field_metric": lambda a, c: MOISTURE}
    args = {"field_id": "F-068", "metric": "moisture_0-100", "date_from": "2023-07-01", "date_to": "2023-07-10"}
    q = "What were the productive moisture reserves on field F-068 in the first dekad of July 2023?"
    llm, t = _turn(ctx, q, [call("get_field_metric", args), answer("Productive moisture was 286.8 mm."),
                            answer("There is no productive moisture in the data; the total water was 286.8 mm.")], funcs)
    assert t["checks"]["first"]["total_water_missing"] and "total water" in llm.calls[-1][-1]["content"]
    assert t["answer"].startswith("There is no productive") and not t["checks"].get("withdrawn")
    q = "Яка волога ґрунту на полі F-068 у першій декаді липня 2023?"                # not asked about productive
    _, t = _turn(ctx, q, [call("get_field_metric", args), answer("Волога була 286.8 мм.")], funcs)
    assert not t["checks"]["first"]["total_water_missing"] and "second" not in t["checks"]


def test_after_needs_input_the_answer_asks_whom_to_send_it_to(ctx):
    from agro.agent.tools import send_report

    ctx.cache["user_text"] = "Надішли зведення по LAI поля F-021 за першу декаду липня 2023."
    report = {"recipient": "", "about": "F-021", "metric": "LAI", "date_from": "2023-07-01", "date_to": "2023-07-10",
              "subject": "LAI F-021", "body": "LAI поля F-021"}
    funcs = {"send_report": send_report}
    llm, t = _turn(ctx, ctx.cache["user_text"], [call("send_report", report), answer("LAI поля F-021 був у нормі."),
                                                 answer("Кому надіслати зведення?")], funcs)
    assert t["checks"]["first"]["recipient_not_asked"] and "спитай, кому надіслати" in llm.calls[-1][-1]["content"]
    assert t["answer"] == "Кому надіслати зведення?"
    _, t = _turn(ctx, ctx.cache["user_text"], [call("send_report", report), answer("Кому надіслати?")], funcs)
    assert not t["checks"]["first"]["recipient_not_asked"] and "second" not in t["checks"]


def test_one_more_try_for_two_checks_and_none_beyond_the_limits(ctx):
    from agro.agent.tools import send_report

    ctx.cache["user_text"] = "Надішли зведення про продуктивні запаси вологи поля F-068 за першу декаду липня 2023."
    report = {"recipient": "", "about": "F-068", "metric": "волога", "date_from": "2023-07-01", "date_to": "2023-07-10",
              "subject": "s", "body": "b"}
    args = {"field_id": "F-068", "metric": "moisture_0-100", "date_from": "2023-07-01", "date_to": "2023-07-10"}
    funcs = {"get_field_metric": lambda a, c: MOISTURE, "send_report": send_report}
    replies = [call("get_field_metric", args), call("send_report", report, "c2"), answer("Продуктивна волога 286.8 мм."),
               answer("Продуктивних запасів немає, загальний запас води 286.8 мм. Кому надіслати?")]
    llm, t = _turn(ctx, ctx.cache["user_text"], replies, funcs)
    first = t["checks"]["first"]
    assert first["total_water_missing"] and first["recipient_not_asked"] and len(llm.calls) == 4   # one retry
    tight = LIMITS | {"max_tokens": 300}                                         # the budget of the task is spent
    llm, t = _turn(ctx, ctx.cache["user_text"], replies[:2] + [answer("Волога 286.8 мм.")], funcs, limits=tight)
    assert t["checks"]["retry_skipped"].startswith("max_tokens") and "second" not in t["checks"]
    assert t["completed_by_code"] == [TOTAL_WATER_LINE["uk"], ASK_RECIPIENT_LINE["uk"]]   # no try left: code adds them
    assert t["answer"].startswith("Волога 286.8 мм.") and "зупинено на ліміті" in t["answer"]


# ---------------------------------------------------------------- smart v6: the final answer is checked again

def test_a_question_lost_by_the_one_more_try_is_added_by_code(ctx):
    """AT26: the first answer asked in the wrong language, the one more try fixed the language and lost the question."""
    from agro.agent.tools import send_report

    ctx.cache["user_text"] = "Send a short report on the soil moisture of field F-068 for the first dekad of July 2023."
    report = {"recipient": "", "about": "F-068", "metric": "moisture", "date_from": "2023-07-01",
              "date_to": "2023-07-10", "subject": "s", "body": "b"}
    replies = [call("send_report", report), answer("Зведення не надіслано, оскільки не вказано адресата. Кому надіслати звіт?"),
               answer("The soil moisture of field F-068 in the first dekad of July 2023 was close to the norm.")]
    _, t = _turn(ctx, ctx.cache["user_text"], replies, {"send_report": send_report})
    assert t["checks"]["first"]["wrong_language"] and t["checks"]["second"]["recipient_not_asked"]
    assert t["completed_by_code"] == [ASK_RECIPIENT_LINE["en"]] and t["answer"].endswith("to whom should I send it?")


def test_total_water_called_productive_moisture_is_withdrawn_or_completed(ctx):
    funcs = {"get_field_metric": lambda a, c: MOISTURE}
    args = {"field_id": "F-068", "metric": "moisture_0-100", "date_from": "2023-07-01", "date_to": "2023-07-10"}
    q = "Які продуктивні запаси вологи на полі F-068 у першій декаді липня 2023?"
    wrong = answer("Продуктивні запаси вологи становили 286.8 мм.")
    _, t = _turn(ctx, q, [call("get_field_metric", args), wrong, wrong], funcs)              # kept after the try
    assert t["checks"]["first"]["productive_mislabel"] and t["checks"]["withdrawn"]
    _, t = _turn(ctx, q, [call("get_field_metric", args), wrong, answer("На полі F-068 загальний запас води 287 мм.")],
                 funcs)                                                       # renamed, but "no productive" not said
    assert not t["checks"].get("withdrawn") and t["completed_by_code"] == [TOTAL_WATER_LINE["uk"]]
    assert productive_mislabel("Продуктивних запасів немає; загальний запас води 286.8 мм.",
                               [{"status": "ok", "args": "moisture_0-100", "result": '{"value": 286.8}'}]) is False


# ---------------------------------------------------------------- smart v6: the arguments

def test_the_object_of_a_report_is_its_id_and_a_unit_is_named_as_in_the_data():
    from agro.agent.outbox import idempotency_key

    assert report_object("поле F-045") == report_object("F-045") == report_object("LAI поля f-045") == "F-045"
    assert report_object("Мехзагону 3") == "Мехзагін 03" and report_object("бюлетені JRC") == "бюлетені jrc"
    assert report_object("F-045") != report_object("F-021")
    key = lambda about: idempotency_key("analyst", "a@agro.example", about, "волога", "2024-07-11", "2024-07-20")
    assert key("поле F-045") == key("F-045") != key("F-068")
    assert canonical_unit("Мехзагон 03") == canonical_unit("мехзагону 3") == "Мехзагін 03"
    assert canonical_unit("Борщівський район") == "Борщівський район"


def test_the_check_of_the_arguments_compares_a_unit_as_the_agent_passes_it():
    from agro.agent.checks import _has
    call = {"name": "get_group_metric", "args": '{"metric": "lai", "unit": "Мехзагон 21"}'}
    assert _has(call, {"metric": "lai", "unit": "Мехзагін 21"})
    assert not _has(call, {"metric": "lai", "unit": "Мехзагін 12"})


def test_a_named_field_is_not_looked_for_in_lists_and_groups():
    said = "Is there a soil drought on field F-005 in the first dekad of October 2026 according to the regulation?"
    assert "F-005" in scope_problem({"year": 2026}, said)
    assert scope_problem({"unit": "Мехзагін 21"}, "Який LAI на полях Мехзагону 21 у липні 2023?") is None


def test_the_layer_in_memory_is_kept_when_the_message_names_none():
    said = "Яка волога ґрунту на полі F-068 у першій декаді липня 2023?"
    assert metric_problem({"metric": "moisture_0-100"}, said, layer="0-20")
    assert metric_problem({"metric": "moisture_0-20"}, said, layer="0-20") is None
    assert metric_problem({"metric": "moisture_0-100"}, "Яка волога метрового шару на полі F-068?", layer="0-20") is None
    assert metric_problem({"metric": "moisture_0-100"}, said, layer=None) is None
