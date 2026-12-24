"""Log of the calls: outcome, duration and messages, never the content of requests and responses."""

import sqlite3
import sys
import time
from pathlib import Path

from openlambda.executor import Outcome
from openlambda.i18n import t

SUMMARY = "id, function, version, start, duration_ms, status, error"


class CallLog:
    def __init__(self, file: Path, days: int = 30):
        self.days = days
        file.parent.mkdir(parents=True, exist_ok=True)
        # default journal: WAL is not reliable on Docker shared folders
        self.db = sqlite3.connect(file, check_same_thread=False, autocommit=True)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS calls (
                id TEXT PRIMARY KEY, function TEXT, version TEXT, start REAL,
                duration_ms INTEGER, status INTEGER, error TEXT, log TEXT
            );
            CREATE INDEX IF NOT EXISTS calls_start ON calls (start);
        """)

    def add(self, id: str, function: str, version: str, start: float, outcome: Outcome) -> None:
        try:
            self.db.execute(
                "INSERT INTO calls VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (id, function, version, start, outcome.duration_ms, outcome.status, outcome.error, outcome.log),
            )
            self.db.execute("DELETE FROM calls WHERE start < ?", (time.time() - self.days * 86400,))
        except sqlite3.Error as e:  # the function has already run: the caller must get the response
            print(t("service.not_logged", id=id, reason=e), file=sys.stderr)

    def recent(self, function: str | None = None, limit: int = 100) -> list[dict]:
        """Latest calls first, without their log."""
        rows = self.db.execute(
            f"SELECT {SUMMARY} FROM calls WHERE ? IS NULL OR function = ? ORDER BY start DESC LIMIT ?",
            (function, function, limit),
        )
        return [dict(r) for r in rows]

    def all(self, function: str) -> list[dict]:
        """Every call kept in the log, oldest first, with its messages."""
        return [dict(r) for r in self.db.execute("SELECT * FROM calls WHERE function = ? ORDER BY start", (function,))]

    def get(self, id: str) -> dict | None:
        row = self.db.execute("SELECT * FROM calls WHERE id = ?", (id,)).fetchone()
        return dict(row) if row else None
