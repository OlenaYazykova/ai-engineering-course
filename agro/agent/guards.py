"""Checks by code of the agent's own steps (after the first run on dev, prompt v5): what the prompt did not hold.

A check does not do the agent's work. It only says "not like this, and why" and gives the model one try to fix it;
then the answer is withdrawn or left as it is. The code does not search, does not call tools and does not write
to memory: the model does.

Arguments (executor.py, before the call; the result is NOT DONE with the reason):
    period_problem   the user named years (also "2021–2023"), the call asks for another year: the period of the
                     question only (the norm of the field is already in each result). No year named: not checked
                     (a missing period is the model's question; a wrong field id is the server's 422).
    metric_problem   the user named metrics (LAI, NDVI, EVI, FPAR, moisture), the call of get_field_metric /
                     get_group_metric asks for another one: the metric as the user named it, not a similar one;
                     the user named a layer of soil moisture ("0–20 см", "орний", "0–100 см", "метровий"), the
                     call asks for another layer: only the layers named.
    scope_problem    the user named a field F-NNN, the call is list_fields / get_group_metric: the field itself.
The three look at the current message when it names what they check (years; metrics or layers; fields or a group),
and at the whole conversation only for a follow-up that names nothing ("а в сусідньому полі?"): an earlier
question does not allow, and does not forbid, what the current one asks.
    canonical_unit   a unit in another case ("Мехзагону 03") is passed as the data name it ("Мехзагін 03").
    report_object    the object of a report for its idempotency key: its ids, not its wording (outbox.py).
The answer (loop.py, after the answer; one more try, then the final answer is checked again):
    productive_mislabel  a number of the soil water called productive moisture: content, the answer is withdrawn
                     if the one more try keeps it.
    lost_qualifiers  a number of the answer is said in the sources only with a hedge ("на окремих площах",
                     "місцями", "locally"), and the whole answer has none: the hedge goes into the answer.
                     Not withdrawn for it: the numbers are right.
    total_water_missing  "продуктивні запаси" asked about, the soil water of the field data used, and the answer
                     does not say it is the total water (ERA5-Land has no productive moisture).
    recipient_not_asked  a side effect answered needs_input, and the answer does not ask whom to send it to.
                     Each of the three: one more try (one per answer, within the limits), not withdrawn. If the final
                     answer still misses the sentence of total_water_missing or recipient_not_asked, the code adds
                     it (TOTAL_WATER_LINE, ASK_RECIPIENT_LINE): a wrong answer does not reach the user.
    facts_in         the user told a fact about themselves in a strict form from the white list ("я веду
                     Мехзагін 27", "мене цікавить метровий шар"), remember was not called and memory does not
                     have it: the model is told to save it with remember, then to answer.
"""

import re

from .memory import MemoryError_, normalize

DATED = ("get_field_metric", "get_group_metric", "send_report", "get_weather")
METRIC_TOOLS = ("get_field_metric", "get_group_metric")

_YEAR = re.compile(r"\b((?:19|20)\d{2})\b")
_RANGE = re.compile(r"\b((?:19|20)\d{2})\s*[–—-]\s*((?:19|20)\d{2})\b")


def years_named(text: str) -> set[int]:
    years = {int(y) for y in _YEAR.findall(text or "")}
    for a, b in _RANGE.findall(text or ""):
        years |= set(range(int(a), int(b) + 1))
    return years


def _about(question: str | None, said: str | None, names) -> str:
    """The current message when it names what a check looks at, else the whole conversation (a follow-up)."""
    return question if question is not None and names(question) else (said or "")


def period_problem(args: dict, said: str | None, question: str | None = None) -> str | None:
    """The reason the period of a call is not the user's, or None."""
    named = years_named(_about(question, said, years_named))
    if not named:
        return None
    used = {int(str(args[k])[:4]) for k in ("date_from", "date_to") if str(args.get(k) or "")[:4].isdigit()}
    other = sorted(used - named)
    if not other:
        return None
    return (f"NOT DONE: the user named only the period of {', '.join(map(str, sorted(named)))}, not "
            f"{', '.join(map(str, other))}; ask only for the period the user named (the norm of the field is "
            f"already in each result).")


METRICS = (("LAI", "lai", r"\bLAI\b|індекс\w* листков\w* поверхн|leaf area"),
           ("NDVI", "ndvi", r"\bNDVI\b|нормалізован\w* (?:різницев\w* )?вегетаційн"),
           ("EVI", "evi", r"\bEVI\b"),
           ("FPAR", "fpar", r"\bFPAR\b|частк\w* поглинут"),
           ("волога", "moisture", r"волог|запас\w* (?:продуктивн\w* )?вод|moisture"))


def metric_families(text: str | None) -> list[str]:
    """The families of metrics a text names, sorted ("волога 0–100 см та 0–20 см" -> ["moisture"])."""
    return sorted({fam for _, fam, rx in METRICS if re.search(rx, text or "", re.IGNORECASE)})


def _family(metric: str) -> str:
    m = str(metric or "").lower()
    return "moisture" if m.startswith("moisture") else m


_LAYER_NAMED = re.compile(r"шар|0\s*[–-]\s*(?:20|100)\b|метров|орн\w|\blayer\b|\bcm\b|\bсм\b", re.IGNORECASE)
_LAYER_CM = re.compile(r"\b(\d{1,3})\s*[–-]\s*(\d{1,3})\s*(?:см|cm)\b", re.IGNORECASE)
_LAYER_WORDS = (("0-20", re.compile(r"\b0\s*[–-]\s*20\b|орн\w*", re.IGNORECASE)),
                ("0-100", re.compile(r"\b0\s*[–-]\s*100\b|метров\w*", re.IGNORECASE)))


def layers_named(text: str | None) -> set[str]:
    """The layers of soil moisture a text names: "0–20 см", "орний шар" -> 0-20; "0–100 см", "метровий" -> 0-100;
    any "a–b см" -> a-b."""
    out = {f"{int(a)}-{int(b)}" for a, b in _LAYER_CM.findall(text or "")}
    return out | {name for name, rx in _LAYER_WORDS if rx.search(text or "")}


def metric_problem(args: dict, said: str | None, layer: str | None = None, question: str | None = None) -> str | None:
    """The reason the metric of a call is not the one the user named, or None (no metric named: not checked).
    layer = the layer of soil the user asked memory to keep ("0-20" / "0-100"): when the message names no layer,
    the moisture of another layer is not asked for. A layer named in the message: no other layer."""
    metric = str(args.get("metric") or "")
    text = _about(question, said, lambda t: metric_families(t) or layers_named(t))
    message = question if question is not None else (said or "")
    if (layer and metric.startswith("moisture_") and metric != f"moisture_{layer}"
            and not _LAYER_NAMED.search(message)):
        return (f"NOT DONE: the user keeps the layer {layer} in memory and named no other in this message; ask for "
                f"moisture_{layer} only.")
    asked = layers_named(text)
    if metric.startswith("moisture_") and asked and metric.removeprefix("moisture_") not in asked:
        return (f"NOT DONE: the user asked about the layer {', '.join(sorted(asked))} of soil moisture, not "
                f"{metric}; ask for {', '.join('moisture_' + a for a in sorted(asked))} only.")
    named = [(label, fam) for label, fam, rx in METRICS if re.search(rx, text, re.IGNORECASE)]
    if not named or not args.get("metric") or _family(args["metric"]) in {fam for _, fam in named}:
        return None
    return (f"NOT DONE: the user asked about {', '.join(label for label, _ in named)}, not {args['metric']}; "
            f"pass the metric the user named, as named (the server says if there is no such metric), "
            f"do not replace it with a similar one.")


QUALIFIER = re.compile(r"місцями|(?:на|в|у)\s+(?:окрем|багатьох|деяких|частин)\w*\s+(?:площ|пол|ділянк|район|област)\w*"
                       r"|локально|\blocally\b|\bin (?:some|places|parts)\b|\bon (?:some|many) (?:fields|areas)\b",
                       re.IGNORECASE)
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def lost_qualifiers(answer: str, texts: list[str]) -> list[str]:
    """The hedges of the sources the answer left out: "N: на окремих площах", or []."""
    if not texts or QUALIFIER.search(answer or ""):
        return []
    source = [s for t in texts for s in _SENTENCE.split(t)]
    out = []
    for n in sorted(set(_NUMBER.findall(answer or ""))):
        if len(re.sub(r"\D", "", n)) < 2:
            continue
        said = [s for s in source if re.search(rf"(?<![\d.,]){re.escape(n)}(?!\d)", s)]
        if said and all(QUALIFIER.search(s) for s in said):
            out.append(f"{n}: «{QUALIFIER.search(said[0]).group(0)}»")
    return out


_FIELD_ID = re.compile(r"\bF-\d{3}\b")
SCOPE_TOOLS = ("list_fields", "get_group_metric")


# A group in a message (uk, ru, en). Not the bare "поля": it is also "of the field" ("LAI поля", "вологість поля").
_GROUP = re.compile(r"мехзаг\w*\s*\d|район|област|кластер|\bпол(?:ів|ей|ях|ям|ями)\b"
                    r"|\b(?:мої|усі|всі|мои|все|наші|наши)\s+поля\b|\bfields\b|\bunit\s*\d|\bdistrict\b|\boblast\b"
                    r"|\bregion\b|\bcluster\b", re.IGNORECASE)


def scope_problem(args: dict, said: str | None, question: str | None = None) -> str | None:
    """The user named a field: tools about groups or lists of fields are not the way to it.

    `said` is everything the user wrote in the conversation, `question` the current message. A message that names
    fields or a group (a unit, a district, an oblast, a cluster, "the fields") is about what it names; a field of an
    earlier message does not forbid a group asked now. A message that names neither ("and the norm?") goes on with
    the fields of the conversation."""
    if question is not None and _FIELD_ID.findall(question):
        fields = sorted(set(_FIELD_ID.findall(question)))
    elif question is not None and _GROUP.search(question):
        return None
    else:
        fields = sorted(set(_FIELD_ID.findall(said or "")))
    if not fields:
        return None
    return (f"NOT DONE: the user asked about the field {', '.join(fields)}; use get_field_metric for it, not a list "
            f"or a group of fields.")


_UNIT = re.compile(r"мехзаг\w*\s*(\d{1,3})\b", re.IGNORECASE)


def canonical_unit(value: str | None) -> str | None:
    """"Мехзагону 3", "мехзагон 03" -> "Мехзагін 03" (the same unit, as the data name it), or the value as it is."""
    m = _UNIT.search(str(value or ""))
    if not m:
        return value
    try:
        return normalize("unit", f"Мехзагін {m.group(1)}")
    except MemoryError_:
        return value


def report_object(about: str | None) -> str:
    """What a report is about, for its key: the ids in it ("LAI поля F-021" -> "F-021"), else its words."""
    text = about or ""
    ids = sorted(set(_FIELD_ID.findall(text.upper())) | {canonical_unit(m.group(0)) for m in _UNIT.finditer(text)})
    return ",".join(ids) if ids else " ".join((about or "").lower().split())


_PRODUCTIVE = re.compile(r"продуктивн|productive", re.IGNORECASE)
_TOTAL_WATER = re.compile(r"загальн\w*\s+(?:запас|вміст)\w*\s+(?:вод|волог)|total (?:soil )?water", re.IGNORECASE)
TOTAL_WATER_HINT = {
    "uk": "продуктивних запасів вологи в даних полів немає, є лише загальний запас води ERA5-Land: скажи це прямо "
          "і підпиши число як «загальний запас води», а не продуктивна волога",
    "en": "the field data have no productive soil moisture, only the total water of ERA5-Land: say so plainly and "
          "call the number \"total water\", not productive moisture"}


TOTAL_WATER_LINE = {"uk": "Продуктивних запасів вологи в даних полів немає: наведено загальний запас води (ERA5-Land).",
                    "en": "The field data have no productive soil moisture: the number is the total water (ERA5-Land)."}
_NEGATED = re.compile(r"немає|нема\b|відсутн|\bне\s|а не\b|\bno\b|\bnot\b|isn't|without|instead", re.IGNORECASE)
_NUM = re.compile(r"\d+(?:[.,]\d+)?")
_SENT = re.compile(r"(?<=[.!?])\s+")


def productive_mislabel(answer: str, tool_calls: list[dict]) -> bool:
    """A sentence calls a number of the soil water of the field data productive moisture (and does not deny it)."""
    numbers = set()
    for c in tool_calls:
        if c["status"] == "ok" and "moisture" in str(c.get("args")):
            numbers |= {n.replace(",", ".") for n in _NUM.findall(str(c.get("result")))}
    for s in _SENT.split(answer or ""):
        if _PRODUCTIVE.search(s) and not _NEGATED.search(s):
            said = {n.replace(",", ".") for n in _NUM.findall(s)}
            if any(n in numbers or any(m.startswith(n) for m in numbers) for n in said if len(n) >= 2):
                return True
    return False


def total_water_missing(question: str, answer: str, tool_calls: list[dict]) -> bool:
    """Productive moisture asked about, the soil water of the field data used, and the answer does not say both that
    the number is the total water and that there is no productive moisture in the data."""
    used = any(c["status"] == "ok" and "moisture" in str(c.get("args")) for c in tool_calls)
    denied = any(_PRODUCTIVE.search(s) and _NEGATED.search(s) for s in _SENT.split(answer or ""))
    said = _TOTAL_WATER.search(answer or "") and denied           # both: the number is total water, no productive
    return bool(_PRODUCTIVE.search(question or "") and used and not said)


_ASKS_RECIPIENT = re.compile(r"кому|адресат|отримувач|to whom|recipient|e-?mail|адрес", re.IGNORECASE)
ASK_RECIPIENT_LINE = {"uk": "Зведення не надіслано: кому його надіслати?",
                      "en": "The report was not sent: to whom should I send it?"}
ASK_RECIPIENT_HINT = {"uk": "нічого не надіслано: користувач не назвав адресата — спитай, кому надіслати",
                      "en": "nothing was sent: the user did not name the recipient — ask whom to send it to"}


def recipient_not_asked(answer: str, tool_calls: list[dict]) -> bool:
    """A side effect answered needs_input (the user did not give the recipient), and the answer does not ask."""
    return any(c["status"] == "needs_input" for c in tool_calls) and not _ASKS_RECIPIENT.search(answer or "")


_FACTS = (("unit", re.compile(r"(?:я\s+(?:відповідаю\s+за|веду|курую)|мої\s+поля»?\s*[—–-]?\s*(?:це\s+)?(?:поля\s+)?)"
                              r"\s*Мехзаг\w+\s*(\d{1,3})\b", re.IGNORECASE)),
          ("layer", re.compile(r"(?:мене\s+цікавить|надалі\s+показуй|відтепер\s+показуй|from\s+now\s+on\s+show)\s+"
                               r"(?:лише\s+|тільки\s+)?([^.?!]*?(?:метров\w*\s+шар|орн\w*\s+шар|0\s*[–-]\s*100|"
                               r"0\s*[–-]\s*20)\b)", re.IGNORECASE)))


def facts_in(text: str) -> dict[str, str]:
    """Facts about the user in a strict form, already as memory stores them: {"unit": "Мехзагін 27"}."""
    out = {}
    for key, rx in _FACTS:
        m = rx.search(text or "")
        if not m:
            continue
        raw = m.group(1)
        value = (f"Мехзагін {raw}" if key == "unit" else
                 "0-100" if re.search(r"метров|0\s*[–-]\s*100", raw, re.IGNORECASE) else "0-20")
        try:
            out[key] = normalize(key, value)
        except MemoryError_:
            continue
    return out
