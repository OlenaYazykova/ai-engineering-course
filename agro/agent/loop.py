"""The agent loop: model -> tool calls -> results -> model ... -> answer, with limits and a trace.

Before every model call the limits are checked (check_limits); the first one reached is the reason to
stop, written to the trace (`stop`):
    answer          the model answered without asking for more tools
    max_steps       model calls of the request
    max_tool_calls  tool calls of the request (a model may ask for several in one step)
    max_tokens      input + output tokens
    max_usd         cost
    max_seconds     wall time (also when the time runs out during a tool call)
    max_repeats     the same tool with the same arguments again and again
    model_error     the model API failed after the retries of llm.py (network, 5xx, a refused key): the answer is
                    a fixed text, the agent does not crash
When a limit stops the agent, it does not just stop: one last call without tools turns what was found
into a partial result, and code adds the line "stopped on the limit (...): not everything was checked" (the
model is not trusted to say it). For the time limit the tools get
max_seconds - partial_reserve seconds, so that this last call fits; if no tool returned anything by then,
the answer is a fixed text.

After the answer, code finds numbers no tool returned (numbers.py), numbers taken from another row or
column of a table than the sentence is about (table_mismatches of HW2, agro/rag/verify.py: maize
yield from the wheat row) and citations [doc_id] of documents no search returned; the model gets one more
try with the problems listed, and an answer that still has them is withdrawn: a wrong number is worse than
no answer. An answer in another language than the question (an English question, a Ukrainian
bulletin, a Ukrainian answer) gets the same one more try, but is not withdrawn for that; so does an answer that
left out the hedge its source gives a number with ("на окремих площах", guards.lost_qualifiers), one that calls the
total water of the field data productive moisture (guards.total_water_missing), one that does not ask for the
recipient after needs_input (guards.recipient_not_asked) and one that gives facts of the bulletins with no citation
at all (uncited_facts: a search above its threshold, numbers of its fragments that no other tool gave, no [doc_id];
course project, AT31: a right answer about field notes without its source). One more try per answer, whatever checks fired; for
these soft problems only within the limits of the task (else the answer stays, with the line of the limit). The
final answer is checked again, whatever the one more try changed: a number of the soil water called productive
moisture withdraws it (guards.productive_mislabel); a sentence it must have and code can write (no productive
moisture in the data; whom to send the report to) is added by code (trace["completed_by_code"]). A wrong answer
does not reach the user: it is fixed by the model, completed by code or withdrawn.

When the message of the user tells a fact about the user in a strict form ("я веду Мехзагін 27", guards.facts_in)
and the model answers without saving it, the code reminds it once to save it with remember (trace["memory_nudge"]);
the model writes to memory, not the code.

When the question asks for all documents ("усі", "кожен", "all", "every") and list_bulletins of the request
returned more documents than the answer cites, code adds a line "checked M of N documents" to the answer
(trace["coverage"]): the model is not trusted to say that it did not go through everything. In the same way,
when search_bulletins found two versions of one rule (conflicts) and the answer cites one of them without naming
the conflict with every version cited, code adds the line "Конфлікт версій регламенту: діє ...; інша: ..." (trace["conflict_note"]).

Async (homework 4): run_turn is a coroutine; the model and the tools are awaited, so one request waiting for the
model does not stop the others. on_event(event) (a function or a coroutine function) gets every stage as it
happens, for the stream of the API (SSE): {"type": "step"} after a call of the model (kind, ms, tokens, $, the tools
it asked for), {"type": "tool_start"} and {"type": "tool"} around a tool call (status, ms, MCP or local), {"type":
"guard", "stage": "output"} when the checks of the answer made the model try again, withdrew the answer or
completed it by code. The text of the answer is not an event: it is given after the checks (trace["answer"]).
"""

import inspect
import json
import re
import time

from ..rag.answer import language
from ..rag.verify import sentences, table_mismatches
from .executor import execute
from .guards import (ASK_RECIPIENT_HINT, ASK_RECIPIENT_LINE, TOTAL_WATER_HINT, TOTAL_WATER_LINE, facts_in,
                     lost_qualifiers, productive_mislabel, recipient_not_asked, total_water_missing)
from .llm import LLMError, Reply, assistant_message
from .numbers import numbers_found_only_in, unverified_numbers
from .overlay import CONFLICT_SAID, conflict_line

LIMIT_KEYS = ("max_steps", "max_tool_calls", "max_tokens", "max_usd", "max_seconds", "max_repeats")
TIMEOUT_TEXT = {"uk": "Не встиг отримати дані за відведений час. Спробуйте, будь ласка, пізніше.",
                "en": "I could not get the data in the time available. Please try again later."}
MODEL_DOWN = {"uk": "Модель зараз недоступна (помилка з'єднання з API моделі). Спробуйте, будь ласка, пізніше.",
              "en": "The model is unavailable now (the connection to the model API failed). Please try again later."}
PARTIAL_LINE = {"uk": "Запит зупинено на ліміті ({limit}): перевірено не все.",
                "en": "The request stopped on a limit ({limit}): not everything was checked."}
LIMIT_NAMES = {"uk": {"max_steps": "кроків", "max_tool_calls": "викликів інструментів", "max_tokens": "токенів",
                      "max_usd": "бюджет", "max_seconds": "час", "max_repeats": "повторів"},
               "en": {"max_steps": "steps", "max_tool_calls": "tool calls", "max_tokens": "tokens",
                      "max_usd": "budget", "max_seconds": "time", "max_repeats": "repeats"}}
WITHDRAWN = {"uk": "Не можу дати перевірену відповідь: частина чисел чи посилань не підтверджена інструментами.",
             "en": "I cannot give a checked answer: some numbers or citations are not confirmed by the tools."}
PARTIAL_NOTE = ("СИСТЕМА: запит зупинено на ліміті ({reason}). Інструменти більше недоступні. Дай частковий "
                "результат лише з того, що вже отримано від інструментів, з посиланнями, і прямо скажи, що "
                "перевірено не все (скільки з скількох, якщо відомо) і як звузити запит. Мова відповіді — мова "
                "питання.")
RETRY_NOTE = ("СИСТЕМА: перевірка відповіді знайшла проблеми: {problems}. Перепиши відповідь: залиш лише числа з "
              "результатів інструментів (можна округлити), нічого не обчислюй сам, з таблиці бери лише рядок і стовпець "
              "того, про що речення (культура, область, рік, показник), а якщо такого рядка немає — так і скажи; "
              "посилайся лише на doc_id з результатів пошуку. Мова відповіді — мова питання. Не викликай інструменти.")
MEMORY_NOTE = ("СИСТЕМА: користувач повідомив факт про себе: {facts}. Збережи його через remember, потім відповідай "
               "на питання.")
DOC_CITATION = re.compile(r"\[([a-z0-9_][a-z0-9_.\-]+(?:\s*,\s*[a-z0-9_][a-z0-9_.\-]+)*)\]")


def check_limits(trace: dict, limits: dict, seconds: float) -> str | None:
    """One reason to stop (the name of the limit, then the details), or None."""
    if len(trace["steps"]) >= limits["max_steps"]:
        return f"max_steps: {len(trace['steps'])} model calls"
    if len(trace["tool_calls"]) >= limits["max_tool_calls"]:
        return f"max_tool_calls: {len(trace['tool_calls'])} tool calls"
    if trace["tokens_in"] + trace["tokens_out"] >= limits["max_tokens"]:
        return f"max_tokens: {trace['tokens_in'] + trace['tokens_out']} tokens"
    if trace["usd"] >= limits["max_usd"]:
        return f"max_usd: ${trace['usd']:.4f}"
    if seconds >= limits["max_seconds"]:
        return f"max_seconds: {seconds:.0f} s"
    counts: dict[tuple, int] = {}
    for c in trace["tool_calls"]:
        try:
            key = (c["name"], json.dumps(json.loads(c["args"] or "{}"), sort_keys=True))
        except json.JSONDecodeError:
            key = (c["name"], c["args"])
        counts[key] = counts.get(key, 0) + 1
        if counts[key] > limits["max_repeats"]:
            return f"max_repeats: {c['name']} with the same arguments {counts[key]} times"
    return None


def cited_doc_ids(answer: str) -> list[str]:
    out = []
    for m in DOC_CITATION.finditer(answer or ""):
        out += [x.strip() for x in m.group(1).split(",")]
    return out


def found_doc_ids(tool_calls: list[dict]) -> set[str]:
    ids = set()
    for c in tool_calls:
        if c["name"] in ("search_bulletins", "list_bulletins", "get_bulletin_facts") and c["status"] == "ok":
            data = json.loads(c["result"])
            ids |= {r["doc_id"] for r in data.get("results", data.get("bulletins", []))}
    return ids


def found_texts(tool_calls: list[dict]) -> list[str]:
    """Texts of the fragments the searches returned (the tables of the bulletins are in them)."""
    out = []
    for c in tool_calls:
        if c["name"] == "search_bulletins" and c["status"] == "ok":
            out += [r["text"] for r in json.loads(c["result"]).get("results", [])]
    return out


def uncited_facts(answer: str, sources: list[str], tool_calls: list[dict]) -> list[str]:
    """Numbers of the found fragments of the bulletins in an answer that cites no document: the facts of a search
    above its threshold need their [doc_id]. Not for an answer that cites a document, for numbers that the question,
    the system prompt or another tool (MCP, Open-Meteo) also gave, nor when every search was below its threshold
    (then the answer is "not in the documents")."""
    if cited_doc_ids(answer):
        return []
    texts = []
    for c in tool_calls:
        if c["name"] == "search_bulletins" and c["status"] == "ok":
            data = json.loads(c["result"])
            if data.get("results") and not data.get("below_threshold"):
                texts += [r["text"] for r in data["results"]]
    if not texts:
        return []
    found = {c["result"] for c in tool_calls if c["name"] == "search_bulletins" and c["status"] == "ok"}
    return numbers_found_only_in(answer, texts, [s for s in sources if s not in found])


def answer_problems(answer: str, sources: list[str], tool_calls: list[dict], question: str = "") -> dict:
    found, texts = found_doc_ids(tool_calls), found_texts(tool_calls)
    wrong_cells = []
    if texts:
        for s in sentences(answer or ""):
            wrong_cells += [m for m in table_mismatches(s, texts, question) if m not in wrong_cells]
    return {"unverified_numbers": unverified_numbers(answer, sources),
            "unknown_citations": [d for d in cited_doc_ids(answer) if d not in found],
            "table_mismatches": wrong_cells,
            "productive_mislabel": productive_mislabel(answer, tool_calls),
            "wrong_language": wrong_language(answer, question),
            "lost_qualifiers": lost_qualifiers(answer, texts),
            "total_water_missing": total_water_missing(question, answer, tool_calls),
            "recipient_not_asked": recipient_not_asked(answer, tool_calls),
            "uncited_facts": uncited_facts(answer, sources, tool_calls)}


SOFT = ("wrong_language", "lost_qualifiers", "total_water_missing", "recipient_not_asked", "uncited_facts")


def has_soft_problems(p: dict) -> bool:
    """Problems that get one more try but are not a reason to withdraw the answer."""
    return any(p.get(k) for k in SOFT)


def has_problems(p: dict) -> bool:
    """Problems an answer is withdrawn for (the language is asked to be fixed, but is not one of them)."""
    return bool(p["unverified_numbers"] or p["unknown_citations"] or p["table_mismatches"]
                or p.get("productive_mislabel"))


_CYRILLIC = re.compile(r"[а-яіїєґ]", re.IGNORECASE)
_LATIN = re.compile(r"[a-z]", re.IGNORECASE)
_NOT_WORDS = re.compile(r"\[[^\]]*\]|\S+@\S+|https?://\S+|\b(?:F|RPT)-\d+\b")   # citations, e-mails, links, ids


def text_language(text: str) -> str | None:
    """uk / en when at least 70 % of the letters are of one script (names of places, sources, indices
    like LAI or e-mails in the other script do not decide it), None for a mixed text or one with too few
    letters to tell."""
    t = _NOT_WORDS.sub(" ", text or "")
    cyr, lat = len(_CYRILLIC.findall(t)), len(_LATIN.findall(t))
    if cyr + lat < 20:
        return None
    share = cyr / (cyr + lat)
    return "uk" if share >= 0.7 else "en" if share <= 0.3 else None


def wrong_language(answer: str, question: str) -> bool:
    asked, answered = text_language(question), text_language(answer)
    return bool(asked and answered and asked != answered)


_ALL = re.compile(r"\b(?:усі|усіх|всі|всіх|кожн\w*|all|every|each)\b", re.IGNORECASE)
COVERAGE = {"uk": "Перевірено документів: {m} з {n} за списком бюлетенів цього періоду; решту не перевірено.",
            "en": "Documents checked: {m} of {n} in the list of bulletins of this period; the rest were not checked."}


def coverage_note(question: str, answer: str, tool_calls: list[dict], lang: str) -> str:
    """The line "checked M of N" for a question about all documents, or "" when it is not needed."""
    if not _ALL.search(question or ""):
        return ""
    listed = set()
    for c in tool_calls:
        if c["name"] == "list_bulletins" and c["status"] == "ok":
            listed |= {b["doc_id"] for b in json.loads(c["result"]).get("bulletins", [])}
    cited = set(cited_doc_ids(answer)) & listed
    if not listed or len(cited) >= len(listed):
        return ""
    return COVERAGE[lang].format(m=len(cited), n=len(listed))


def conflict_notes(answer: str, tool_calls: list[dict], lang: str) -> list[str]:
    """The line about a conflict of versions of a rule found by search_bulletins (step 3), when the answer cites
    one of the versions and does not name the conflict with every version cited as [doc_id]. The code adds it,
    so it cannot be left out."""
    said, cited, notes = CONFLICT_SAID.search(answer or ""), set(cited_doc_ids(answer)), []
    for c in tool_calls:
        if c["name"] == "search_bulletins" and c["status"] == "ok":
            for conflict in json.loads(c["result"]).get("conflicts", []):
                versions = {v["doc_id"] for v in conflict["versions"]}
                line = conflict_line(conflict, lang)
                if cited & versions and not (said and versions <= cited) and line not in notes:
                    notes.append(line)
    return notes


def unsaved_facts(question: str, ctx, funcs: dict) -> dict[str, str]:
    """Facts the user told about themselves in this message that memory does not have yet (guards.facts_in)."""
    if "remember" not in funcs or getattr(ctx, "memory", None) is None:
        return {}
    saved = ctx.memory.facts(ctx.user)
    return {k: v for k, v in facts_in(question).items() if saved.get(k) != v}


def tool_args(raw: str) -> dict:
    """The arguments of a tool call as the model wrote them, for the stream (what the answer is about: the field,
    the metric, the period, the place); a broken JSON gives {}."""
    try:
        parsed = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


async def run_turn(llm, question: str, *, system: str, history: list[dict], specs: list[dict], funcs: dict, ctx,
                   confirm, limits: dict, max_tokens: int = 700, partial_max_tokens: int = 500,
                   partial_reserve: float = 20.0, session_sources: list[str] | None = None, on_event=None) -> dict:
    """One question of a session. history = the earlier user / assistant messages of the session.
    Returns the trace; trace["answer"] is the text for the user (never None)."""
    t0 = time.monotonic()

    async def emit(event: dict) -> None:
        if on_event is not None:
            r = on_event(event)
            if inspect.isawaitable(r):
                await r

    async def chat(messages_: list[dict], specs_: list[dict] | None, max_tokens_: int, kind: str) -> Reply:
        c0 = time.monotonic()
        reply = await llm.chat(messages_, specs_, max_tokens_)
        account(reply, kind, round((time.monotonic() - c0) * 1000))
        step = trace["steps"][-1]
        await emit({"type": "step", "n": len(trace["steps"]), "kind": kind, "ms": step["ms"],
                    "tokens_in": reply.tokens_in, "tokens_out": reply.tokens_out,
                    "tokens_cached": reply.tokens_cached, "usd": round(llm.usd(reply.tokens_in, reply.tokens_out), 6),
                    "tools": [c.name for c in reply.tool_calls]})
        return reply

    base_sources = [system, question, *(m["content"] for m in history if m["role"] == "user"), *(session_sources or [])]
    work = {**limits, "max_seconds": max(limits["max_seconds"] - partial_reserve, 0)}   # time for model + tools
    deadline = t0 + work["max_seconds"]
    messages = [{"role": "system", "content": system}, *history, {"role": "user", "content": question}]
    trace = {"question": question, "answer": None, "stop": "", "partial": False, "steps": [], "tool_calls": [],
             "tokens_in": 0, "tokens_out": 0, "tokens_cached": 0, "usd": 0.0, "seconds": 0.0, "checks": {}}

    def account(reply: Reply, kind: str, ms: int = 0) -> None:
        trace["steps"].append({"kind": kind, "content": reply.content, "model": reply.model or getattr(llm, "model", None),
                               "tool_calls": [{"name": c.name, "args": c.arguments} for c in reply.tool_calls],
                               "tokens_in": reply.tokens_in, "tokens_out": reply.tokens_out,
                               "tokens_cached": reply.tokens_cached, "ms": ms})
        trace["tokens_in"] += reply.tokens_in
        trace["tokens_cached"] += reply.tokens_cached
        trace["tokens_out"] += reply.tokens_out
        trace["usd"] += llm.usd(reply.tokens_in, reply.tokens_out)

    stop, nudged = None, False
    while stop is None:
        reason = check_limits(trace, work, time.monotonic() - t0)
        if reason:
            stop = reason
            break
        try:
            reply = await chat(messages, specs, max_tokens, "model")
        except LLMError as e:                          # the model is down: stop, do not crash
            stop = f"model_error: {e}"
            break
        messages.append(assistant_message(reply))
        if not reply.tool_calls:
            pending = {} if nudged else unsaved_facts(question, ctx, funcs)
            if pending:                                # the model writes to memory, the code only reminds it once
                nudged, trace["memory_nudge"] = True, pending
                facts = ", ".join(f"{k} = {v}" for k, v in pending.items())
                messages.append({"role": "user", "content": MEMORY_NOTE.format(facts=facts)})
                continue
            trace["answer"], stop = (reply.content or "").strip(), "answer"
            break
        for call in reply.tool_calls:
            if stop:                                   # every tool call id needs an answer in `messages`
                messages.append({"role": "tool", "tool_call_id": call.id, "content": f"NOT DONE: {stop}"})
                continue
            if len(trace["tool_calls"]) >= limits["max_tool_calls"]:
                messages.append({"role": "tool", "tool_call_id": call.id,
                                 "content": "NOT DONE: the limit of tool calls of this request is reached"})
                trace["tool_calls"].append({"name": call.name, "args": call.arguments, "status": "skipped",
                                            "result": "limit of tool calls", "attempts": [], "ms": 0,
                                            "step": len(trace["steps"])})
                continue
            ctx.cache["sources"] = base_sources + [c["result"] for c in trace["tool_calls"] if c["status"] == "ok"]
            await emit({"type": "tool_start", "name": call.name, "step": len(trace["steps"])})
            rec = await execute(call.name, call.arguments, funcs, ctx, confirm, deadline)
            rec["step"] = len(trace["steps"])
            trace["tool_calls"].append(rec)
            await emit({"type": "tool", "name": call.name, "step": rec["step"], "status": rec["status"],
                        "ms": rec.get("ms", 0), "transport": rec.get("transport", "local"),
                        "attempts": len(rec.get("attempts", [])), "args": tool_args(call.arguments),
                        **{k: rec[k] for k in ("guard", "injection", "approval", "stages") if k in rec}})
            messages.append({"role": "tool", "tool_call_id": call.id, "content": rec["result"]})
            if rec["status"] == "deadline":
                stop = f"max_seconds: the time ran out during {call.name}"

    lang = language(question)
    trace["stop"] = stop
    if stop.startswith("model_error"):
        trace["answer"] = MODEL_DOWN[lang]
    elif stop != "answer":
        if stop.startswith("max_seconds") and not any(c["status"] == "ok" for c in trace["tool_calls"]):
            trace["answer"] = TIMEOUT_TEXT[lang]
        else:
            note = {"role": "user", "content": PARTIAL_NOTE.format(reason=stop.split(":")[0])}
            try:
                reply = await chat(messages + [note], None, partial_max_tokens, "partial")
                trace["answer"], trace["partial"] = (reply.content or "").strip(), True
            except LLMError as e:
                trace["answer"], trace["model_error"] = MODEL_DOWN[lang], str(e)

    sources = base_sources + [c["result"] for c in trace["tool_calls"] if c["status"] == "ok"]
    if stop == "answer" or trace["partial"]:
        calls = trace["tool_calls"] + (ctx.cache.get("session_calls") or [])
        first = answer_problems(trace["answer"], sources, calls, question)
        trace["checks"]["first"] = first
        out_of_limits = check_limits(trace, limits, time.monotonic() - t0)
        if not has_problems(first) and has_soft_problems(first) and out_of_limits:
            # one more try only within the limits of the task: the answer stays, with the line of the limit
            trace["checks"]["retry_skipped"], trace["partial"] = out_of_limits, True
        elif has_problems(first) or has_soft_problems(first):
            problems = "; ".join(x for x in (
                first["unverified_numbers"] and "числа без джерела: " + ", ".join(first["unverified_numbers"]),
                first["unknown_citations"] and "посилання на документи, яких не повертав пошук: "
                + ", ".join(first["unknown_citations"]),
                first["table_mismatches"] and "числа з іншого рядка чи стовпця таблиці: "
                + "; ".join(first["table_mismatches"]),
                first["lost_qualifiers"] and "у джерелі ці числа сказано лише з уточненням, а у відповіді його немає: "
                + "; ".join(first["lost_qualifiers"]) + " — перенеси уточнення у відповідь",
                (first["total_water_missing"] or first["productive_mislabel"]) and TOTAL_WATER_HINT[lang],
                first["recipient_not_asked"] and ASK_RECIPIENT_HINT[lang],
                first.get("uncited_facts") and "факти з документів без посилання на джерело: "
                + ", ".join(first["uncited_facts"]) + " — після кожного твердження з документа постав його [doc_id]",
                first["wrong_language"] and "відповідь не мовою питання: відповідай "
                + ("англійською" if text_language(question) == "en" else "українською")) if x)
            note = {"role": "user", "content": RETRY_NOTE.format(problems=problems)}
            await emit({"type": "guard", "stage": "output", "action": "retry",
                        "problems": [k for k, v in first.items() if v]})
            try:
                reply = await chat(messages + [{"role": "assistant", "content": trace["answer"]}, note], None,
                                   max_tokens, "retry")
            except LLMError as e:                      # no second try: the first answer is judged as it is
                trace["model_error"] = str(e)
                reply = Reply(trace["answer"])
            second = answer_problems(reply.content or "", sources, calls, question)
            trace["checks"]["second"] = second
            trace["first_answer"] = trace["answer"]
            if has_problems(second):
                trace["answer"], trace["checks"]["withdrawn"] = WITHDRAWN[lang], True
                await emit({"type": "guard", "stage": "output", "action": "withdrawn",
                            "problems": [k for k, v in second.items() if v]})
            else:
                trace["answer"] = (reply.content or "").strip()
    if (stop == "answer" or trace["partial"]) and not trace["checks"].get("withdrawn"):
        # the final answer is checked again: a sentence it must have and code can write is added by code
        calls = trace["tool_calls"] + (ctx.cache.get("session_calls") or [])
        added = [line for missing, line in (
            (total_water_missing(question, trace["answer"], calls), TOTAL_WATER_LINE[lang]),
            (recipient_not_asked(trace["answer"], calls), ASK_RECIPIENT_LINE[lang])) if missing]
        if added:
            trace["completed_by_code"] = added
            await emit({"type": "guard", "stage": "output", "action": "completed_by_code"})
            trace["answer"] = "\n\n".join([trace["answer"], *added])
    if trace["partial"] and not trace["checks"].get("withdrawn"):
        limit = (trace["checks"].get("retry_skipped") or stop).split(":")[0]
        trace["answer"] = f"{trace['answer']}\n\n{PARTIAL_LINE[lang].format(limit=LIMIT_NAMES[lang].get(limit, limit))}"
    if not trace["checks"].get("withdrawn") and trace["answer"] not in (TIMEOUT_TEXT[lang], MODEL_DOWN[lang]):
        note = coverage_note(question, trace["answer"], trace["tool_calls"], lang)
        if note:
            trace["coverage"] = note
            trace["answer"] = f"{trace['answer']}\n\n{note}"
        notes = conflict_notes(trace["answer"], trace["tool_calls"], lang)
        if notes:
            trace["conflict_note"] = notes
            trace["answer"] = "\n\n".join([trace["answer"], *notes])
    trace["seconds"] = round(time.monotonic() - t0, 2)
    trace["usd"] = round(trace["usd"], 6)
    trace["messages"] = messages
    return trace
