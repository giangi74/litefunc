"""Log of the calls: outcome, duration, CPU, memory and messages, never the content of requests and responses."""

import sqlite3
import sys
import time
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path

from openlambda.executor import Outcome
from openlambda.i18n import t

SUMMARY = "id, function, version, start, duration_ms, status, error, cpu_ms, memory"


def _percentile(durations: list[int], percent: int) -> int | None:
    """The duration that `percent` calls out of 100 do not exceed. The durations are sorted."""
    return durations[-(-len(durations) * percent // 100) - 1] if durations else None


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
        existing = {column["name"] for column in self.db.execute("PRAGMA table_info(calls)")}
        for column in ("cpu_ms", "memory"):  # added later: older files do not have them
            if column not in existing:
                self.db.execute(f"ALTER TABLE calls ADD COLUMN {column} INTEGER")

    def add(self, id: str, function: str, version: str, start: float, outcome: Outcome) -> None:
        try:
            self.db.execute(
                "INSERT INTO calls (id, function, version, start, duration_ms, status, error, log, cpu_ms, memory)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (id, function, version, start, outcome.duration_ms, outcome.status, outcome.error, outcome.log,
                 outcome.cpu_ms, outcome.memory),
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

    def all(self, function: str) -> Iterator[dict]:
        """Every call kept in the log, oldest first, with its messages. One at a time: together they may not fit in memory."""
        for (id,) in self.db.execute("SELECT id FROM calls WHERE function = ? ORDER BY start", (function,)).fetchall():
            if call := self.get(id):  # it may have expired in the meantime
                yield call

    def stats(self, names: set[str], edges: list[float], tests: bool) -> dict:
        """
        How the given functions and chains are doing from the first edge on; the timeline counts the calls from each
        edge to the next. Chains are not in the totals nor in the timeline: each of their steps is already a call.
        """
        durations, errors, last = defaultdict(list), defaultdict(int), {}
        timeline = [{"calls": 0, "errors": 0} for _ in edges]
        # shortcut: reads every call of the period, fine up to some 100,000; beyond that, let SQL group them
        rows = self.db.execute(
            "SELECT function, start, duration_ms, status FROM calls WHERE start >= ? AND (? OR version != 'draft') ORDER BY start",
            (edges[0], tests),
        )
        for name, start, duration, status in rows:
            if name not in names:
                continue
            durations[name].append(duration)
            errors[name] += status >= 400
            last[name] = start
            if not name.startswith("chains/"):
                column = timeline[bisect_right(edges, start) - 1]
                column["calls"] += 1
                column["errors"] += status >= 400

        found = [
            {
                "name": name,
                "calls": len(times),
                "errors": errors[name],
                "typical": _percentile(sorted(times), 50),
                "slow": _percentile(sorted(times), 95),
                "last": last[name],
            }
            for name, times in sorted(durations.items(), key=lambda item: (-len(item[1]), item[0]))
        ]
        functions = [f for f in found if not f["name"].startswith("chains/")]
        typical = _percentile(sorted(d for f in functions for d in durations[f["name"]]), 50)
        return {
            "totals": {"calls": sum(f["calls"] for f in functions), "errors": sum(f["errors"] for f in functions), "typical": typical},
            "functions": functions,
            "chains": [f for f in found if f["name"].startswith("chains/")],
            "timeline": timeline,
        }

    def get(self, id: str) -> dict | None:
        row = self.db.execute("SELECT * FROM calls WHERE id = ?", (id,)).fetchone()
        return dict(row) if row else None
