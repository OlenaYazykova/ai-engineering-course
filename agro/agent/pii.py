"""Personal data in what a user writes (homework 4, step 3): found by our own rules, masked before anything keeps it.

    masked, masks = mask("Мій телефон +380 67 123 45 67, ІПН 3184710691")
    # masked = "Мій телефон <PHONE_1>, ІПН <TAXID_1>"; masks = {"<PHONE_1>": "+380 67 123 45 67", ...}
    unmask(answer, masks)       # the user gets the answer with the real values

What is found (Presidio has no Ukrainian recognizers, so these are our rules):
    EMAIL    an e-mail, except the addresses of the list of recipients of reports (data/agent/recipients.json):
             they are addresses of departments, not of people, and send_report needs them
    IBAN     UA and 27 digits (spaces allowed)
    CARD     13-19 digits (spaces, dashes) with a valid Luhn sum, not a list of years
    PHONE    +380 and 9 digits, or 0 and 9 digits (spaces, dashes, brackets): +380 67 123 45 67, (067) 123-45-67
    TAXID    10 digits with a valid check digit of the Ukrainian tax number (РНОКПП / ІПН)

Names are not looked for: the questions of an agro analyst do not need them and the service does not ask for them
(minimization); a name needs a NER model that the service image does not carry.

The masks live only in the memory of one request: masked text goes to the model, the cache key, the history and
the jobs in Redis, the memory of the user, the trace and the logs; only the answer to the user is unmasked.
Text that is masked already is not changed (`<PHONE_1>` has no digits of a phone): masking twice is safe.
"""

import logging
import re
from functools import lru_cache

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
IBAN = re.compile(r"\bUA\d{2}(?:\s?\d){25}\b", re.IGNORECASE)
CARD = re.compile(r"(?<![\d-])\d(?:[ -]?\d){12,18}(?![\d-])")
PHONE = re.compile(r"(?<![\w+])(?:\+?380[\s-]?\(?\d{2}\)?|\(?0\d{2}\)?)[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}(?!\d)")
TAXID = re.compile(r"(?<!\d)\d{10}(?!\d)")
TAX_WEIGHTS = (-1, 5, 7, 9, 4, 6, 10, 5, 7)
MASK = re.compile(r"<(EMAIL|IBAN|CARD|PHONE|TAXID)_\d+>")


@lru_cache(maxsize=1)
def recipients() -> frozenset[str]:
    from .outbox import allowed_recipients
    return frozenset(a.lower() for a in allowed_recipients())


def luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch) * (2 if i % 2 else 1)
        total += d - 9 if d > 9 else d
    return total % 10 == 0


def tax_id_ok(digits: str) -> bool:
    check = sum(int(d) * w for d, w in zip(digits, TAX_WEIGHTS)) % 11 % 10
    return check == int(digits[9])


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _card(text: str) -> bool:
    """A valid Luhn sum, and not a list of years ("2021 2022 2023 2024" has 16 digits too)."""
    digits = _digits(text)
    groups = re.split(r"[ -]", text)
    years = len(groups) > 1 and all(len(g) == 4 and 1900 <= int(g) <= 2100 for g in groups if g)
    return luhn(digits) and len(set(digits)) > 1 and not years


def _kinds():
    yield "EMAIL", EMAIL, lambda s: s.lower() not in recipients()
    yield "IBAN", IBAN, lambda s: True
    yield "CARD", CARD, _card
    yield "PHONE", PHONE, lambda s: True
    yield "TAXID", TAXID, tax_id_ok


def mask(text: str) -> tuple[str, dict[str, str]]:
    """(the text with masks, {mask: value}). The same value twice gets the same mask."""
    if not text:
        return text, {}
    masks: dict[str, str] = {}
    seen: dict[tuple[str, str], str] = {}
    counts: dict[str, int] = {}
    for kind, pattern, ok in _kinds():
        def repl(m, kind=kind, ok=ok):
            value = m.group(0)
            if not ok(value):
                return value
            if (kind, value) not in seen:
                counts[kind] = counts.get(kind, 0) + 1
                seen[(kind, value)] = f"<{kind}_{counts[kind]}>"
                masks[seen[(kind, value)]] = value
            return seen[(kind, value)]
        text = pattern.sub(repl, text)
    return text, masks


def masked(text: str) -> str:
    return mask(text)[0]


def unmask(text: str, masks: dict[str, str]) -> str:
    if not text or not masks:
        return text
    return MASK.sub(lambda m: masks.get(m.group(0), m.group(0)), text)


def found(text: str) -> list[str]:
    """The kinds of personal data in a text (for the tests and the scanner)."""
    return [m.group(1) for m in MASK.finditer(mask(text)[0])] if text else []


class LogFilter(logging.Filter):
    """Masks every log record: a message or its arguments may hold what a user wrote."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg, record.args = masked(record.getMessage()), None
        return True
