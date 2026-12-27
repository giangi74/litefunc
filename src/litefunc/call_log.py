"""Log of the calls: outcome, duration, CPU, memory and messages, never the content of requests and responses."""

import sqlite3
import sys
import time
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path

from litefunc.executor import Outcome
from litefunc.i18n import t

SUMMARY = "id, function, version, start, duration_ms, status, error, cpu_ms, memory, project, deployment, deployment_version, test, schedule, attempt"
ADDED = {  # after the first release: older files do not have these columns
    "cpu_ms": "INTEGER",
    "memory": "INTEGER",
    "project": "TEXT",
    "deployment": "TEXT",
    "deployment_version": "TEXT",
    "test": "INTEGER NOT NULL DEFAULT 0",
    "schedule": "INTEGER",  # which of the times of the function started it, from 1; nothing for the other calls
    "attempt": "INTEGER NOT NULL DEFAULT 1",
}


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
        for column, kind in ADDED.items():
            if column not in existing:
                self.db.execute(f"ALTER TABLE calls ADD COLUMN {column} {kind}")

    def add(
        self, id: str, function: str, version: str, start: float, outcome: Outcome, *,
        project: str | None = None, deployment: str | None = None, deployment_version: str | None = None, test: bool = False,
        schedule: int | None = None, attempt: int = 1,
    ) -> None:  # fmt: skip
        try:
            self.db.execute(
                f"INSERT INTO calls ({SUMMARY}, log) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (id, function, version, start, outcome.duration_ms, outcome.status, outcome.error, outcome.cpu_ms,
                 outcome.memory, project, deployment, deployment_version, test, schedule, attempt, outcome.log),
            )
            self.db.execute("DELETE FROM calls WHERE start < ?", (time.time() - self.days * 86400,))
        except sqlite3.Error as e:  # the function has already run: the caller must get the response
            print(t("service.not_logged", id=id, reason=e), file=sys.stderr)

    def recent(
        self, function: str | None = None, limit: int = 100, *, project: str | None = None, deployment: str | None = None
    ) -> list[dict]:
        """Latest calls first, without their log. With a deployment, only the real calls and not the trials."""
        rows = self.db.execute(
            f"SELECT {SUMMARY} FROM calls WHERE (:function IS NULL OR function = :function)"
            " AND (:project IS NULL OR project = :project)"
            " AND (:deployment IS NULL OR (deployment = :deployment AND NOT test)) ORDER BY start DESC LIMIT :limit",
            {"function": function, "project": project, "deployment": deployment, "limit": limit},
        )
        return [dict(r) for r in rows]

    def all(self, function: str, project: str | None = None) -> Iterator[dict]:
        """Every call kept in the log, oldest first, with its messages. One at a time: together they may not fit in memory."""
        ids = self.db.execute(
            "SELECT id FROM calls WHERE function = :function AND (:project IS NULL OR project = :project) ORDER BY start",
            {"function": function, "project": project},
        ).fetchall()
        for (id,) in ids:
            if call := self.get(id):  # it may have expired in the meantime
                yield call

    def stats(self, project: str, deployments: set[str], names: set[str], edges: list[float], tests: bool) -> dict:
        """
        How the functions and the chains of a project are doing from the first edge on, in each of its deployments.
        With `tests`, also the trials of the given names, together and without a deployment. The timeline counts the
        calls from each edge to the next. Chains are not in the totals nor in the timeline: each of their steps is
        already a call.
        """
        durations, errors, last = defaultdict(list), defaultdict(int), {}
        timeline = [{"calls": 0, "errors": 0} for _ in edges]
        # shortcut: reads every call of the period, fine up to some 100,000; beyond that, let SQL group them
        rows = self.db.execute(
            "SELECT function, deployment, test, start, duration_ms, status FROM calls"
            " WHERE start >= ? AND project = ? AND (? OR NOT test) ORDER BY start",
            (edges[0], project, tests),
        )
        for name, deployment, test, start, duration, status in rows:
            if name not in names if test else deployment not in deployments:
                continue
            row = name, None if test else deployment
            durations[row].append(duration)
            errors[row] += status >= 400
            last[row] = start
            if not name.startswith("chains/"):
                column = timeline[bisect_right(edges, start) - 1]
                column["calls"] += 1
                column["errors"] += status >= 400

        found = [
            {
                "name": row[0],
                "deployment": row[1],
                "calls": len(times),
                "errors": errors[row],
                "typical": _percentile(sorted(times), 50),
                "slow": _percentile(sorted(times), 95),
                "last": last[row],
            }
            for row, times in sorted(durations.items(), key=lambda item: (-len(item[1]), item[0][0], item[0][1] or ""))
        ]
        functions = [f for f in found if not f["name"].startswith("chains/")]
        typical = _percentile(sorted(d for f in functions for d in durations[f["name"], f["deployment"]]), 50)
        return {
            "totals": {"calls": sum(f["calls"] for f in functions), "errors": sum(f["errors"] for f in functions), "typical": typical},
            "functions": functions,
            "chains": [f for f in found if f["name"].startswith("chains/")],
            "timeline": timeline,
        }

    def trials(self, deployment: str, version: str, since: float) -> dict[str, dict]:
        """The last trial of each function and chain in this version of a deployment."""
        rows = self.db.execute(  # with MAX, SQLite takes the other columns from the same row
            "SELECT function, MAX(start), status FROM calls"
            " WHERE deployment = ? AND deployment_version = ? AND test AND start >= ? GROUP BY function",
            (deployment, version, since),
        )
        return {name: {"start": start, "status": status} for name, start, status in rows}

    def get(self, id: str) -> dict | None:
        row = self.db.execute("SELECT * FROM calls WHERE id = ?", (id,)).fetchone()
        return dict(row) if row else None
