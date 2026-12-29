"""Runs a function in a separate process, with limited time and memory.

Engine and function talk through files in an exchange folder, in a format that does not
depend on the language: a new language only needs an adapter.
"""

import asyncio
import json
import os
import shutil
import signal
import stat
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import BinaryIO

from litefunc.environments import prepare
from litefunc.functions import Settings
from litefunc.i18n import LANGUAGES, language, t
from litefunc.sandbox import boxed

ADAPTER = Path(__file__).parent / "adapters/python/run.py"
MAX_LOG = 256 * 1024
MAX_JSON = 8 * 1024 * 1024
MAX_RESULT = 512  # MB. The settings are written by whoever writes the function


@dataclass
class FunctionRequest:
    method: str
    path: str
    params: dict[str, str | list[str]]
    headers: dict[str, str]
    files: dict[str, dict | list[dict]]


@dataclass(frozen=True)
class CallInfo:
    """What a function can know about its own call."""

    call: str = ""
    function: str = ""
    version: str = ""
    deployment: str | None = None
    test: bool = False
    attempt: int = 1
    schedule: int | None = None  # which of the times of the function started it, from 1


@dataclass
class Outcome:
    status: int
    type: str | None
    headers: dict[str, str]
    body: bytes
    error: str | None
    log: str
    duration_ms: int
    cpu_ms: int | None = None  # unknown if the process ended abruptly
    memory: int | None = None  # peak, in bytes
    stop: bool = False  # the function asked to end the chain here
    chosen: bool = False  # the error is a message that the function wrote for its caller


class Tampered(Exception):
    """The function left in the exchange folder something that the adapter does not write."""


def read_answer(exchange: Path, name: str, limit: int) -> bytes | None:
    """A file written by the function, None if there is none. The service reads it, so it trusts nothing about it."""
    try:
        # no links to what the function cannot read, and no pipe that would keep the service waiting
        descriptor = os.open(exchange / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise Tampered from e
    try:
        found = os.fstat(descriptor)
        if not stat.S_ISREG(found.st_mode) or found.st_size > limit:
            raise Tampered
        with open(descriptor, "rb", closefd=False) as file:
            return file.read(found.st_size)  # no more, even if it grows meanwhile
    finally:
        os.close(descriptor)


def _integer(low: int, high: int) -> Callable[[object], bool]:
    return lambda value: type(value) is int and low <= value <= high  # True is not an int here


def _boolean(value: object) -> bool:
    return type(value) is bool


def _text(value: object) -> bool:
    return type(value) is str


# what the adapter can write in each file. The usage goes into SQLite, and a chain adds up that of its steps
USAGE = {"cpu_ms": _integer(0, 2**40), "memory": _integer(0, 2**40)}
ERROR = {"status": _integer(400, 599), "message": _text, "chosen": _boolean}
RESULT = {
    "status": _integer(200, 599),
    "type": lambda value: value is None or _text(value),
    "headers": lambda value: type(value) is dict and all(map(_text, value.values())),
    "stop": _boolean,
}


def _read_json(exchange: Path, name: str, fields: dict) -> dict | None:
    data = read_answer(exchange, name, MAX_JSON)
    if data is None:
        return None
    try:
        value = json.loads(data.decode())
    except (ValueError, RecursionError) as e:  # ValueError also for an integer with thousands of digits
        raise Tampered from e
    if type(value) is not dict or value.keys() != fields.keys() or not all(check(value[key]) for key, check in fields.items()):
        raise Tampered
    return value


def _usage(pid: int) -> dict[str, int]:
    """CPU time and memory peak of a process still running and its descendants, which cannot report them. Linux only."""
    # bytes: the function chooses the names in these files, which can be cut in mid letter or hold a "\r"
    ticks = peak = 0
    pids = [pid]
    for pid in pids:  # it grows meanwhile: in the sandbox the function is two levels below the process started
        try:
            ticks += sum(map(int, Path(f"/proc/{pid}/stat").read_bytes().rpartition(b")")[2].split()[11:15]))
            pids += map(int, Path(f"/proc/{pid}/task/{pid}/children").read_text().split())
            lines = Path(f"/proc/{pid}/status").read_bytes().split(b"\n")
            peak = max(peak, next(int(line.split()[1]) for line in lines if line.startswith(b"VmHWM:")))
        except (OSError, StopIteration):  # StopIteration: it has just ended
            continue
    if not peak:
        return {}
    return {"cpu_ms": round(ticks / os.sysconf("SC_CLK_TCK") * 1000), "memory": peak * 1024}


class Executor:
    def __init__(self, environments: Path, concurrent: int = 4):
        self.environments = environments
        self.concurrent, self.slots = concurrent, asyncio.Semaphore(concurrent)
        self.excess = 0  # places to take away as soon as they are free, after the limit was lowered
        self.running = self.waiting = 0  # how many functions run, and how many wait for their turn

    def limit(self, concurrent: int) -> None:
        """Changes how many functions run together. Those that already run go on to the end."""
        self.excess += self.concurrent - concurrent
        self.concurrent = concurrent
        while self.excess < 0:
            self.excess += 1
            self.slots.release()

    async def run(
        self, folder: Path, settings: Settings, env: dict[str, str], request: FunctionRequest, exchange: Path, info: CallInfo = CallInfo()
    ) -> Outcome:
        python = await prepare(self.environments, folder)  # before `resolve`: a project can be a link to a folder with another name
        folder, exchange = folder.resolve(), exchange.resolve()
        messages = {k: v for k, v in LANGUAGES[language.get()].items() if k.startswith("adapter.")}
        content = asdict(request) | {"env": env, "messages": messages, "context": asdict(info)}
        (exchange / "request.json").write_text(json.dumps(content), encoding="utf-8")
        self.waiting += 1
        try:
            await self.slots.acquire()
            while self.excess:  # places that were free when the limit was lowered: nobody else is waiting for them
                self.excess -= 1
                await self.slots.acquire()
        finally:
            self.waiting -= 1
        self.running += 1
        try:
            # read back through the same descriptor: the function can put something else at that path
            with (exchange / "log.txt").open("w+b") as output:
                start = time.monotonic()
                exit_code, usage = await self._start(python, folder, settings, env, exchange, output)
                duration = round((time.monotonic() - start) * 1000)
                log = os.pread(output.fileno(), MAX_LOG, 0).decode(errors="replace")
        finally:
            self.running -= 1
            if self.excess:
                self.excess -= 1
            else:
                self.slots.release()

        if exit_code is None:
            return Outcome(504, None, {}, b"", t("run.timeout", seconds=f"{settings.timeout:g}"), log, duration, **usage)
        try:
            usage = _read_json(exchange, "usage.json", USAGE) or usage
            if error := _read_json(exchange, "error.json", ERROR):
                # JSON can contain lone surrogates, which neither SQLite nor HTTP accept
                message = error["message"].encode(errors="replace").decode()
                return Outcome(error["status"], None, {}, b"", message, log, duration, chosen=error["chosen"], **usage)
            if result := _read_json(exchange, "result.json", RESULT):
                # a real body fits in the memory of the function: a bigger one is there to fill the memory of the service
                body = read_answer(exchange, "result", min(settings.memory, MAX_RESULT) * 1024 * 1024)
                if body is None:
                    raise Tampered
                return Outcome(**result, body=body, error=None, log=log, duration_ms=duration, **usage)
        except Tampered:
            return Outcome(500, None, {}, b"", t("run.tampered"), log, duration, **usage)
        return Outcome(500, None, {}, b"", t("run.no_result", code=exit_code), log, duration, **usage)

    async def _start(
        self, python: Path, folder: Path, settings: Settings, env: dict[str, str], exchange: Path, log: BinaryIO
    ) -> tuple[int | None, dict[str, int]]:
        """Returns the exit code, or None if time ran out, with what the process had used until then."""
        temporary = exchange / "tmp"  # apart, so the function's files cannot touch the exchange files
        temporary.mkdir()
        process_env = {
            "PATH": f"{python.parent}:{os.environ.get('PATH', os.defpath)}",
            "LANG": "C.UTF-8",
            "PYTHONUNBUFFERED": "1",  # keep what was logged before a kill
            "PYTHONDONTWRITEBYTECODE": "1",
            # numpy reserves memory for each thread and exceeds the limit on many cores
            "OPENBLAS_NUM_THREADS": "1",
            "OMP_NUM_THREADS": "1",
        } | env
        with boxed(
            [str(python), str(ADAPTER), str(exchange), str(folder)],
            read=[folder, python.parent.parent, ADAPTER.parent],
            write=[exchange],
            temporary=temporary,
            folder=folder,
            env=process_env,
        ) as (command, options):
            if shutil.which("prlimit"):  # Linux only
                # --data and not --as: Saxon reserves far more space than it uses and does not start with --as
                # shortcut: applies to each process, not to the sum of its children; that would need cgroups
                command = ["prlimit", f"--data={settings.memory * 1024 * 1024}", *command]
            # a file and not a pipe: a child process still running would keep the pipe open
            process = await asyncio.create_subprocess_exec(
                *command,
                **options,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                start_new_session=True,
            )
        try:
            return await asyncio.wait_for(process.wait(), settings.timeout), {}
        except TimeoutError:
            return None, _usage(process.pid)
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):  # macOS: PermissionError if only zombies are left
                pass
            await process.wait()
