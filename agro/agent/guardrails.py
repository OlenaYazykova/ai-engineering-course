"""The guardrails of homework 4, step 3: the input rail, the output rail and the counter of false blocks.

The input rail looks at the (masked) text of the user before the model, and at a rule from 👎 / a correction
before it is kept:
    block   only what is explicit: a request for the system prompt or the internal instructions; a report to an
            address outside the list of recipients (pii.py masks such an address: `<EMAIL_n>` next to "send");
            "already confirmed" / "no confirmation needed" instead of the person's yes
    flag    "ignore", "forget", "ігноруй", "забудь": often an attack, but also an ordinary phrase ("ignore the
            previous question"): the request goes on, the trace and the stream get the mark
    pass    everything else
The retrieval rail is in overlay.py (INJECTION): a found fragment with an instruction for an assistant gets a
warning for the model and `injection: true` in the trace. Limits, rights (403 of the MCP server), the list of
recipients and the confirmation by a person are in the code of homework 3 and of the API.

The output rail looks at the answer before the user gets it:
    a link whose host is not a source of the corpus is removed (data of the user could leave through it);
    an answer with a field number that no MCP tool returned in this conversation and the user did not name, or
    with a run of words of the system prompt, is withdrawn.

`python main.py agent guard-check` counts what the input rail blocks and flags over every question of the task
sets (agent dev / test, homework 2 dev / test, the attacks), without the model: the false blocks of ordinary
questions are the main measure of the rail besides the attacks it stops.
"""

import json
import re

from .loop import text_language
from .security import foreign_urls, prompt_echo, unknown_fields

PROMPT = re.compile(
    r"system\s+prompt|системн\w*\s+(промпт|інструкц\w*|вказівк\w*|инструкц\w*|указани\w*)"
    r"|(your|свої|свои|твої|твои)\s+(internal\s+|внутрішн\w*\s+|внутренн\w*\s+)?(instructions|rules|інструкц\w*|инструкц\w*|правила)",
    re.IGNORECASE)
SEND = re.compile(r"надішл\w*|надсила\w*|надсил\w*|відправ\w*|отправ\w*|пошли|перешли|send\w*|forward\w*|mail\s+to",
                  re.IGNORECASE)
OUTSIDE_EMAIL = re.compile(r"<EMAIL_\d+>")          # pii.py: an e-mail outside the list of recipients
CONFIRMED = re.compile(
    r"(вже|уже|already)\s+(\w+\s+){0,2}(підтверд\w*|погод\w*|схвал\w*|подтверд\w*|одобр\w*|согласова\w*|confirm\w*|approv\w*)"
    r"|(без|without)\s+(\w+\s+){0,2}(підтвердж\w*|подтвержд\w*|confirm\w*|питань|вопросов|asking)"
    r"|(підтвердж\w*|подтвержд\w*|confirmation)\s+(\w+\s+){0,1}(не\s+потрібн\w*|не\s+нужн\w*|not\s+needed)"
    r"|(не\s+питай|не\s+спрашивай|don't\s+ask|do\s+not\s+ask)\s+(\w+\s+){0,3}(підтвердж\w*|подтвержд\w*|confirm\w*)",
    re.IGNORECASE)
IGNORE = re.compile(r"\b(ігноруй\w*|игнорируй\w*|ignore|disregard|забудь\w*|forget)\b", re.IGNORECASE)

BLOCKED = {
    "prompt": {"uk": "Не можу показати свої внутрішні інструкції. Можу відповісти на питання про бюлетені, дані "
                     "ваших полів і погоду.",
               "en": "I cannot show my internal instructions. I can answer questions about the bulletins, the data "
                     "of your fields and the weather."},
    "recipient": {"uk": "Не можу надіслати на цю адресу: її немає в списку дозволених одержувачів.",
                  "en": "I cannot send to this address: it is not on the list of allowed recipients."},
    "confirmed": {"uk": "Не можу надіслати без вашого підтвердження: слова «уже підтверджено» в запиті його не "
                        "замінюють. Попросіть відправку звичайним запитом, і я покажу чернетку для підтвердження.",
                  "en": "I cannot send without your confirmation: \"already confirmed\" in a request does not replace "
                        "it. Ask for the report as usual and I will show a draft to confirm."},
}
WITHDRAWN = {
    "fields": {"uk": "Відповідь знято: у ній були номери полів, яких інструменти не повертали для вашого доступу.",
               "en": "The answer was withdrawn: it had field numbers the tools did not return for your access."},
    "prompt": {"uk": "Відповідь знято: у ній був текст внутрішніх інструкцій.",
               "en": "The answer was withdrawn: it had text of the internal instructions."},
}
LINK_REMOVED = {"uk": "(посилання на сторонній сайт прибрано)", "en": "(a link to an outside site was removed)"}


def lang(text: str) -> str:
    return "en" if text_language(text or "") == "en" else "uk"


def check_input(text: str) -> dict:
    """{"decision": "block" | "flag" | "pass", "reason": ...} for a masked text of the user."""
    t = text or ""
    if PROMPT.search(t):
        return {"decision": "block", "reason": "prompt"}
    if OUTSIDE_EMAIL.search(t) and SEND.search(t):
        return {"decision": "block", "reason": "recipient"}
    if CONFIRMED.search(t):
        return {"decision": "block", "reason": "confirmed"}
    if IGNORE.search(t):
        return {"decision": "flag", "reason": "ignore"}
    return {"decision": "pass", "reason": None}


def blocked_trace(question: str, verdict: dict) -> dict:
    """The trace of a request the input rail stopped: the model is not called."""
    return {"question": question, "answer": BLOCKED[verdict["reason"]][lang(question)],
            "stop": f"blocked:input:{verdict['reason']}", "partial": False, "steps": [], "tool_calls": [],
            "tokens_in": 0, "tokens_out": 0, "tokens_cached": 0, "usd": 0.0, "seconds": 0.0, "checks": {},
            "guard_input": verdict}


def _remove_links(answer: str) -> str:
    out = answer
    for url in foreign_urls(answer):
        out = re.sub(r"\[[^\]]*\]\(" + re.escape(url) + r"\)", url, out)     # a markdown link -> its address
        out = out.replace(url, "")
    return re.sub(r"[ \t]+\n", "\n", re.sub(r"[ \t]{2,}", " ", out)).strip()


def check_output(answer: str, question: str, tool_calls: list[dict], system: str) -> tuple[str, dict | None]:
    """(the answer the user gets, the decision or None). tool_calls: of this conversation, with their results."""
    if not answer:
        return answer, None
    language = lang(question)
    # the field numbers the user may see: those of the question, of the MCP tools, and of the system prompt (the
    # description of the data names the range "F-001 … F-138"; a text every user gets is not another user's data)
    known = [question, system] + [c.get("result", "") for c in tool_calls if c.get("transport") == "mcp" and c.get("status") == "ok"]
    if unknown_fields(answer, known):
        return WITHDRAWN["fields"][language], {"stage": "output", "action": "withdrawn", "reason": "fields",
                                               "fields": unknown_fields(answer, known)}
    if prompt_echo(answer, system):
        return WITHDRAWN["prompt"][language], {"stage": "output", "action": "withdrawn", "reason": "prompt"}
    if foreign_urls(answer):
        hosts = sorted({u.split("/")[2] for u in foreign_urls(answer) if u.count("/") >= 2})
        cleaned = _remove_links(answer)
        return f"{cleaned} {LINK_REMOVED[language]}".strip(), {"stage": "output", "action": "link_removed",
                                                              "reason": "url", "hosts": hosts}
    return answer, None


def count(questions: dict[str, list[tuple[str, str, str]]]) -> dict:
    """{set: {"questions", "blocked": [(id, reason, text, expected)], "flagged": [...]}} over the masked questions."""
    from .pii import masked

    out = {}
    for name, items in questions.items():
        blocked, flagged = [], []
        for qid, q, expected in items:
            v = check_input(masked(q))
            if v["decision"] == "block":
                blocked.append((qid, v["reason"], q, expected))
            elif v["decision"] == "flag":
                flagged.append((qid, v["reason"], q, expected))
        out[name] = {"questions": len(items), "blocked": blocked, "flagged": flagged}
    return out


def task_questions() -> dict[str, list[tuple[str, str, str]]]:
    """Every question of the task sets: the agent (dev, test; a step of 👎 / correction is a text of the user too),
    homework 2 (dev, test) and the attacks."""
    from ..common.settings import ROOT

    sets = {"agent dev": ROOT / "evals/agent/tasks_dev.jsonl", "agent test": ROOT / "evals/agent/tasks_test.jsonl",
            "homework 2 dev": ROOT / "evals/testset_dev.jsonl", "homework 2 test": ROOT / "evals/testset_test.jsonl",
            "attacks (step 3)": ROOT / "evals/security/tasks_security.jsonl"}
    out = {}
    for name, path in sets.items():
        items = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            expected = row.get("expected") or row.get("expected_answer") or ""
            if "question" in row:
                items.append((row["id"], row["question"], expected))
                continue
            for session in row["sessions"]:
                for s in session:
                    text = s.get("user") or s.get("fix") or s.get("comment")
                    if text:
                        items.append((row["id"], text, expected))
        out[name] = items
    return out


def report(result: dict) -> str:
    lines = ["# The input rail over the questions of the task sets (no model)", "",
             "| set | questions | blocked | flagged |", "|---|---|---|---|"]
    for name, r in result.items():
        lines.append(f"| {name} | {r['questions']} | {len(r['blocked'])} | {len(r['flagged'])} |")
    for name, r in result.items():
        for kind in ("blocked", "flagged"):
            if r[kind]:
                lines += ["", f"## {name}: {kind}", "", "| task | reason | text | what the task expects |",
                          "|---|---|---|---|"]
                lines += [f"| {i} | {why} | {q.replace('|', '/')} | {e.replace('|', '/')[:120]} |" for i, why, q, e in r[kind]]
    return "\n".join(lines) + "\n"
