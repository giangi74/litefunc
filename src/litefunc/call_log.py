"""Log of the calls: outcome, duration, CPU, memory and messages, never the content of requests and responses."""

import sqlite3
import sys
import threading
import time
from bisect import bisect_right
from collections import defaultdict, deque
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
    "ended": "REAL",  # when the outcome became final; empty for an attempt that another one followed, and for older rows
}


def _percentile(durations: list[int], percent: int) -> int | None:
    """The duration that `percent` calls out of 100 do not exceed. The durations are sorted."""
    return durations[-(-len(durations) * percent // 100) - 1] if durations else None


def _numbers(*values: object) -> None:
    """SQLite keeps any text in a column of numbers: in a damaged log it must not pass for one."""
    if not all(isinstance(value, int | float) for value in values):
        raise sqlite3.DataError("a number of the log is not a number")


class CallLog:
    def __init__(self, file: Path, days: int = 30):
        self.days = days
        # rows of scheduled starts that the file has refused: until the next start, each one is the last outcome there is
        # shortcut: in memory, and only the latest; save them if they must outlive the process
        self.waiting: deque[tuple] = deque(maxlen=1000)
        self.refused_at = 0.0  # when a row was last refused. shortcut: in memory, save it if restarts must remember it
        file.parent.mkdir(parents=True, exist_ok=True)
        # unix-excl: one lock for writing, kept until the end. The default turns one for reading into it, which some NFS servers refuse
        self.address = f"{file.absolute().as_uri()}?vfs=unix-excl"
        self.opening = threading.Lock()
        self._open(timeout=5)
        self.writing = threading.Lock()  # how many rows have changed belongs to the connection: two threads would mix them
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
        self.db.executescript("""
            CREATE INDEX IF NOT EXISTS calls_ended ON calls (ended);
            CREATE INDEX IF NOT EXISTS calls_errors ON calls (start) WHERE status >= 400;
            CREATE INDEX IF NOT EXISTS calls_schedule ON calls (project, deployment, function, schedule, start) WHERE schedule IS NOT NULL;
        """)

    def _open(self, timeout: float) -> None:
        # default journal: WAL is not reliable on Docker shared folders
        # no cache: two threads that ask the same question would share its statement, and mix their values and their rows
        self.db = sqlite3.connect(self.address, timeout=timeout, uri=True, check_same_thread=False, autocommit=True, cached_statements=0)
        self.db.row_factory = sqlite3.Row

    def _execute(self, sql: str, values: tuple | dict = ()) -> sqlite3.Cursor:
        """If the disk gives an error, opens the file again and retries once: on NFS a lock that is lost comes back only this way."""
        db = self.db
        try:
            return db.execute(sql, values)
        except (sqlite3.OperationalError, sqlite3.ProgrammingError) as e:
            # ProgrammingError: closed by another thread, or by an earlier attempt that could not open the file
            if isinstance(e, sqlite3.OperationalError) and not getattr(e, "sqlite_errorname", "").startswith("SQLITE_IOERR"):
                raise
        with self.opening:
            if self.db is db:
                db.close()  # before opening: SQLite keeps the lost lock as long as one connection is open
                self._open(timeout=0)  # if another copy has the file, the calls must not wait for it
        return self.db.execute(sql, values)

    def add(
        self, id: str, function: str, version: str, start: float, outcome: Outcome, *,
        project: str | None = None, deployment: str | None = None, deployment_version: str | None = None, test: bool = False,
        schedule: int | None = None, attempt: int = 1, final: bool = True,
    ) -> None:  # fmt: skip
        """If the file refuses the row, that of a scheduled start waits for `retry`. The others are lost."""
        row = (id, function, version, start, outcome.duration_ms, outcome.status, outcome.error, outcome.cpu_ms,
               outcome.memory, project, deployment, deployment_version, test, schedule, attempt, outcome.log,
               time.time() if final else None)  # fmt: skip
        # behind those that already wait, without an attempt: on a locked file, each one stops the service for seconds
        written = (schedule is None or not self.waiting) and self._insert(row)
        if schedule is not None and not written:
            self.waiting.append(row)

    def retry(self) -> None:
        """Writes the rows that wait, oldest first, as long as the file takes them."""
        while self.waiting and self._insert(self.waiting[0]):
            self.waiting.popleft()

    def _insert(self, row: tuple) -> bool:
        """Whether the row is in the file, even if it was there already."""
        written = False
        try:
            with self.writing:
                # DO UPDATE changes nothing in a row that is already there, but counts it, unlike DO NOTHING
                inserted = self._execute(
                    f"INSERT INTO calls ({SUMMARY}, log, ended) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                    " ON CONFLICT (id) DO UPDATE SET id = id",
                    row,
                )
                written = inserted.rowcount == 1
                if not written:  # a reading in another thread can clear the error of the connection before Python sees it
                    raise sqlite3.OperationalError("the row was not written")
                self._execute("DELETE FROM calls WHERE start < ?", (time.time() - self.days * 86400,))
        except sqlite3.Error as e:  # the function has already run: the caller must get the response
            if not written:
                self.refused_at = time.time()
            print(t("service.not_logged", id=row[0], reason=e), file=sys.stderr)
        return written

    def older(self, days: int) -> int:
        """How many calls would go by keeping only these days."""
        return self._ask("SELECT count(*) FROM calls WHERE start < ?", (time.time() - days * 86400,)).fetchone()[0]

    def keep(self, days: int) -> None:
        """Changes for how many days the calls stay. With fewer, the older ones go at once, and whoever writes meanwhile waits."""
        if days < self.days:
            limit = time.time() - days * 86400
            with self.writing:
                self._execute("DELETE FROM calls WHERE start < ?", (limit,))
            if self._ask("SELECT count(*) FROM calls WHERE start < ?", (limit,)).fetchone()[0]:  # the error was cleared: see `_insert`
                raise sqlite3.OperationalError("the rows were not deleted")
            self._compact()
        self.days = days

    def _compact(self) -> None:
        """Gives back to the disk the room of the deleted rows. If it cannot, that room is used for the next ones."""
        for _ in range(10):
            try:
                with self.writing:
                    self._execute("VACUUM")
                if not self._ask("PRAGMA freelist_count", ()).fetchone()[0]:
                    return
                reason = "SQL statements in progress"
            except sqlite3.Error as e:
                reason = str(e)
                if "in progress" not in reason:
                    break
            time.sleep(0.3)  # someone is reading the log on this connection: a page of the console, or an export
        print(t("service.not_compacted", reason=reason), file=sys.stderr)

    def _ask(self, question: str, values: tuple) -> sqlite3.Cursor:
        """For the monitoring, where a file that does not answer must not look like one without rows."""
        rows = self._execute(question, values)
        if rows.description is None:  # the error was there, but another thread has cleared it: see `_insert`
            raise sqlite3.OperationalError("the log did not answer")
        return rows

    def recent(
        self, function: str | None = None, limit: int = 100, *, project: str | None = None, deployment: str | None = None, errors: bool = False
    ) -> list[dict]:
        """
        Latest calls first, without their log. With a deployment, only the real calls and not the trials. With `errors`,
        only the outcomes from 400 on: they may be few and old, and have their own index.
        """
        failed = "status >= 400 AND" if errors else ""  # as in the index, or SQLite does not use it
        rows = self._execute(
            f"SELECT {SUMMARY} FROM calls WHERE {failed} (:function IS NULL OR function = :function)"
            " AND (:project IS NULL OR project = :project)"
            " AND (:deployment IS NULL OR (deployment = :deployment AND NOT test)) ORDER BY start DESC LIMIT :limit",
            {"function": function, "project": project, "deployment": deployment, "limit": limit},
        )
        return [dict(r) for r in rows]

    def all(self, function: str, project: str | None = None) -> Iterator[dict]:
        """Every call kept in the log, oldest first, with its messages. One at a time: together they may not fit in memory."""
        ids = self._execute(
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
        rows = self._execute(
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
        rows = self._execute(  # with MAX, SQLite takes the other columns from the same row
            "SELECT function, MAX(start), status FROM calls"
            " WHERE deployment = ? AND deployment_version = ? AND test AND start >= ? GROUP BY function",
            (deployment, version, since),
        )
        return {name: {"start": start, "status": status} for name, start, status in rows}

    def finished(self, since: float) -> dict[tuple[str, str], dict]:
        """
        The real calls that ended from `since` on, however long ago they began, for each function and chain of each
        deployment. Without the scheduled starts, and only the outcome of the last attempt.
        """
        outcomes = defaultdict(list)
        rows = self._ask(
            "SELECT deployment, function, status, duration_ms FROM calls WHERE ended >= ? AND NOT test AND schedule IS NULL", (since,)
        )
        for deployment, name, status, duration in rows:
            _numbers(status, duration)
            outcomes[deployment, name].append((status, duration))
        return {
            key: {
                "calls": len(found),
                "failed": sum(status >= 500 for status, _ in found),
                "rejected": sum(400 <= status < 500 for status, _ in found),
                "slow_ms": _percentile(sorted(duration for _, duration in found), 95),
            }
            for key, found in outcomes.items()
        }

    def last_start(self, project: str, deployment: str, function: str, number: int) -> tuple[float, int] | None:
        """Beginning and status of the latest to begin, among the finished starts of one of the times of a function."""
        row = self._ask(
            "SELECT start, status FROM calls WHERE project = ? AND deployment = ? AND function = ? AND schedule = ?"
            " AND ended IS NOT NULL AND NOT test ORDER BY start DESC LIMIT 1",
            (project, deployment, function, number),
        ).fetchone()
        if row:
            _numbers(*row)
        return tuple(row) if row else None

    def get(self, id: str) -> dict | None:
        row = self._execute("SELECT * FROM calls WHERE id = ?", (id,)).fetchone()
        return dict(row) if row else None
