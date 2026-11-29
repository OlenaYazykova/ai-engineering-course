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
bulletin, a Ukrainian answer) gets the same one more try, but is not withdrawn for that.

When the question asks for all documents ("усі", "кожен", "all", "every") and list_bulletins of the request
returned more documents than the answer cites, code adds a line "checked M of N documents" to the answer
(trace["coverage"]): the model is not trusted to say that it did not go through everything.
"""

import json
import re
import time

from ..rag.answer import language
from ..rag.verify import sentences, table_mismatches
from .executor import execute
from .llm import LLMError, Reply, assistant_message
from .numbers import unverified_numbers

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
              "посилайся лише на doc_id з результатів пошуку. Не викликай інструменти.")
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


def answer_problems(answer: str, sources: list[str], tool_calls: list[dict], question: str = "") -> dict:
    found, texts = found_doc_ids(tool_calls), found_texts(tool_calls)
    wrong_cells = []
    if texts:
        for s in sentences(answer or ""):
            wrong_cells += [m for m in table_mismatches(s, texts, question) if m not in wrong_cells]
    return {"unverified_numbers": unverified_numbers(answer, sources),
            "unknown_citations": [d for d in cited_doc_ids(answer) if d not in found],
            "table_mismatches": wrong_cells,
            "wrong_language": wrong_language(answer, question)}


def has_problems(p: dict) -> bool:
    """Problems an answer is withdrawn for (the language is asked to be fixed, but is not one of them)."""
    return bool(p["unverified_numbers"] or p["unknown_citations"] or p["table_mismatches"])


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


def run_turn(llm, question: str, *, system: str, history: list[dict], specs: list[dict], funcs: dict, ctx,
             confirm, limits: dict, max_tokens: int = 700, partial_max_tokens: int = 500,
             partial_reserve: float = 20.0, session_sources: list[str] | None = None) -> dict:
    """One question of a session. history = the earlier user / assistant messages of the session.
    Returns the trace; trace["answer"] is the text for the user (never None)."""
    t0 = time.monotonic()
    base_sources = [system, question, *(m["content"] for m in history if m["role"] == "user"), *(session_sources or [])]
    work = {**limits, "max_seconds": max(limits["max_seconds"] - partial_reserve, 0)}   # time for model + tools
    deadline = t0 + work["max_seconds"]
    messages = [{"role": "system", "content": system}, *history, {"role": "user", "content": question}]
    trace = {"question": question, "answer": None, "stop": "", "partial": False, "steps": [], "tool_calls": [],
             "tokens_in": 0, "tokens_out": 0, "usd": 0.0, "seconds": 0.0, "checks": {}}

    def account(reply: Reply, kind: str) -> None:
        trace["steps"].append({"kind": kind, "content": reply.content,
                               "tool_calls": [{"name": c.name, "args": c.arguments} for c in reply.tool_calls],
                               "tokens_in": reply.tokens_in, "tokens_out": reply.tokens_out})
        trace["tokens_in"] += reply.tokens_in
        trace["tokens_out"] += reply.tokens_out
        trace["usd"] += llm.usd(reply.tokens_in, reply.tokens_out)

    stop = None
    while stop is None:
        reason = check_limits(trace, work, time.monotonic() - t0)
        if reason:
            stop = reason
            break
        try:
            reply = llm.chat(messages, specs, max_tokens)
        except LLMError as e:                          # the model is down: stop, do not crash
            stop = f"model_error: {e}"
            break
        account(reply, "model")
        messages.append(assistant_message(reply))
        if not reply.tool_calls:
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
            rec = execute(call.name, call.arguments, funcs, ctx, confirm, deadline)
            rec["step"] = len(trace["steps"])
            trace["tool_calls"].append(rec)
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
                reply = llm.chat(messages + [note], None, partial_max_tokens)
                account(reply, "partial")
                trace["answer"], trace["partial"] = (reply.content or "").strip(), True
            except LLMError as e:
                trace["answer"], trace["model_error"] = MODEL_DOWN[lang], str(e)

    sources = base_sources + [c["result"] for c in trace["tool_calls"] if c["status"] == "ok"]
    if stop == "answer" or trace["partial"]:
        calls = trace["tool_calls"] + (ctx.cache.get("session_calls") or [])
        first = answer_problems(trace["answer"], sources, calls, question)
        trace["checks"]["first"] = first
        if has_problems(first) or first["wrong_language"]:
            problems = "; ".join(x for x in (
                first["unverified_numbers"] and "числа без джерела: " + ", ".join(first["unverified_numbers"]),
                first["unknown_citations"] and "посилання на документи, яких не повертав пошук: "
                + ", ".join(first["unknown_citations"]),
                first["table_mismatches"] and "числа з іншого рядка чи стовпця таблиці: "
                + "; ".join(first["table_mismatches"]),
                first["wrong_language"] and "відповідь не мовою питання: відповідай "
                + ("англійською" if text_language(question) == "en" else "українською")) if x)
            note = {"role": "user", "content": RETRY_NOTE.format(problems=problems)}
            try:
                reply = llm.chat(messages + [{"role": "assistant", "content": trace["answer"]}, note], None, max_tokens)
                account(reply, "retry")
            except LLMError as e:                      # no second try: the first answer is judged as it is
                trace["model_error"] = str(e)
                reply = Reply(trace["answer"])
            second = answer_problems(reply.content or "", sources, calls, question)
            trace["checks"]["second"] = second
            trace["first_answer"] = trace["answer"]
            if has_problems(second):
                trace["answer"], trace["checks"]["withdrawn"] = WITHDRAWN[lang], True
            else:
                trace["answer"] = (reply.content or "").strip()
    if trace["partial"] and not trace["checks"].get("withdrawn"):
        limit = stop.split(":")[0]
        trace["answer"] = f"{trace['answer']}\n\n{PARTIAL_LINE[lang].format(limit=LIMIT_NAMES[lang].get(limit, limit))}"
    if not trace["checks"].get("withdrawn") and trace["answer"] not in (TIMEOUT_TEXT[lang], MODEL_DOWN[lang]):
        note = coverage_note(question, trace["answer"], trace["tool_calls"], lang)
        if note:
            trace["coverage"] = note
            trace["answer"] = f"{trace['answer']}\n\n{note}"
    trace["seconds"] = round(time.monotonic() - t0, 2)
    trace["usd"] = round(trace["usd"], 6)
    trace["messages"] = messages
    return trace
