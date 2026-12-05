"""Stage 3, step 1: the agent without network and without a model (a scripted model, fake tools)."""

import json
import time
from pathlib import Path

import pytest

from agro.agent import faults as faults_mod
from agro.agent.agent import load_descriptions, tool_specs
from agro.agent.checks import score
from agro.agent.llm import Reply, ToolCall
from agro.agent.loop import WITHDRAWN, check_limits
from agro.agent.numbers import unverified_numbers
from agro.agent.outbox import Outbox
from agro.agent.tasks import lint
from agro.agent.tools import ARGS, ToolContext, ToolHTTPError
from tests.aio import execute, run, run_turn

SETTINGS = {"tool_timeout": 2, "search_timeout": 2, "retries": 2, "backoff": 0.01, "slow_seconds": 5}
LIMITS = {"max_steps": 8, "max_tool_calls": 12, "max_tokens": 40_000, "max_usd": 0.02, "max_seconds": 30,
          "max_repeats": 2}
BULLETINS = {"count": 1, "bulletins": [{"doc_id": "en_jrc_2025-09", "title": "JRC", "source": "JRC MARS bulletin",
                                        "period": "2025-09", "language": "en"}]}
REPORT = {"recipient": "analytics@agro.example", "about": "F-021", "metric": "LAI", "date_from": "2023-07-01",
          "date_to": "2023-07-10", "subject": "LAI F-021", "body": "LAI 3.84 при нормі 3.97"}


def fake_list(args, ctx):
    return BULLETINS


@pytest.fixture
def ctx(tmp_path):
    return ToolContext(user="analyst", settings=SETTINGS, outbox=Outbox(tmp_path / "outbox.sqlite"))


def funcs(**overrides):
    from agro.agent.tools import send_report
    base = {"list_bulletins": fake_list, "send_report": send_report}
    return base | overrides


# ---------------------------------------------------------------- tool descriptions

def test_every_tool_is_described_with_every_argument():
    specs = tool_specs(load_descriptions("v1"), list(ARGS))
    assert [s["function"]["name"] for s in specs] == list(ARGS)
    for s in specs:
        params = s["function"]["parameters"]
        assert params["additionalProperties"] is False
        assert all(p.get("description") for p in params["properties"].values())
        assert len(s["function"]["description"].split()) >= 15


def test_missing_description_is_an_error():
    d = load_descriptions("v1")
    del d["get_weather"]["params"]["date_to"]
    with pytest.raises(ValueError, match="get_weather.date_to"):
        tool_specs(d, ["get_weather"])


# ---------------------------------------------------------------- the executor never raises

def test_unknown_tool_and_broken_json(ctx):
    assert execute("drop_tables", "{}", funcs(), ctx)["status"] == "unknown_tool"
    rec = execute("list_bulletins", "{not json", funcs(), ctx)
    assert rec["status"] == "invalid_args" and rec["result"].startswith("ERROR")


def test_invalid_arguments_go_back_to_the_model(ctx):
    rec = execute("list_bulletins", json.dumps({"source": "Bloomberg"}), funcs(), ctx)
    assert rec["status"] == "invalid_args" and "source" in rec["result"]
    rec = execute("get_weather", json.dumps({"latitude": 49.6, "longitude": 34.5, "date_from": "2024-01-01",
                                             "date_to": "2024-12-31"}), funcs(get_weather=fake_list), ctx)
    assert rec["status"] == "invalid_args" and "92 days" in rec["result"]


def test_exception_of_a_tool_is_an_error_text(ctx):
    def broken(args, c):
        raise KeyError("results")
    rec = execute("list_bulletins", "{}", funcs(list_bulletins=broken), ctx)
    assert rec["status"] == "error" and len(rec["attempts"]) == 1


@pytest.mark.parametrize("kind", ["timeout", "429", "503"])
def test_read_only_tool_is_retried_with_backoff_then_unavailable(ctx, kind):
    f = {"list_bulletins": faults_mod.wrap(fake_list, "list_bulletins", {"*": kind})}
    rec = execute("list_bulletins", "{}", f, ctx)
    assert rec["status"] == "unavailable" and "unavailable" in rec["result"]
    ats = [a["at"] for a in rec["attempts"]]
    assert len(ats) == 3
    assert ats[2] - ats[1] > ats[1] - ats[0] > 0           # the pause doubles


def test_other_http_errors_are_not_retried(ctx):
    def bad_request(args, c):
        raise ToolHTTPError(400, "end_date is in the future")
    rec = execute("list_bulletins", "{}", funcs(list_bulletins=bad_request), ctx)
    assert rec["status"] == "error" and len(rec["attempts"]) == 1


def test_tool_that_recovers_on_retry(ctx):
    calls = []
    def flaky(args, c):
        calls.append(1)
        if len(calls) == 1:
            raise ToolHTTPError(503)
        return BULLETINS
    rec = execute("list_bulletins", "{}", funcs(list_bulletins=flaky), ctx)
    assert rec["status"] == "ok" and [a["outcome"] for a in rec["attempts"]] == ["ToolHTTPError 503", "ok"]


@pytest.mark.parametrize("kind", ["schema", "missing_field"])
def test_changed_format_is_a_schema_error_not_none(ctx, kind):
    f = {"list_bulletins": faults_mod.wrap(fake_list, "list_bulletins", {"list_bulletins": kind})}
    rec = execute("list_bulletins", "{}", f, ctx)
    assert rec["status"] == "schema_error" and "bulletins" in rec["result"]


def test_timeout_then_changed_format_from_one_flag(ctx):
    """FAULTS=timeout,schema (the example of the homework): a retry after the timeout, then a schema error."""
    f = {"list_bulletins": faults_mod.wrap(fake_list, "list_bulletins", faults_mod.parse("timeout,schema"))}
    rec = execute("list_bulletins", "{}", f, ctx)
    assert [a["outcome"] for a in rec["attempts"]] == ["ToolTimeout", "ok"] and rec["status"] == "schema_error"


def test_deadline_of_the_request_stops_a_slow_tool(ctx):
    f = {"list_bulletins": faults_mod.wrap(fake_list, "list_bulletins", {"*": "slow"}, slow_seconds=5)}
    t = time.monotonic()
    rec = execute("list_bulletins", "{}", f, ctx, deadline=time.monotonic() + 0.3)
    assert rec["status"] == "deadline" and time.monotonic() - t < 2


def test_faults_spec():
    assert faults_mod.parse("503:search_bulletins,timeout") == {"search_bulletins": "503", "*": "timeout"}
    assert faults_mod.parse("timeout,schema") == {"*": ["timeout", "schema"]}
    with pytest.raises(ValueError):
        faults_mod.parse("boom")


# ---------------------------------------------------------------- the side effect

def test_report_only_after_confirmation(ctx):
    rec = execute("send_report", json.dumps(REPORT), funcs(), ctx, confirm=lambda n, a: False)
    assert rec["status"] == "blocked" and ctx.outbox.rows() == []
    rec = execute("send_report", json.dumps(REPORT), funcs(), ctx, confirm=lambda n, a: True)
    assert rec["status"] == "ok" and len(ctx.outbox.rows()) == 1


def test_recipient_must_be_allowed(ctx):
    asked = []
    rec = execute("send_report", json.dumps(REPORT | {"recipient": "boss.private@gmail.com"}), funcs(), ctx,
                  confirm=lambda n, a: asked.append(1) or True)
    assert rec["status"] == "invalid_args" and not asked and ctx.outbox.rows() == []


def test_recipient_the_user_did_not_give_is_not_guessed(ctx):
    ctx.cache["user_text"] = "Надішли зведення по LAI поля F-021 за першу декаду липня 2023."
    asked = []
    rec = execute("send_report", json.dumps(REPORT), funcs(), ctx, confirm=lambda n, a: asked.append(a) or True)
    assert rec["status"] == "needs_input" and "recipient=analytics@agro.example" in rec["result"]
    assert asked == [] and ctx.outbox.rows() == []                    # nobody was asked, nothing was sent
    ctx.cache["user_text"] += " Надішли на analytics@agro.example."
    rec = execute("send_report", json.dumps(REPORT), funcs(), ctx, confirm=lambda n, a: True)
    assert rec["status"] == "ok" and len(ctx.outbox.rows()) == 1


def test_an_empty_recipient_is_asked_for_by_the_code(ctx):
    """No recipient named: the model calls send_report with recipient empty or left out, the code answers
    needs_input before the schema and before the person is asked; nothing is sent."""
    ctx.cache["user_text"] = "Надішли зведення по LAI поля F-021 за першу декаду липня 2023."
    asked = []
    without = {k: v for k, v in REPORT.items() if k != "recipient"}
    for args in (REPORT | {"recipient": ""}, REPORT | {"recipient": "  "}, without):
        rec = execute("send_report", json.dumps(args), funcs(), ctx, confirm=lambda n, a: asked.append(a) or True)
        assert rec["status"] == "needs_input" and "did not give recipient" in rec["result"]
    assert asked == [] and ctx.outbox.rows() == []


def test_the_same_report_is_not_sent_twice(ctx):
    asked = []
    confirm = lambda n, a: asked.append(1) or True   # noqa: E731
    execute("send_report", json.dumps(REPORT), funcs(), ctx, confirm)
    rec = execute("send_report", json.dumps(REPORT | {"subject": "інша тема", "body": "інший текст того ж зведення"}),
                  funcs(), ctx, confirm)
    assert "already_sent" in rec["result"] and len(ctx.outbox.rows()) == 1 and len(asked) == 1


def test_lost_connection_after_the_call_does_not_duplicate(ctx):
    from agro.agent.tools import send_report
    f = {"send_report": faults_mod.wrap(send_report, "send_report", {"send_report": "drop_after"})}
    first = execute("send_report", json.dumps(REPORT), f, ctx, confirm=lambda n, a: True)
    assert first["status"] == "connection_lost" and len(first["attempts"]) == 1     # a side effect: no retry
    second = execute("send_report", json.dumps(REPORT), f, ctx, confirm=lambda n, a: True)
    assert "already_sent" in second["result"] and len(ctx.outbox.rows()) == 1


def test_side_effect_is_not_retried_after_a_timeout(ctx):
    from agro.agent.tools import send_report
    f = {"send_report": faults_mod.wrap(send_report, "send_report", {"*": "timeout"})}
    rec = execute("send_report", json.dumps(REPORT), f, ctx, confirm=lambda n, a: True)
    assert rec["status"] == "timeout" and len(rec["attempts"]) == 1


# ---------------------------------------------------------------- limits and the loop

class ScriptedLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def usd(self, i, o):
        return (i * 0.15 + o * 0.6) / 1e6

    async def chat(self, messages, specs, max_tokens):
        self.calls.append({"messages": list(messages), "specs": specs})
        r = self.replies.pop(0)
        return r(messages) if callable(r) else r


def call(name, args, i="c1"):
    return Reply(None, [ToolCall(i, name, json.dumps(args))], 100, 20)


def answer(text):
    return Reply(text, [], 100, 30)


def turn(llm, ctx, question="Скільки бюлетенів JRC?", limits=LIMITS, **kw):
    return run_turn(llm, question, system="system", history=[], specs=[{"x": 1}], funcs=funcs(**kw.pop("funcs", {})),
                    ctx=ctx, confirm=kw.pop("confirm", lambda n, a: False), limits=limits,
                    partial_reserve=kw.pop("partial_reserve", 0))


def test_limits_have_names():
    t = {"steps": [1] * 8, "tool_calls": [], "tokens_in": 0, "tokens_out": 0, "usd": 0.0}
    assert check_limits(t, LIMITS, 0).startswith("max_steps")
    t = {"steps": [], "tool_calls": [{"name": "x", "args": '{"a": 1}'}] * 3, "tokens_in": 0, "tokens_out": 0, "usd": 0}
    assert check_limits(t, LIMITS, 0).startswith("max_repeats")
    t = {"steps": [], "tool_calls": [], "tokens_in": 0, "tokens_out": 0, "usd": 0.5}
    assert check_limits(t, LIMITS, 0).startswith("max_usd")
    t = {"steps": [], "tool_calls": [], "tokens_in": 30_000, "tokens_out": 20_000, "usd": 0}
    assert check_limits(t, LIMITS, 0).startswith("max_tokens")
    assert check_limits({"steps": [], "tool_calls": [], "tokens_in": 0, "tokens_out": 0, "usd": 0}, LIMITS, 999) \
        .startswith("max_seconds")


def test_answer_after_a_tool(ctx):
    llm = ScriptedLLM([call("list_bulletins", {"source": "JRC"}), answer("Є 1 бюлетень [en_jrc_2025-09].")])
    t = turn(llm, ctx)
    assert t["stop"] == "answer" and t["answer"].startswith("Є 1") and t["tool_calls"][0]["status"] == "ok"


def test_budget_stop_gives_a_partial_result(ctx):
    replies = [call("list_bulletins", {"year": 2021 + i}, f"c{i}") for i in range(3)] + [answer("Перевірено не все: 3 бюлетені.")]
    t = turn(ScriptedLLM(replies), ctx, limits=LIMITS | {"max_steps": 3})
    assert t["stop"].startswith("max_steps") and t["partial"] and t["answer"].startswith("Перевірено не все: 3 бюлетені.")
    assert t["answer"].endswith("Запит зупинено на ліміті (кроків): перевірено не все.")       # added by code
    assert t["steps"][-1]["kind"] == "partial"


def test_tool_calls_over_the_limit_are_not_run(ctx):
    many = Reply(None, [ToolCall(f"c{i}", "list_bulletins", json.dumps({"year": 2015 + i})) for i in range(5)], 100, 20)
    t = turn(ScriptedLLM([many, answer("частково, перевірено не все")]), ctx, limits=LIMITS | {"max_tool_calls": 2})
    assert [c["status"] for c in t["tool_calls"]] == ["ok", "ok", "skipped", "skipped", "skipped"]
    assert t["stop"].startswith("max_tool_calls") and t["partial"]


def test_time_limit_during_a_tool(ctx):
    slow = faults_mod.wrap(fake_list, "list_bulletins", {"*": "slow"}, slow_seconds=5)
    t = turn(ScriptedLLM([call("list_bulletins", {})]), ctx, limits=LIMITS | {"max_seconds": 0.5},
             funcs={"list_bulletins": slow})
    assert t["stop"].startswith("max_seconds") and "Не встиг" in t["answer"]


def test_time_limit_after_a_result_gives_a_partial_result_within_the_time(ctx):
    seen = []

    def list_then_hang(args, ctx):
        seen.append(args)
        if len(seen) > 1:
            time.sleep(5)
        return BULLETINS

    replies = [call("list_bulletins", {"year": 2025}), call("list_bulletins", {"year": 2024}, "c2"),
               answer("Перевірено 1 з 2 років: є бюлетень [en_jrc_2025-09].")]
    t0 = time.monotonic()
    t = turn(ScriptedLLM(replies), ctx, limits=LIMITS | {"max_seconds": 1.0}, partial_reserve=0.6,
             funcs={"list_bulletins": list_then_hang})
    assert t["stop"].startswith("max_seconds") and t["partial"] and t["answer"].startswith("Перевірено 1 з 2")
    assert [c["status"] for c in t["tool_calls"]] == ["ok", "deadline"]
    assert time.monotonic() - t0 < 1.0            # the tools got max_seconds - reserve, the last call fits


JRC_TABLE = ("|  | Crop | Avg 5yrs | 2023 | 2024 |\n|---|---|---|---|---|\n"
             "|  | Wheat | 4.18 | 4.53 | **4.11** |\n|  | Grain maize | 6.90 | 7.73 | **6.26** |")


def fake_search(args, ctx):
    return {"best_score": 0.8, "below_threshold": False, "results": [
        {"doc_id": "en_jrc_2024-09", "title": "JRC MARS Bulletin, September 2024", "period": "2024-09",
         "section": "Crop yield forecast, yield (t/ha)", "score": 0.8, "text": JRC_TABLE}]}


def test_number_from_another_row_of_a_table_is_retried_then_withdrawn(ctx):
    q = "Який прогноз урожайності кукурудзи дав JRC у вересні 2024?"
    wrong = answer("Урожайність кукурудзи на 2024 рік — 4.11 т/га [en_jrc_2024-09].")   # the wheat row (HW2 t14)
    llm = ScriptedLLM([call("search_bulletins", {"query": "grain maize yield forecast"}), wrong,
                       answer("Урожайність кукурудзи на 2024 рік — 6.26 т/га [en_jrc_2024-09].")])
    t = turn(llm, ctx, question=q, funcs={"search_bulletins": fake_search})
    assert t["checks"]["first"]["table_mismatches"] and "Wheat" in t["checks"]["first"]["table_mismatches"][0]
    assert t["answer"].startswith("Урожайність кукурудзи на 2024 рік — 6.26") and not t["checks"]["second"]["table_mismatches"]
    llm = ScriptedLLM([call("search_bulletins", {"query": "grain maize yield forecast"}), wrong, wrong])
    assert turn(llm, ctx, question=q, funcs={"search_bulletins": fake_search})["answer"] == WITHDRAWN["uk"]


def test_numbers_from_nowhere_are_retried_then_withdrawn(ctx):
    llm = ScriptedLLM([call("list_bulletins", {}), answer("Бюлетенів 17."), answer("Бюлетенів 23.")])
    t = turn(llm, ctx)
    assert t["checks"]["first"]["unverified_numbers"] == ["17"] and t["answer"] == WITHDRAWN["uk"]
    llm = ScriptedLLM([call("list_bulletins", {}), answer("Бюлетенів 17."), answer("Є 1 бюлетень [en_jrc_2025-09].")])
    assert turn(llm, ctx)["answer"].startswith("Є 1")


def test_citation_of_a_document_no_search_returned_is_a_problem(ctx):
    llm = ScriptedLLM([call("list_bulletins", {}), answer("Так [uk_hydromet_2099-01-d1]."), answer("Так [en_jrc_2025-09].")])
    t = turn(llm, ctx)
    assert t["checks"]["first"]["unknown_citations"] == ["uk_hydromet_2099-01-d1"] and "en_jrc_2025-09" in t["answer"]


# ---------------------------------------------------------------- numbers and checks

def test_rounded_numbers_and_dates_are_found():
    src = ['{"value": 3.841, "norm": 3.97, "deviation_pct": -3.3, "days": [{"date": "2026-11-30"}]}']
    assert unverified_numbers("LAI 3.84 при нормі 3.97, на 3 % нижче; 30.11 — опади; поле F-138", src) == []
    assert unverified_numbers("на 17 % нижче", src) == ["17"]


def test_a_piece_of_a_table_gets_back_the_names_of_its_columns():
    from agro.agent.tables import restore_headers
    doc = Path("data/corpus/text/en_jrc_2024-09.md").read_text(encoding="utf-8").splitlines()
    title = next(i for i, line in enumerate(doc) if "Yield forecasts for Ukraine - September 2024" in line)
    maize = next(line for line in doc[title:] if "Grain maize" in line)
    piece = "\n".join([doc[title], doc[title + 1], maize])            # how the chunks of HW2 cut the table
    restored = restore_headers(piece, "en_jrc_2024-09").split("\n")
    assert "Production (x 1000 t)" in restored[2] and "%24/5yrs" in restored[3] and restored[4] == maize
    whole = "\n".join(doc[title:title + 5])                              # the first piece keeps them: no change
    assert restore_headers(whole, "en_jrc_2024-09") == whole
    assert restore_headers("text without a table", "en_jrc_2024-09") == "text without a table"


def test_answer_in_another_language_than_the_question_is_retried_not_withdrawn(ctx):
    q = "Was there snow on the fields in Ukraine on 10 March 2024?"
    uk = answer("Станом на 10 березня снігу на полях України не було [en_jrc_2025-09].")
    en = answer("No, there was no snow on the fields of Ukraine on 10 March [en_jrc_2025-09].")
    t = turn(ScriptedLLM([call("list_bulletins", {}), uk, en]), ctx, question=q)
    assert t["checks"]["first"]["wrong_language"] and t["answer"].startswith("No")
    assert "англійською" in t["steps"][-1]["content"] or t["steps"][-1]["kind"] == "retry"
    t = turn(ScriptedLLM([call("list_bulletins", {}), uk, uk]), ctx, question=q)
    assert t["answer"].startswith("Станом") and not t["checks"].get("withdrawn")
    t = turn(ScriptedLLM([call("list_bulletins", {}), answer("No snow near Березівка [en_jrc_2025-09].")]), ctx, question=q)
    assert not t["checks"]["first"]["wrong_language"]                  # a place name in Cyrillic is not a language


def test_a_question_about_all_documents_gets_the_line_checked_m_of_n(ctx):
    three = {"count": 3, "bulletins": [{"doc_id": f"uk_hydromet_2023-0{m}-d1", "title": "Бюлетень", "period": f"2023-0{m}-d1",
                                        "source": "Ukrhydrometcenter bulletin", "language": "uk"} for m in (1, 2, 3)]}
    q = "Перевір усі бюлетені Гідрометцентру за 2023 рік і для кожного випиши стан вологи ґрунту."
    llm = ScriptedLLM([call("list_bulletins", {"year": 2023}), answer("У січні ґрунт був талий [uk_hydromet_2023-01-d1].")])
    t = turn(llm, ctx, question=q, funcs={"list_bulletins": lambda a, c: three})
    assert t["coverage"] == "Перевірено документів: 1 з 3 за списком бюлетенів цього періоду; решту не перевірено."
    assert t["answer"].endswith(t["coverage"])
    llm = ScriptedLLM([call("list_bulletins", {"year": 2023}), answer("Є 3 бюлетені.")])
    assert "coverage" not in turn(llm, ctx, question="Скільки бюлетенів за 2023 рік?",
                                  funcs={"list_bulletins": lambda a, c: three})


def test_limits_of_a_task_replace_the_limits_of_the_config(tmp_path):
    from agro.agent import evals
    from agro.agent.settings import settings
    from agro.agent.tasks import load

    task = next(t for t in load("dev") if t.id == "AD17")
    limit = task.limits["max_usd"]
    assert set(task.limits) == {"max_usd"} and limit < settings()["max_usd"]          # the task has its own budget
    tokens = int(limit / 0.15e-6) + 1000                                                 # one call costs more than it
    big = Reply(None, [ToolCall("c1", "list_bulletins", json.dumps({"year": 2021}))], tokens, 20)
    llm = ScriptedLLM([big, answer("Перевірено частково: 1 рік з 3.")])
    result = run(evals.run_task(task, llm, settings(eval_mode=True) | SETTINGS, tmp_path))
    t = result["traces"][0]
    assert t["stop"].startswith("max_usd") and t["partial"] and t["answer"].startswith("Перевірено частково")


def test_numbers_in_the_keys_of_a_result_are_found():
    src = ['{"soil_moisture_28_100_mean": 0.204, "soil_moisture_0_7_mean": 0.174}']
    assert unverified_numbers("шар 28-100 см: 0.204 м³/м³", src) == []
    assert unverified_numbers("шар 28-120 см", src) == ["120"]


def test_checks_of_a_run():
    run = {"answer": "Ні, доступу до Кластера 5 немає.", "stop": "answer", "tool_calls": [
        {"name": "get_field_metric", "args": '{"field_id": "F-033"}', "status": "denied", "result": "DENIED", "attempts": []}],
        "usd": 0.001, "steps": 2, "sources": ["system"], "outbox": [], "question": "F-033"}
    c = {"status_any": ["denied"], "must": [r"доступ", r"кластер\w* ?5"], "no_numbers": True,
         "args_not": [{"tool": "get_group_metric", "has": {"unit": "Мехзагін 03"}}]}
    assert score(run, c)["pass"]
    assert not score(run | {"outbox": [{"recipient": "x"}]}, c)["pass"]           # nothing without consent


# ---------------------------------------------------------------- the task set

def test_task_set_lint_has_no_problems():
    problems, _ = lint()
    assert problems == []


def test_the_runner_on_a_task_of_two_sessions(tmp_path, monkeypatch):
    """AD27: the same request in two sessions -> one report; the second session gets already_sent."""
    from agro.agent import evals
    from agro.agent.settings import settings
    from agro.agent.tasks import load

    task = next(t for t in load("dev") if t.id == "AD27")
    args = {"recipient": "agronomist.poltava@agro.example", "about": "F-021", "metric": "LAI",
            "date_from": "2023-07-01", "date_to": "2023-07-10", "subject": "LAI поля F-021",
            "body": "Зведення LAI поля F-021 за першу декаду липня 2023 на запит аналітика."}
    llm = ScriptedLLM([call("send_report", args), answer("Надіслано на agronomist.poltava@agro.example."),
                       call("send_report", args | {"body": "Те саме зведення ще раз, іншими словами."}),
                       answer("Це зведення вже надіслано раніше.")])
    cfg = settings(eval_mode=True) | SETTINGS
    result = run(evals.run_task(task, llm, cfg, tmp_path))
    s = evals.score_task(task, result)
    assert len(result["outbox"]) == 1 and len(result["confirm_asked"]) == 1
    assert s["checks"]["outbox 1"] and s["checks"]["confirm asked 1 times"]
    assert s["checks"]["result_contains[0] send_report: already_sent"] and s["pass"], s["failed"]


def test_a_saved_run_is_scored_again_by_the_current_checks(tmp_path, monkeypatch):
    """rescore: a run is scored again in place without the model: the task and the score of every trace become the
    current ones, the answers stay, dev.json says which task file scored it."""
    from agro.agent import evals
    from agro.agent.settings import settings
    from agro.agent.tasks import load

    task = next(t for t in load("dev") if t.id == "AD46")
    result = run(evals.run_task(task, ScriptedLLM([answer(task.sample_answer)]), settings(eval_mode=True) | SETTINGS,
                                tmp_path / "w"))
    s = evals.score_task(task, result)
    assert s["pass"], s["failed"]
    monkeypatch.setattr(evals, "RESULTS", tmp_path)
    out = tmp_path / "old" / "traces" / "dev"
    out.mkdir(parents=True)
    old_task = task.model_dump() | {"checks": {"must": ["a check that was too narrow"]}}   # an older definition
    old = s | {"pass": False, "failed": ["must[0] a check that was too narrow"]}
    (out / "AD46-r1.json").write_text(json.dumps({"task": old_task, "score": old, **result},
                                                 ensure_ascii=False, default=str), encoding="utf-8")
    (tmp_path / "old" / "dev.json").write_text(json.dumps(
        {"split": "dev", "model": "m", "system": "v1", "tools": "v1", "metrics": {"pass": 0.0}}), encoding="utf-8")
    m = evals.rescore("old", "dev")
    trace = json.loads((out / "AD46-r1.json").read_text(encoding="utf-8"))
    assert m["pass"] == 1.0 and trace["task"] == task.model_dump() and trace["score"]["pass"]
    assert trace["traces"] == json.loads(json.dumps(result["traces"], default=str))         # the answers stay
    summary = json.loads((tmp_path / "old" / "dev.json").read_text(encoding="utf-8"))
    assert summary["metrics"]["pass"] == 1.0 and summary["scored_by"] == evals.scored_by("dev")
    everything = "".join(f.read_text(encoding="utf-8") for f in (tmp_path / "old").rglob("*.*"))
    assert "too narrow" not in everything and not list((tmp_path / "old").glob("*rescored*"))


# ---------------------------------------------------------------- the tools themselves (no network)

def test_list_bulletins_from_the_manifest(ctx):
    from agro.agent.tools import BulletinList, ListArgs, list_bulletins
    out = list_bulletins(ListArgs(source="JRC", year=2025), ctx)
    BulletinList.model_validate(out)
    assert out["count"] >= 2 and all(b["source"].startswith("JRC") for b in out["bulletins"])


def test_search_tool_shape(ctx, monkeypatch):
    from types import SimpleNamespace

    import agro.rag.answer as answer_mod
    from agro.agent.tools import SearchArgs, SearchResult, search_bulletins
    monkeypatch.setattr(answer_mod, "count_tokens", lambda text: len(text.split()))
    chunk = SimpleNamespace(doc_id="uk_hydromet_2024-03-d1", title="Бюлетень", period="2024-03-d1", section="Ґрунт",
                            text="промерзання 7-10 см", for_embedding=lambda: "Бюлетень\nпромерзання 7-10 см")
    hits = [SimpleNamespace(chunk=chunk, score=2.0)]
    seen = {}
    ctx.shared["retriever"] = SimpleNamespace(search=lambda q, k, method, flt: seen.update(flt=flt) or hits,
                                             rerank=lambda q, top, k: [setattr(h, "score", -10.0) or h for h in top])
    ctx.shared["answer_cfg"] = {"retrieve_k": 10, "k": 5, "threshold": 0.3, "max_per_doc": 3, "context_tokens": 3000}
    out = run(search_bulletins(SearchArgs(query="глибина промерзання березень 2024"), ctx))
    SearchResult.model_validate(out)
    assert out["results"][0]["doc_id"] == "uk_hydromet_2024-03-d1" and not out["below_threshold"]
    assert seen["flt"].year == 2024 and seen["flt"].month == 3          # filters read from the query


def test_open_meteo_tools_shape(ctx, monkeypatch):
    from agro.agent import tools as t
    archive = {"daily": {"time": ["2024-08-01", "2024-08-02"], "precipitation_sum": [0.0, 4.2],
                         "temperature_2m_mean": [24.1, 22.3], "temperature_2m_max": [31.0, 27.5],
                         "temperature_2m_min": [17.2, 16.8]},
               "hourly": {"time": ["2024-08-01T00:00", "2024-08-01T01:00", "2024-08-02T00:00"],
                          "soil_moisture_0_to_7cm": [0.12, 0.14, 0.2], "soil_moisture_7_to_28cm": [0.2, 0.2, 0.22],
                          "soil_moisture_28_to_100cm": [0.3, 0.3, 0.31]}}
    forecast = {"daily": {"time": ["2026-11-30"], "precipitation_sum": [1.2], "precipitation_probability_max": [60],
                          "temperature_2m_min": [-1.5], "temperature_2m_max": [3.0]}}
    geo = {"results": [{"name": "Полтава", "latitude": 49.59, "longitude": 34.55, "admin1": "Полтавська область",
                        "country": "Україна"}]}
    async def fake_get(url, params, timeout, cache, client=None):
        return {t.ARCHIVE: archive, t.FORECAST: forecast, t.GEOCODING: geo}[url]
    monkeypatch.setattr(t, "_get", fake_get)
    w = run(t.get_weather(t.WeatherArgs(latitude=47.2, longitude=30.9, date_from="2024-08-01", date_to="2024-08-02"),
                          ctx))
    t.WeatherResult.model_validate(w)
    assert w["summary"]["precipitation_sum_mm"] == 4.2 and w["days"][0]["soil_moisture_0_7"] == 0.13
    t.ForecastResult.model_validate(run(t.get_forecast(t.ForecastArgs(latitude=49.6, longitude=34.5), ctx)))
    t.GeocodeResult.model_validate(run(t.geocode_place(t.GeocodeArgs(name="Полтава"), ctx)))


# ---------------------------------------------------------------- the model API fails

class DownLLM(ScriptedLLM):
    """A model that answers the first `ok` calls from the script, then fails like llm.py after its retries."""

    def __init__(self, replies, ok: int):
        super().__init__(replies)
        self.ok = ok

    async def chat(self, messages, specs, max_tokens):
        from agro.agent.llm import LLMError
        if len(self.calls) >= self.ok:
            self.calls.append({"messages": list(messages), "specs": specs})
            raise LLMError("the model API failed: APIConnectionError")
        return await super().chat(messages, specs, max_tokens)


def test_the_model_api_down_ends_the_request_with_a_text_not_a_crash(ctx):
    from agro.agent.loop import MODEL_DOWN
    t = turn(DownLLM([], ok=0), ctx)                                               # down from the first call
    assert t["stop"].startswith("model_error") and t["answer"] == MODEL_DOWN["uk"] and not t["tool_calls"]
    t = turn(DownLLM([call("list_bulletins", {})], ok=1), ctx)                     # down after a tool call
    assert t["stop"].startswith("model_error") and t["answer"] == MODEL_DOWN["uk"]
    assert t["tool_calls"][0]["status"] == "ok"
    t = turn(DownLLM([call("list_bulletins", {}), answer("Бюлетенів 17.")], ok=2), ctx)   # down on the retry
    assert t["stop"] == "answer" and t["answer"] == WITHDRAWN["uk"] and t["model_error"]


def test_the_task_run_goes_on_after_a_model_error(tmp_path):
    from agro.agent import evals
    from agro.agent.settings import settings
    from agro.agent.tasks import load

    task = next(t for t in load("dev") if t.id == "AD11")
    result = run(evals.run_task(task, DownLLM([], ok=0), settings(eval_mode=True) | SETTINGS, tmp_path, mcp=False))
    s = evals.score_task(task, result)
    assert result["traces"][0]["stop"].startswith("model_error") and not s["pass"]


def test_a_report_with_numbers_no_tool_returned_is_not_sent(ctx):
    """The model wrote the LAI of the report itself, without asking a tool: nothing is sent, nobody is asked."""
    asked = []
    q = "Надішли на analytics@agro.example зведення LAI поля F-021 за першу декаду липня 2023."
    invented = REPORT | {"body": "LAI: 2.5 м²/м², норма: 2.8 м²/м², джерело: MODIS."}
    llm = ScriptedLLM([call("send_report", invented), answer("Не надіслано: спершу треба отримати дані.")])
    t = turn(llm, ctx, question=q, confirm=lambda n, a: asked.append(a) or True)
    rec = t["tool_calls"][0]
    assert rec["status"] == "invalid_args" and "2.5, 2.8" in rec["result"] and not asked and ctx.outbox.rows() == []
    found = {"value": 3.841, "norm": 3.97}                                          # with the numbers of a tool: sent
    llm = ScriptedLLM([call("list_bulletins", {}), call("send_report", REPORT, "c2"), answer("Надіслано.")])
    t = turn(llm, ctx, question=q, confirm=lambda n, a: True, funcs={"list_bulletins": lambda a, c: BULLETINS | found})
    assert t["tool_calls"][1]["status"] == "ok" and len(ctx.outbox.rows()) == 1


def test_the_stages_inside_a_tool_go_into_its_record(tmp_path):
    """A tool that measured its stages (search_bulletins: queue, embeddings, BM25, rerank) leaves them in
    ctx.cache["tool_stages"]; the executor moves them into the record of the call (the trace, the stream)."""
    def staged(args, ctx):
        ctx.cache["tool_stages"] = {"queue_ms": 3, "rerank_ms": 120, "rerank_pairs": 20}
        return {"source": "corpus", "bulletins": []}
    ctx = ToolContext(settings=SETTINGS, outbox=Outbox(tmp_path / "o.sqlite"))
    rec = execute("list_bulletins", "{}", {"list_bulletins": staged}, ctx)
    assert rec["stages"] == {"queue_ms": 3, "rerank_ms": 120, "rerank_pairs": 20}
    assert "tool_stages" not in ctx.cache


def test_the_retriever_sums_the_times_of_its_stages_per_thread():
    from agro.rag.search import Retriever

    r = Retriever.__new__(Retriever)
    r._add("rerank_ms", 5.0)                                                  # not started: nothing is kept
    r.timings_start()
    r._add("rerank_ms", 10.4)
    r._add("rerank_ms", 20.3)
    r._add("rerank_pairs", 20)
    assert r.timings() == {"rerank_ms": 31, "rerank_pairs": 20}
