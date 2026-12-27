"""Runs a function in a separate process, with limited time and memory.

Engine and function talk through files in an exchange folder, in a format that does not
depend on the language: a new language only needs an adapter.
"""

import asyncio
import json
import os
import shutil
import signal
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from litefunc.environments import prepare
from litefunc.functions import Settings
from litefunc.i18n import LANGUAGES, language, t

ADAPTER = Path(__file__).parent / "adapters/python/run.py"
MAX_LOG = 256 * 1024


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


def _usage(pid: int) -> dict[str, int]:
    """CPU time and memory peak of a process still running, which cannot report them itself. Linux only."""
    try:
        times = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[11:15]
        lines = Path(f"/proc/{pid}/status").read_text().splitlines()
        peak = next(int(line.split()[1]) for line in lines if line.startswith("VmHWM:"))
    except (OSError, StopIteration):  # StopIteration: it has just ended
        return {}
    return {"cpu_ms": round(sum(map(int, times)) / os.sysconf("SC_CLK_TCK") * 1000), "memory": peak * 1024}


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
        folder, exchange = folder.resolve(), exchange.resolve()
        python = await prepare(self.environments, folder)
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
            start = time.monotonic()
            exit_code, usage = await self._start(python, folder, settings, env, exchange)
            duration = round((time.monotonic() - start) * 1000)
        finally:
            self.running -= 1
            if self.excess:
                self.excess -= 1
            else:
                self.slots.release()

        with (exchange / "log.txt").open("rb") as f:
            log = f.read(MAX_LOG).decode(errors="replace")
        if exit_code is None:
            return Outcome(504, None, {}, b"", t("run.timeout", seconds=f"{settings.timeout:g}"), log, duration, **usage)
        if (exchange / "usage.json").exists():
            usage = json.loads((exchange / "usage.json").read_bytes())
        if (exchange / "error.json").exists():
            error = json.loads((exchange / "error.json").read_bytes())
            # JSON can contain lone surrogates, which neither SQLite nor HTTP accept
            message = error["message"].encode(errors="replace").decode()
            return Outcome(error["status"], None, {}, b"", message, log, duration, chosen=error["chosen"], **usage)
        if (exchange / "result.json").exists():
            result = json.loads((exchange / "result.json").read_bytes())
            body = (exchange / "result").read_bytes()
            return Outcome(**result, body=body, error=None, log=log, duration_ms=duration, **usage)
        return Outcome(500, None, {}, b"", t("run.no_result", code=exit_code), log, duration, **usage)

    async def _start(
        self, python: Path, folder: Path, settings: Settings, env: dict[str, str], exchange: Path
    ) -> tuple[int | None, dict[str, int]]:
        """Returns the exit code, or None if time ran out, with what the process had used until then."""
        command = [str(python), str(ADAPTER), str(exchange), str(folder)]
        if shutil.which("prlimit"):  # Linux only
            # --data and not --as: Saxon reserves far more space than it uses and does not start with --as
            # shortcut: applies to each process, not to the sum of its children; that would need cgroups
            command = ["prlimit", f"--data={settings.memory * 1024 * 1024}", *command]
        temporary = exchange / "tmp"  # apart, so the function's files cannot touch the exchange files
        temporary.mkdir()
        process_env = {
            "PATH": f"{python.parent}:{os.environ.get('PATH', os.defpath)}",
            "LANG": "C.UTF-8",
            "HOME": str(temporary),
            "TMPDIR": str(temporary),
            "PYTHONUNBUFFERED": "1",  # keep what was logged before a kill
            "PYTHONDONTWRITEBYTECODE": "1",
            # numpy reserves memory for each thread and exceeds the limit on many cores
            "OPENBLAS_NUM_THREADS": "1",
            "OMP_NUM_THREADS": "1",
        } | env
        # a file and not a pipe: a child process still running would keep the pipe open
        with (exchange / "log.txt").open("wb") as log:
            process = await asyncio.create_subprocess_exec(
                *command,
                cwd=folder,
                env=process_env,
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
