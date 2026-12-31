"""
Log of the actions: which token changed what, never values, secrets or content of files. A line for each action, in a
file for each month. The console and the terminal add them; nothing deletes them but time.
"""

import errno
import fcntl
import heapq
import json
import os
import re
import sys
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import BinaryIO

from litefunc.i18n import t
from litefunc.projects import list_projects
from litefunc.tokens import Token

# saves and trials: they touch only drafts, saved chains and tests, so they are shown only on request
MINOR = frozenset({
    "function.save", "function.upload", "function.move_files", "function.delete_files", "function.settings",
    "function.save_test", "function.delete_test", "function.load", "function.stash", "function.delete_stash",
    "function.run", "chain.save", "chain.save_test", "chain.delete_test", "chain.run", "deployment.run",
})  # fmt: skip
TERMINAL = "terminal"  # what stands for the token, in the filters, when there is none
PAGE = 100
_MONTH = r"\d{4}-\d{2}\.jsonl"
# of a token, or a good part of it. It always has a capital or a digit there: a common name that contains "lf_" does not
_SECRET = r"lf_(?=[a-z_-]{0,19}[A-Z0-9])[A-Za-z0-9_-]{20,}"
_WAIT = 2  # seconds: who is writing may be stuck, and an action does not wait for ever
_line = threading.Lock()


@contextmanager
def _turn() -> Iterator[None]:
    """One thread at a time, in line: trying `_lock` again and again, on a slow disk some would never find it free."""
    if not _line.acquire(timeout=_WAIT):
        raise BlockingIOError(errno.EAGAIN, os.strerror(errno.EAGAIN))
    try:
        yield
    finally:
        _line.release()


def _lock(file: BinaryIO) -> None:
    """Waits for the other programs. BlockingIOError if it takes too long."""
    end = time.monotonic() + _WAIT
    while True:
        try:
            return fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if time.monotonic() > end:
                raise
            time.sleep(0.01)
        except OSError:  # some network disks have no locks: only a command of the terminal could write at the same time
            return


def _cut(text: str | None, most: int) -> str | None:
    """What a request asked for can be anything: also the secret of a token, put in the address by mistake."""
    return text and re.sub(_SECRET, "?", text)[:most]


def add(
    data: Path, action: str, status: int, *, token: Token | None = None, project: str | None = None,
    target: str | None = None, detail: str | None = None,
) -> None:  # fmt: skip
    """Never raises OSError: what has been done stays done, even if it cannot be written down."""
    folder, now = data / "actions", time.gmtime(time.time())
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        file = folder / f"{time.strftime('%Y-%m', now)}.jsonl"
        with _turn(), open(file, "ab", opener=lambda path, flags: os.open(path, flags, 0o600)) as f:
            _lock(f)
            first = not os.fstat(f.fileno()).st_size
            row = {
                "time": time.time(),  # taken with the file locked: in it the rows are in order
                "token": token and token.id,
                "name": token and token.name,
                "action": action,
                "project": _cut(project, 300),
                "target": _cut(target, 300),
                "detail": _cut(detail, 1000),
                "status": status,
            }
            # the first newline closes a line that a full disk, or a sudden end, has cut
            f.write(b"\n" + json.dumps(row, ensure_ascii=False).encode(errors="replace") + b"\n")
    except OSError as e:
        with suppress(OSError):  # nobody may be reading the messages either
            print(t("service.action_not_logged", action=action, reason=e.strerror or e), file=sys.stderr)
        return
    if first:  # a new month: a year is kept besides it
        with suppress(OSError):
            for file in folder.iterdir():
                if re.fullmatch(_MONTH, file.name) and file.stem < f"{now.tm_year - 1}-{now.tm_mon:02}":
                    file.unlink()


def _parse(line: bytes) -> dict | None:
    """The row of a line, or nothing if it makes no sense."""
    try:
        row = json.loads(line)
        json.dumps(row, ensure_ascii=False, allow_nan=False).encode()  # neither NaN nor half a character can be answered
        texts = [row[key] for key in ("token", "name", "project", "target", "detail")]
        fine = type(row["time"]) in (int, float) and type(row["status"]) is int and isinstance(row["action"], str)
    except (ValueError, TypeError, KeyError, RecursionError):
        return None
    if not fine or not all(v is None or isinstance(v, str) for v in texts):
        return None
    # groups were called metagroups in the first rows
    return row | {"action": re.sub(r"^metagroup\.(\w+)$", r"variables.\1_group", row["action"])}


def _rows(data: Path) -> Iterator[dict | None]:
    """Every row of the log, one at a time and in the order of the files. Nothing in place of a line that makes no sense."""
    try:
        files = [f for f in (data / "actions").iterdir() if re.fullmatch(_MONTH, f.name)]  # glob says nothing if it cannot read
    except FileNotFoundError:
        return
    for file in sorted(files):
        with suppress(FileNotFoundError), file.open("rb") as f:  # it has just become too old
            for line in f:
                if not line.endswith(b"\n"):  # it is being written
                    break
                if line.strip():
                    yield _parse(line)


def read(
    data: Path, *, kind: str | None = None, project: str | None = None, token: str | None = None,
    minor: bool = False, before: float | None = None,
) -> dict:  # fmt: skip
    """A page of rows, the latest first, and what the filters can choose from: the whole log. OSError if it cannot be read."""
    # shortcut: reads every month each time, fine up to some 100,000 rows; beyond that, an index
    latest, tokens, damaged = [], {}, 0  # only the rows of the page stay in memory: a stolen token can write as many as it likes
    projects = set(list_projects(data))
    for number, row in enumerate(_rows(data)):
        if row is None:
            damaged += 1
            continue
        entry = row["time"], number, row  # with the same time, the last one written comes first
        id = row["token"] or TERMINAL
        tokens[id] = max(tokens.get(id, entry), entry)  # a token has its latest name
        refused = row["status"] == 403
        if row["project"] is not None and not refused:  # the name in a refused attempt can be an invention
            projects.add(row["project"])
        if (
            (kind is None or row["action"].split(".")[0] == kind)
            and (project is None or row["project"] == project)
            and (token is None or id == token)
            # a refused attempt is always shown: 403 without a detail, as a trial has its call even if the function answers 403
            and (minor or row["action"] not in MINOR or refused and row["detail"] is None)
            and (before is None or row["time"] < before)
        ):
            heapq.heappush(latest, entry)
            if len(latest) > PAGE + 1:  # one more says that there are others
                heapq.heappop(latest)
    return {
        "actions": [row for _, _, row in sorted(latest, reverse=True)[:PAGE]],
        "more": len(latest) > PAGE,
        "damaged": damaged,
        "projects": sorted(projects),
        "tokens": [{"id": row["token"] or TERMINAL, "name": row["name"]} for _, _, row in sorted(tokens.values(), reverse=True)],
    }


def few(names: Iterable[str]) -> str:
    """The first five, and how many the others are."""
    names = list(names)
    return ", ".join(names[:5] + ([f"+{len(names) - 5}"] if len(names) > 5 else []))


def described(token: Token) -> str:
    """A new token in the log: never its secret."""
    granted = "; ".join(f"{scope}: {', '.join(permissions)}" for scope, permissions in token.permissions.items())
    return f"{token.name} ({token.id}): {'management' if token.type == 'management' else granted}"
