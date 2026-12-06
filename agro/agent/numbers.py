"""Numbers of an answer that no tool returned and nobody gave the model (lesson 11, unverified_numbers).

The agent must not compute or remember numbers: every number of the answer comes from a tool result,
the question or the system prompt. A rounded number counts as found: "3.84" for 3.841, "287" for
286.8, "35 %" for 35.5 (within half a unit of its last digit). Not checked: integers below 10 (counts,
"3 дні"), numbers inside [...] (citations of documents), names like F-021 or RPT-0001 and dates written as "30.11" when a tool
returned 2026-11-30. Numbers inside the keys of a tool result count as returned: the layer 28–100 cm of
"soil_moisture_28_100".
"""

import re

from ..rag.verify import extract_numbers

SMALL = 10
_BRACKETS = re.compile(r"\[[^\]]*\]")
_IDS = re.compile(r"\b(?:F|RPT)-\d+\b")              # field numbers, report ids: names, not measurements
_ISO_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_KEY_NUMBER = re.compile(r"(?<=[A-Za-z0-9]_)\d+(?=_|\b)")   # soil_moisture_28_100 -> 28, 100


def _values(raw_values: set[str]) -> list[tuple[float, int]]:
    out = []
    for v in raw_values:
        try:
            out.append((float(v), len(v.split(".")[1]) if "." in v else 0))
        except ValueError:
            pass
    return out


def known_values(sources: list[str]) -> set[float]:
    known = set()
    for s in sources:
        for n in extract_numbers(s):
            for v, _ in _values(n.values | {x for p in n.parts for x in p}):
                known.add(v)
        for y, m, d in _ISO_DATE.findall(s):             # 2026-11-30 -> 30.11 and 30.11.2026
            known |= {float(f"{int(d)}.{m}"), float(f"{int(d)}.{int(m)}"), float(int(d)), float(int(m))}
        known |= {float(x) for x in _KEY_NUMBER.findall(s)}
    return known


def unverified_numbers(answer: str, sources: list[str]) -> list[str]:
    """The numbers of `answer` (in order, no duplicates) that are not in any of `sources`."""
    known = known_values(sources)
    out = []
    for n in extract_numbers(_IDS.sub(" ", _BRACKETS.sub(" ", answer or ""))):
        readings = _values(n.values)
        if not readings or n.raw in out:
            continue
        if all(d == 0 and v < SMALL for v, d in readings):
            continue
        if not any(abs(v - k) <= 0.5 * 10 ** -d + 1e-9 for v, d in readings for k in known):
            out.append(n.raw)
    return out


def _years(v: float, d: int) -> bool:
    return d == 0 and 1900 <= v <= 2100


def numbers_found_only_in(answer: str, texts: list[str], others: list[str]) -> list[str]:
    """The numbers of `answer` that are in `texts` (the found fragments of the bulletins) and in none of `others`
    (the question, the system prompt, the results of the other tools): facts of the bulletins. Not counted: integers
    below 10, years, numbers inside [...], names like F-021."""
    found, other = known_values(texts), known_values(others)
    near = lambda v, d, pool: any(abs(v - k) <= 0.5 * 10 ** -d + 1e-9 for k in pool)
    out = []
    for n in extract_numbers(_IDS.sub(" ", _BRACKETS.sub(" ", answer or ""))):
        readings = [(v, d) for v, d in _values(n.values) if not (d == 0 and v < SMALL) and not _years(v, d)]
        if not readings or n.raw in out:
            continue
        if any(near(v, d, found) for v, d in readings) and not any(near(v, d, other) for v, d in readings):
            out.append(n.raw)
    return out
