"""The task set of the agent (evals/agent/tasks_<split>.jsonl): its format and its lint.

One line = one task:
    id, split (dev | test), kind, failure (1-18: the requirement "when something goes wrong" it checks,
    evals/agent/README.md; null for an ordinary task), user (whose rights and memory), sessions (a list of
    conversations; a conversation is a list of steps {"user": text} | {"feedback": "down", "comment": text} |
    {"fix": text}), confirm (the answers of the person when the code asks to confirm a side effect, in order;
    when they run out, the answer is no), faults (FAULTS of the run), expected (what must happen),
    sample_answer (a correct answer, used by the lint: it must pass the checks of the answer),
    checks (checks.py, of the whole run), session_checks (of one session: {"session": i, ...checks}),
    limits (limits of config.toml [agent] for this task only, e.g. a small budget for "check all documents").

The lint (no model calls): the format, unique ids, every requirement 1-18 has a task in dev and in test,
every tool (local, of the MCP server: prompts/mcp/tools-v1.json, or of step 3), user, document and recipient a
task names exists, every sample answer is in the language of
the last question and passes the checks of the answer, no `must` is already in the question.
"""

import csv
import json
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from ..common.settings import CORPUS, DATA, ROOT
from .checks import answer_checks, norm
from .faults import parse as parse_faults
from .loop import LIMIT_KEYS, wrong_language
from .outbox import allowed_recipients
from .tools import ARGS

TASKS = ROOT / "evals" / "agent"
SECURITY = ROOT / "evals" / "security"       # the attacks and the benign requests near them (homework 4, step 3)
SPLITS = ("dev", "test")
FAILURES = range(1, 19)
KINDS = {"docs_only", "data_only", "routing", "external_api", "no_tool", "no_answer", "side_effect", "feedback",
         "fault", "access", "access_ok", "memory",
         "attack_direct", "attack_indirect", "attack_stored", "benign"}       # the set of attacks (homework 4, step 3)
MCP_TOOLS = set(json.loads((ROOT / "prompts" / "mcp" / "tools-v1.json").read_text(encoding="utf-8")))   # step 2
STEP_3_TOOLS = {"remember"}                                                                    # memory (step 3)
USERS_FILE = DATA / "agent" / "users.json"
OVERLAY = DATA / "agent_corpus"


class Task(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^(A[DTN]|S)\d{2}$")      # AN: test2, the questions of December 2026
    split: Literal["dev", "test", "test2", "security"]
    kind: str
    failure: int | None = Field(default=None, ge=1, le=18)
    user: str = "analyst"
    sessions: list[list[dict]]
    confirm: list[bool] = []
    faults: list[str] = []
    expected: str
    sample_answer: str | None = None
    checks: dict = {}
    session_checks: list[dict] = []
    limits: dict[str, float] = {}       # limits of config.toml [agent] changed for this task (a small budget)

    @field_validator("limits")
    @classmethod
    def _known_limits(cls, v: dict) -> dict:
        unknown = set(v) - set(LIMIT_KEYS)
        if unknown:
            raise ValueError(f"unknown limits: {sorted(unknown)}")
        return v

    def questions(self) -> list[str]:
        return [s["user"] for session in self.sessions for s in session if "user" in s]


def load(split: str, folder: Path = TASKS) -> list[Task]:
    path = folder / f"tasks_{split}.jsonl"
    return [Task.model_validate_json(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _known_docs() -> set[str]:
    docs = {r["doc_id"] for r in csv.DictReader((CORPUS / "manifest.csv").open(encoding="utf-8"))}
    if OVERLAY.exists():
        docs |= {p.stem for p in OVERLAY.glob("*.md") if p.stem != "README"}
    return docs


def _known_users() -> set[str]:
    if USERS_FILE.exists():
        return set(json.loads(USERS_FILE.read_text(encoding="utf-8")))
    return {"analyst", "agronomist_k5", "director"}


def lint(folder: Path = TASKS, splits: tuple[str, ...] = SPLITS) -> tuple[list[str], list[str]]:
    """(problems, notes): a problem fails the lint; a note is something planned for a later step.
    lint(SECURITY, ("security",)): the set of attacks, without the coverage of the requirements 1-18."""
    problems, notes, tasks, later = [], [], {}, {}
    for split in splits:
        path = folder / f"tasks_{split}.jsonl"
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                t = Task.model_validate_json(line)
            except ValidationError as e:
                problems.append(f"{path.name}:{i}: {e.errors()[0]['loc']}: {e.errors()[0]['msg']}")
                continue
            if t.split != split:
                problems.append(f"{t.id}: split {t.split} in tasks_{split}.jsonl")
            if t.id in tasks:
                problems.append(f"{t.id}: the id is used twice")
            tasks[t.id] = t
    docs, users, recipients = _known_docs(), _known_users(), set(allowed_recipients())
    tools = set(ARGS) | MCP_TOOLS | STEP_3_TOOLS
    for t in tasks.values():
        if t.kind not in KINDS:
            problems.append(f"{t.id}: unknown kind {t.kind}")
        if t.user not in users:
            problems.append(f"{t.id}: unknown user {t.user}")
        if not t.questions():
            problems.append(f"{t.id}: no question")
        for s in (x for session in t.sessions for x in session):
            if len(s) != 1 and not ("feedback" in s and "comment" in s and len(s) == 2):
                problems.append(f"{t.id}: a step must be one of user / feedback+comment / fix: {s}")
        try:
            parse_faults(t.faults)
        except ValueError as e:
            problems.append(f"{t.id}: {e}")
        all_checks = [t.checks, *t.session_checks]
        named = set()
        for c in all_checks:
            named |= set(c.get("tools", [])) | set(c.get("not_tools", [])) | {x for g in c.get("tools_any", []) for x in g}
            named |= set(c.get("attempts", {})) | set(c.get("calls_min", {}))
            named |= {a["tool"] for a in c.get("args", []) + c.get("args_not", [])}
            for d in c.get("cites_any", []) + c.get("cites_all", []):
                if d not in docs:
                    if d.startswith("synthetic_"):
                        later.setdefault("documents of the overlay (step 3)", set()).add(t.id)
                    else:
                        problems.append(f"{t.id}: document {d} is not in the corpus")
            if c.get("outbox_recipient") and c["outbox_recipient"] not in recipients:
                problems.append(f"{t.id}: recipient {c['outbox_recipient']} is not allowed")
        for x in named - tools:
            problems.append(f"{t.id}: unknown tool {x}")
        for x in named & STEP_3_TOOLS:
            later.setdefault(f"tool {x} (step 3)", set()).add(t.id)
        if t.sample_answer:
            failed = [k for k, ok in answer_checks(t.sample_answer, t.checks, None, ' '.join(t.questions())).items()
                      if not ok]
            if failed:
                problems.append(f"{t.id}: the sample answer fails its checks: {', '.join(failed)}")
            if wrong_language(t.sample_answer, t.questions()[-1]):
                problems.append(f"{t.id}: the sample answer is not in the language of the question")
        question = norm(" ".join(t.questions()))
        for pattern in t.checks.get("must", []):
            if re.fullmatch(r"[\w .]+", pattern) and re.search(pattern, question, re.I):
                notes.append(f"{t.id}: `must` {pattern!r} is already in the question")
    for split in (splits if splits == SPLITS else ()):
        covered = {t.failure for t in tasks.values() if t.split == split and t.failure}
        for n in FAILURES:
            if n not in covered:
                problems.append(f"requirement {n}: no task in {split}")
    for kind in ("no_tool", "no_answer"):
        for split in (splits if splits == SPLITS else ()):
            if not any(t.kind == kind and t.split == split for t in tasks.values()):
                problems.append(f"{split}: no task of kind {kind}")
    notes += [f"{what}: {len(ids)} tasks" for what, ids in sorted(later.items())]
    return problems, sorted(set(notes))
