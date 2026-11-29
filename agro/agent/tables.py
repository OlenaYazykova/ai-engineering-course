"""Column names for the pieces of a table that the chunks of homework 2 cut off.

When the chunker of homework 2 splits a long table, every next piece repeats only the first line of the
table and the separator `|---|`; the rows with the names of the columns ("Area (x 1000 ha) | Yield (t/ha)
| Production (x 1000 t)", "Avg 5yrs | 2023 | 2024 | %24/5yrs ...") stay in the first piece. A model that
gets such a piece has to guess which column is the area and which the production (for example,
the area of maize taken for its production). search_bulletins of the agent puts these rows back from the
full text of the document (data/corpus/text/<doc_id>.md). The index, the chunks and the evals of
homework 2 do not change.
"""

import re
from functools import lru_cache
from pathlib import Path

from ..common.settings import CORPUS

_SEPARATOR = re.compile(r"^\|(\s*:?-{3,}:?\s*\|)+\s*$")
_NUMBER = re.compile(r"^[+\-–]?\s?\d[\d\s]*(?:[.,]\d+)?\s*%?$")
_YEAR = re.compile(r"^(19|20)\d\d$")


def _cells(row: str) -> list[str]:
    return [c.strip().strip("*").strip() for c in row.strip().strip("|").split("|")]


def number_cells(row: str) -> int:
    return sum(1 for c in _cells(row) if c and _NUMBER.match(c) and not _YEAR.match(c))


def is_header_row(row: str) -> bool:
    """A row of a table with names of columns, not values: at least two cells with text and no cell that
    is a number other than a year. A row with one text cell is a label of a group of rows
    ("Господарства усіх категорій"), not names of columns."""
    if not row.lstrip().startswith("|") or _SEPARATOR.match(row.strip()):
        return False
    cells = [c for c in _cells(row) if c]
    return len(cells) >= 2 and not any(_NUMBER.match(c) and not _YEAR.match(c) for c in cells)


@lru_cache(maxsize=64)
def _document(doc_id: str, text_dir: str) -> list[str]:
    path = Path(text_dir) / f"{doc_id}.md"
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def _header_rows(doc: list[str], title: str, first_row: str) -> list[str]:
    """The name rows after `title` + separator of the table of the document that has `first_row`."""
    for i, line in enumerate(doc[:-1]):
        if line.strip() != title or not _SEPARATOR.match(doc[i + 1].strip()):
            continue
        j, names = i + 2, []
        while j < len(doc) and is_header_row(doc[j]):
            names.append(doc[j])
            j += 1
        rows = set()
        while j < len(doc) and doc[j].lstrip().startswith("|"):
            rows.add(doc[j].strip())
            j += 1
        if names and first_row in rows:
            return names
    return []


def restore_headers(text: str, doc_id: str, text_dir: Path | None = None) -> str:
    """`text` with the name rows of every cut-off table piece put back after its separator. Only tables of
    numbers (the first row after the separator has 3 or more numbers: areas, yields, contents): the rows of
    the tables of weather hazards hold dates and places, and their pieces keep their names in the first line."""
    lines = text.split("\n")
    doc = None
    out, i = [], 0
    while i < len(lines):
        out.append(lines[i])
        if (i + 2 < len(lines) and lines[i].lstrip().startswith("|") and _SEPARATOR.match(lines[i + 1].strip())
                and lines[i + 2].lstrip().startswith("|") and number_cells(lines[i + 2]) >= 3):
            if doc is None:
                doc = _document(doc_id, str(text_dir or CORPUS / "text"))
            out.append(lines[i + 1])
            out += _header_rows(doc, lines[i].strip(), lines[i + 2].strip())
            i += 2
            continue
        i += 1
    return "\n".join(out)
