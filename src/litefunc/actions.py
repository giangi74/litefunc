"""
Log of the actions: which token changed what, never values, secrets or content of files. A line for each action, in a
file for each month. The console and the terminal add them; nothing deletes them but time.
"""

import fcntl
import json
import os
import re
import sys
import time
from collections.abc import Iterable
from contextlib import suppress
from pathlib import Path

from litefunc.i18n import t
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


def add(
    data: Path, action: str, status: int, *, token: Token | None = None, project: str | None = None,
    target: str | None = None, detail: str | None = None,
) -> None:  # fmt: skip
    """Never raises OSError: what has been done stays done, even if it cannot be written down."""
    folder, now = data / "actions", time.gmtime(time.time())
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(folder / f"{time.strftime('%Y-%m', now)}.jsonl", "ab", opener=lambda path, flags: os.open(path, flags, 0o600)) as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            first = not os.fstat(f.fileno()).st_size
            row = {
                "time": time.time(),  # taken with the file locked: in it the rows are in order
                "token": token and token.id,
                "name": token and token.name,
                "action": action,
                "project": project and project[:300],  # they can be whatever a request asked for
                "target": target and target[:300],
                "detail": detail and detail[:1000],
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
    return row if fine and all(v is None or isinstance(v, str) for v in texts) else None


def _rows(data: Path) -> tuple[list[dict], int]:
    """Every row of the log, the latest first, and how many lines make no sense."""
    try:
        files = [f for f in (data / "actions").iterdir() if re.fullmatch(_MONTH, f.name)]  # glob says nothing if it cannot read
    except FileNotFoundError:
        return [], 0
    rows, damaged = [], 0
    for file in sorted(files, reverse=True):
        try:
            content = file.read_bytes()
        except FileNotFoundError:  # it has just become too old
            continue
        # what follows the last newline is being written
        for line in filter(bytes.strip, reversed(content.split(b"\n")[:-1])):
            if row := _parse(line):
                rows.append(row)
            else:
                damaged += 1
    rows.sort(key=lambda row: row["time"], reverse=True)  # `before` needs it, also if the clock has gone back
    return rows, damaged


def read(
    data: Path, *, kind: str | None = None, project: str | None = None, token: str | None = None,
    minor: bool = False, before: float | None = None,
) -> dict:  # fmt: skip
    """A page of rows, and what the filters can choose from: the whole log. OSError if it cannot be read."""
    # shortcut: reads every month each time, fine up to some 100,000 rows; beyond that, an index
    rows, damaged = _rows(data)
    tokens = {}
    for row in rows:  # the latest first: a token keeps its latest name
        tokens.setdefault(row["token"] or TERMINAL, row["name"])
    found = [
        row
        for row in rows
        if (kind is None or row["action"].split(".")[0] == kind)
        and (project is None or row["project"] == project)
        and (token is None or (row["token"] or TERMINAL) == token)
        # a refused attempt is always shown: 403 without a detail, as a trial has its call even if the function answers 403
        and (minor or row["action"] not in MINOR or row["status"] == 403 and row["detail"] is None)
        and (before is None or row["time"] < before)
    ]
    return {
        "actions": found[:PAGE],
        "more": len(found) > PAGE,
        "damaged": damaged,
        "projects": sorted({row["project"] for row in rows if row["project"] is not None}),
        "tokens": [{"id": id, "name": name} for id, name in tokens.items()],
    }


def few(names: Iterable[str]) -> str:
    """The first five, and how many the others are."""
    names = list(names)
    return ", ".join(names[:5] + ([f"+{len(names) - 5}"] if len(names) > 5 else []))


def described(token: Token) -> str:
    """A new token in the log: never its secret."""
    granted = "; ".join(f"{scope}: {', '.join(permissions)}" for scope, permissions in token.permissions.items())
    return f"{token.name} ({token.id}): {'management' if token.type == 'management' else granted}"
