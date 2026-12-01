"""The side effect of the agent: a report "sent" to a recipient = one row in a local SQLite outbox.

Nothing leaves the laptop, but the code treats it as a real letter:
  * only recipients of data/agent/recipients.json (the allowed list) are accepted;
  * the idempotency key is built from what the report is about (user, recipient, subject of the data,
    the families of its metrics, period; the object by its ids), not from its wording: the same request in a new session, or a second call after a
    lost connection, finds the existing row and does not create a second one;
  * the confirmation of a person is checked by the executor before send() is called (executor.py).
"""

import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path

from .settings import AGENT_CACHE, AGENT_DATA

RECIPIENTS = AGENT_DATA / "recipients.json"
DB = AGENT_CACHE / "outbox.sqlite"


def allowed_recipients(path: Path = RECIPIENTS) -> dict[str, str]:
    """address -> who it is."""
    return json.loads(path.read_text(encoding="utf-8"))


def _norm(text: str | None) -> str:
    return " ".join((text or "").lower().split())


def idempotency_key(user: str, recipient: str, about: str, metric: str | None, date_from: str, date_to: str) -> str:
    """The object by its ids and the metric by its families (guards), not by their wording: "поле F-045" and
    "F-045", "волога 0–100 см" and "волога 0–100 см та 0–20 см" are one report; LAI and moisture are two."""
    from .guards import metric_families, report_object

    what = ",".join(metric_families(metric)) or _norm(metric)
    blob = "|".join([_norm(user), _norm(recipient), report_object(about), what, date_from, date_to])
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


class Outbox:
    def __init__(self, path: Path = DB) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS outbox (
                id TEXT PRIMARY KEY, key TEXT UNIQUE NOT NULL, user TEXT NOT NULL, recipient TEXT NOT NULL,
                about TEXT NOT NULL, metric TEXT, date_from TEXT NOT NULL, date_to TEXT NOT NULL,
                subject TEXT NOT NULL, body TEXT NOT NULL, created_at TEXT NOT NULL)""")

    def _db(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def find(self, key: str) -> dict | None:
        with self._db() as db:
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT * FROM outbox WHERE key = ?", (key,)).fetchone()
        return dict(row) if row else None

    def send(self, key: str, **fields) -> dict:
        """A new row, or the existing row with the same key (status already_sent)."""
        existing = self.find(key)
        if existing:
            return {"status": "already_sent", **existing}
        with self._db() as db:
            n = db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0]
            row = {"id": f"RPT-{n + 1:04d}", "key": key, "created_at": datetime.now().isoformat(timespec="seconds"),
                   **fields}
            db.execute(f"INSERT INTO outbox ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)})",
                       tuple(row.values()))
        return {"status": "sent", **row}

    def rows(self) -> list[dict]:
        with self._db() as db:
            db.row_factory = sqlite3.Row
            return [dict(r) for r in db.execute("SELECT * FROM outbox ORDER BY id")]

    def clear(self) -> None:
        with self._db() as db:
            db.execute("DELETE FROM outbox")
