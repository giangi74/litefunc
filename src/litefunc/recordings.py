"""
Debug of a function in a deployment: for a while, the engine leaves a file with the request and the response of each call.
The console turns it on and off, and reads the files. A call has the same id here and in the log.
"""

import codecs
import json
import os
import re
import shutil
import sys
import time
import uuid
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass
from pathlib import Path

from litefunc.deployments import Release, _folder, _replace, active_release
from litefunc.executor import FunctionRequest, Outcome
from litefunc.functions import EngineError, explained, is_valid_name
from litefunc.i18n import t
from litefunc.state import engine_folder

MAX_MINUTES, MAX_CALLS = 720, 500
KEPT = 24 * 3600  # seconds
LIMIT = 256 * 1024  # bytes of the texts of a request, and as many of a response
MAX_NAME = 300  # characters of the texts of an attachment
HIDDEN = {"authorization", "cookie", "proxy-authorization", "set-cookie"}  # headers: that they were there is recorded, not their value
_ID = r"[0-9a-f]{32}"


@dataclass(frozen=True)
class Debug:
    id: str  # a new one each time it is turned on
    until: float  # seconds since 1970
    calls: int


# ---------- on and off ----------


def _valid(entry: object) -> bool:
    return (
        isinstance(entry, dict)
        and entry.keys() == {"id", "until", "calls"}
        and isinstance(entry["id"], str)
        and bool(re.fullmatch(_ID, entry["id"]))  # it becomes the name of a folder
        and type(entry["until"]) in (int, float)
        and entry["until"] <= time.time() + (MAX_MINUTES + 1) * 60  # neither is NaN; a minute more, for a clock that steps back
        and type(entry["calls"]) is int
        and 1 <= entry["calls"] <= MAX_CALLS
    )


def _read(data: Path, deployment: str) -> dict[str, Debug]:
    """By function, also those whose time is over. What makes no sense is off. OSError if the disk does not answer."""
    try:
        found = json.loads((data / "deployments" / deployment / "debug.json").read_bytes())
    except (FileNotFoundError, ValueError, RecursionError):
        return {}
    entries = found.items() if isinstance(found, dict) else ()
    return {name: Debug(**entry) for name, entry in entries if is_valid_name(name) and _valid(entry)}


def _write(data: Path, deployment: str, found: dict[str, Debug]) -> None:
    """Without those whose time is over. With none left there is no file: it is the quickest to read."""
    file, now = _folder(data, deployment) / "debug.json", time.time()
    if found := {name: asdict(debug) for name, debug in found.items() if debug.until > now}:
        _replace(file, json.dumps(found))
    else:
        file.unlink(missing_ok=True)


def debugging(data: Path, deployment: str) -> dict[str, Debug]:
    """By function, those whose time is not over. Their calls may be: see `recorded`."""
    try:
        found = _read(data, deployment)
    except OSError:  # the engine says why, and does not record
        return {}
    now = time.time()
    return {name: debug for name, debug in found.items() if debug.until > now}


def start(data: Path, deployment: str, function: str, minutes: int, calls: int) -> Debug:
    """If it is on already, it begins again with these limits. What it has recorded stays."""
    if not all(type(value) is int and 1 <= value <= most for value, most in ((minutes, MAX_MINUTES), (calls, MAX_CALLS))):
        raise EngineError(422, t("debug.limits", minutes=MAX_MINUTES, calls=MAX_CALLS))
    if function not in active_release(data, deployment).functions:
        raise EngineError(404, t("deployment.not_included", name=function))
    debug = Debug(uuid.uuid4().hex, time.time() + minutes * 60, calls)
    others = _read(data, deployment)
    others.pop(function, None)
    _write(data, deployment, others | {function: debug})
    return debug


def stop(data: Path, deployment: str, function: str) -> bool:
    """Whether there was something to turn off, also if its limits were over: the calls still running leave nothing."""
    found = _read(data, deployment)
    debug = found.pop(function, None)
    _write(data, deployment, found)
    return debug is not None


# ---------- the recordings ----------
# data/engines/main/debug/<deployment>/<function>/<id of the debug>/<id of the call>.json


def _debug_folder(data: Path) -> Path:
    return engine_folder(data) / "debug"


def delete(data: Path, deployment: str, function: str) -> None:
    """All those of a function. First it turns the debug off: who does not want these does not want one more a second later."""
    stop(data, deployment, function)
    if not is_valid_name(function):
        raise EngineError(404, t("deployment.not_included", name=function))
    folder = _debug_folder(data)
    aside = folder / f".tmp-{uuid.uuid4().hex}"
    with suppress(FileNotFoundError):  # there are none, or the engine has just deleted the last one
        (folder / deployment / function).rename(aside)  # at once: the engine may be writing another one there
        shutil.rmtree(aside)


def recorded(data: Path, deployment: str, function: str, debug: Debug) -> int:
    """How many calls, since it was turned on."""
    try:
        return sum(name.endswith(".json") for name in os.listdir(_debug_folder(data) / deployment / function / debug.id))
    except (FileNotFoundError, NotADirectoryError):
        return 0


def _expired(file: Path) -> bool:
    """Then it is not shown, even if it is still there."""
    return file.stat().st_mtime <= time.time() - KEPT


def ids(data: Path, deployment: str) -> set[str]:
    """The calls that have a recording. What cannot be read is left out: glob does the same with the folders."""
    found = set()
    for file in _debug_folder(data).glob(f"{deployment}/*/*/*.json"):
        with suppress(OSError):
            if not _expired(file):
                found.add(file.stem)
    return found


def find(data: Path, deployment: str, function: str, call: str) -> dict | None:
    """
    The recording of a call. The names can be anything: they come from an address, or from a row of the log. OSError if
    it is not found and a folder cannot be read: it is not the same as having none.
    """
    if not all(name and is_valid_name(name) for name in (deployment, function)) or not re.fullmatch(_ID, call):
        return None
    folder, failure = _debug_folder(data) / deployment / function, None
    with suppress(FileNotFoundError, NotADirectoryError):  # there are none
        for debug in os.listdir(folder):
            file = folder / debug / f"{call}.json"
            try:
                if not _expired(file):
                    return json.loads(file.read_bytes())
            except (FileNotFoundError, NotADirectoryError, ValueError):  # not here, deleted, or damaged by a power cut
                pass
            except OSError as e:  # it can be in another one
                failure = e
    if failure:
        raise failure
    return None


def clean(data: Path) -> None:
    """Deletes what has expired, also if it was left halfway, and the folders that remain empty. If it cannot, OSError after all the rest."""
    limit, failures = time.time() - KEPT, []
    # it follows a link only in place of the folder itself, which may be on another disk
    for place, folders, files in os.walk(_debug_folder(data), topdown=False, onerror=failures.append):
        for file in (os.path.join(place, name) for name in files):
            try:
                if os.lstat(file).st_mtime <= limit:
                    os.unlink(file)
            except OSError as e:
                failures.append(e)
        for name in folders:
            with suppress(OSError):  # it is not empty
                os.rmdir(os.path.join(place, name))
    for failure in failures:
        if not isinstance(failure, FileNotFoundError):  # nothing has ever been recorded, or it has just been deleted
            raise failure


# ---------- what is recorded ----------


class _Texts:
    """Takes the texts of a request, or of a response, as long as there is room."""

    def __init__(self):
        self.left, self.cut = LIMIT, False

    def room(self, size: int) -> bool:
        """Whether there is room for what JSON writes around some texts: without counting it, millions of empty ones would fit."""
        if size > self.left:
            self.left, self.cut = 0, True
            return False
        self.left -= size
        return True

    def take(self, text: str | None, most: int = LIMIT) -> str | None:
        """What fits of it, in bytes, up to `most` characters."""
        if text is None:
            return None
        content = text[:most].encode(errors="replace")  # a function can write half a character
        self.cut = self.cut or len(text) > most or len(content) > self.left
        content = content[: self.left]
        self.left -= len(content)
        return content.decode(errors="ignore")  # without the piece of a character left by the cut

    def pairs(self, values: Iterable[tuple[str, str | None]]) -> list[list[str | None]]:
        found = []
        for name, value in values:
            if not self.room(10):
                break
            found.append([self.take(name), self.take(value)])
        return found

    def headers(self, headers: dict[str, str]) -> list[list[str | None]]:
        return self.pairs((name, None if name.strip().lower() in HIDDEN else value) for name, value in headers.items())

    def body(self, beginning: bytes, size: int) -> str | None:
        """None if it is not text. `size` is that of the whole body."""
        try:
            text = codecs.getincrementaldecoder("utf-8")().decode(beginning, final=len(beginning) == size)
        except UnicodeDecodeError:
            return None
        if "\0" in text:
            return None
        self.cut = self.cut or len(beginning) < size
        return self.take(text)


def _each(values: dict) -> Iterator[tuple]:
    """One at a time also those with the same name: see `add_value`."""
    for name, value in values.items():
        for one in value if isinstance(value, list) else [value]:
            yield name, one


def _opener(path: str, flags: int) -> int:
    """The process of an earlier step may be still running: no link in place of a file, and no pipe that would stop the engine."""
    return os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)


def _request(request: FunctionRequest, exchange: Path) -> dict:
    texts = _Texts()
    path, headers, params, files = texts.take(request.path), texts.headers(request.headers), texts.pairs(_each(request.params)), []
    for field, file in _each(request.files):
        if not texts.room(60):
            break
        described = {"field": field, "name": file["name"], "type": file["type"]}
        files.append({key: texts.take(text, MAX_NAME) for key, text in described.items()} | {"size": (exchange / file["path"]).stat().st_size})
    with open(exchange / "body", "rb", opener=_opener) as f:
        size = os.fstat(f.fileno()).st_size
        # the body of a form with attachments has them whole
        attached = request.files or request.headers.get("content-type", "").strip().lower().startswith("multipart/")
        body = None if attached else texts.body(f.read(LIMIT), size)
    return {
        "method": request.method, "path": path, "params": params, "headers": headers,
        "files": files, "body": body, "size": size, "cut": texts.cut,
    }  # fmt: skip


def _response(outcome: Outcome) -> dict:
    """That of the function, without what LiteFunc adds. If it failed, the reason is in the log."""
    texts, size = _Texts(), len(outcome.body)
    type, headers, body = texts.take(outcome.type), texts.headers(outcome.headers), texts.body(outcome.body[:LIMIT], size)
    return {"status": outcome.status, "type": type, "headers": headers, "body": body, "size": size, "cut": texts.cut}


def _warn(key: str, name: str, e: Exception) -> None:
    with suppress(Exception):  # nobody may be reading the messages either
        print(t(key, name=name, reason=explained(e)), file=sys.stderr)


class Recorder:
    """Records the calls of an engine, all on one event loop. Whatever goes wrong here, the call does not notice."""

    def __init__(self, data: Path):
        self.data = data
        self.running: list[str] = []  # the id of the debug of each call that is running: when it ends there will be a file more
        self.unreadable: set[str] = set()  # the deployments whose debug.json could not be read the last time

    @contextmanager
    def recording(self, release: Release, name: str, request: FunctionRequest, exchange: Path) -> Iterator[Callable[[str, str, Outcome], None]]:
        """
        To be kept open while a function runs. Gives what records the call, from its id, version and outcome: it does nothing
        if the debug is off. The request is copied now: the function could change it.
        """
        debug = copied = None
        if release.deployment and not release.test:
            try:
                if debug := self._debug(release.deployment, name):
                    copied = _request(request, exchange)
            except Exception as e:
                debug = None
                _warn("debug.not_recorded", name, e)
        if debug is None:
            yield lambda id, version, outcome: None
            return

        def write(id: str, version: str, outcome: Outcome) -> None:
            try:
                content = {"version": version, "request": copied, "response": _response(outcome)}
                self._save(release.deployment, name, debug, id, json.dumps(content, ensure_ascii=False).encode(errors="replace"))
            except Exception as e:
                _warn("debug.not_recorded", name, e)

        self.running.append(debug.id)
        try:
            yield write
        finally:
            self.running.remove(debug.id)

    def _written(self, deployment: str, function: str) -> Debug | None:
        """Also if its time is over. None if it cannot be read: it is said once, because every call to the deployment looks here."""
        try:
            found = _read(self.data, deployment)
        except OSError as e:
            if deployment not in self.unreadable:
                _warn("debug.unreadable", deployment, e)
            self.unreadable.add(deployment)
            return None
        self.unreadable.discard(deployment)
        return found.get(function)

    def _debug(self, deployment: str, function: str) -> Debug | None:
        """None also if there is no place left, counting the calls that are running."""
        debug = self._written(deployment, function)
        if debug is None or debug.until <= time.time():
            return None
        return debug if self.running.count(debug.id) + recorded(self.data, deployment, function, debug) < debug.calls else None

    def _is_on(self, deployment: str, function: str, debug: Debug) -> bool:
        """Whether nobody has turned it off, or on again, since then. That its time is over does not matter."""
        found = self._written(deployment, function)
        return found is not None and found.id == debug.id

    def _save(self, deployment: str, function: str, debug: Debug, call: str, content: bytes) -> None:
        for last in (False, True):
            if not self._is_on(deployment, function, debug):
                return
            try:
                file = self._create(deployment, function, debug, call, content)
            except (FileNotFoundError, FileExistsError):  # its folder has just gone: `delete`, or `clean`, which found it still empty
                if last:
                    raise
                continue
            if not self._is_on(deployment, function, debug):  # turned off meanwhile: `delete` may have already passed
                file.unlink(missing_ok=True)
            return

    def _create(self, deployment: str, function: str, debug: Debug, call: str, content: bytes) -> Path:
        folder = engine_folder(self.data)
        folder.mkdir(parents=True, exist_ok=True)
        for name in ("debug", deployment, function, debug.id):  # one by one: `parents` would let everyone in those above
            folder /= name
            folder.mkdir(0o700, exist_ok=True)
        file, temporary = folder / f"{call}.json", folder / f".tmp-{call}"
        try:
            with open(temporary, "wb", opener=_opener) as f:
                f.write(content)
            os.replace(temporary, file)
        finally:
            temporary.unlink(missing_ok=True)
        return file
