"""Every link of the Markdown files of the repository leads somewhere: a relative [text](path) or ![image](path)
points to an existing file, and a #anchor to a heading of that file (the anchors as GitHub makes them). The reports
moved between folders from homework to homework (REPORT.md -> reports/hwN.md); a broken link is caught here."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP = {".git", ".venv", "venv", ".cache", ".models", "data", "node_modules", ".pytest_cache"}
LINK = re.compile(r"!?\[(?:[^\]\[]|\[[^\]]*\])*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
FENCE = re.compile(r"^```.*?^```", re.S | re.M)


def markdown_files() -> list[Path]:
    return [p for p in ROOT.rglob("*.md") if not SKIP & set(p.relative_to(ROOT).parts)]


def slug(heading: str) -> str:
    """The anchor GitHub gives a heading: lower case, links and markup reduced to their text, punctuation dropped
    (letters of any alphabet, digits, `-` and `_` stay), spaces to `-`."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", heading.strip())
    text = re.sub(r"[^\w\- ]", "", text.lower())
    return text.replace(" ", "-")


def anchors(path: Path) -> set[str]:
    text = FENCE.sub("", path.read_text(encoding="utf-8"))
    seen: dict[str, int] = {}
    out = set()
    for line in text.splitlines():
        m = re.match(r"^#{1,6}\s+(.*?)\s*#*\s*$", line)
        if m:
            s = slug(m.group(1))
            out.add(s if s not in seen else f"{s}-{seen[s]}")
            seen[s] = seen.get(s, 0) + 1
    return out


def test_every_relative_link_of_the_markdown_files_exists():
    broken = []
    for md in markdown_files():
        text = FENCE.sub("", md.read_text(encoding="utf-8"))
        text = re.sub(r"`[^`\n]*`", "", text)                 # inline code is not a link
        for target in LINK.findall(text):
            if re.match(r"^(https?:|mailto:)", target):
                continue
            path, _, anchor = target.partition("#")
            file = (md.parent / path).resolve() if path else md
            if not file.exists():
                broken.append(f"{md.relative_to(ROOT)}: {target} (no such file)")
            elif anchor and file.suffix == ".md" and anchor not in anchors(file):
                broken.append(f"{md.relative_to(ROOT)}: {target} (no such heading)")
    assert not broken, "broken links:\n" + "\n".join(broken)
