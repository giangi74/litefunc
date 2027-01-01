"""HTTP service: checks the request, passes it to the function and returns the result."""

import asyncio
import json
import re
import shutil
import sys
import tempfile
import time
import traceback
import uuid
from collections import deque
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager, nullcontext, suppress
from dataclasses import asdict, replace
from pathlib import Path
from urllib.parse import parse_qsl

from starlette.applications import Starlette
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException
from starlette.formparsers import MultiPartException
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from litefunc import monitor, recordings, sandbox
from litefunc.call_log import CallLog, Spool
from litefunc.chains import Step, parse_chain
from litefunc.deployments import Release, active_release, answers_anyone, count_active
from litefunc.drafts import version_folder
from litefunc.executor import CallInfo, Executor, FunctionRequest, Outcome
from litefunc.functions import EngineError, Settings, draft_folder, explained, read_settings
from litefunc.i18n import DEFAULT, choose_language, language, t
from litefunc.metrics import WINDOW
from litefunc.monitor import Monitor
from litefunc.options import LOG_DAYS, Options, read_options, write_options
from litefunc.places import Places
from litefunc.projects import project_folder, read_variables
from litefunc.scheduler import Scheduler, Start
from litefunc.schedules import last_run
from litefunc.state import engine_folder, write_state
from litefunc.tokens import TOKEN_HEADER, Tokens

# The console shares this address: without it, a page produced by a function could open the console
# and take the token of the user. A function that serves a whole web app can set its own policy.
SANDBOX = "sandbox allow-scripts allow-forms allow-modals allow-popups allow-downloads"
# handled by the server: repeating them would produce an invalid HTTP response
IGNORED = {"content-length", "transfer-encoding", "connection"}
# how the console says what to use in a trial: the name of the variables, and versions such as "one=1, two=3"
VARIABLES_HEADER, VERSIONS_HEADER = "x-litefunc-variables", "x-litefunc-versions"
TRIALS, TRIALS_WAITING = 2, 20  # places of the console, which take none from the calls
MAX_QUOTE = 500  # characters of a function's response repeated in an error

NO_PERIOD = None, None, None  # what a scheduled start has instead: its planned moment, the one before and the time zone

type Target = tuple[str, str, Path, Settings, dict[str, str]]  # name, version, folder, settings, variables


def add_value(values: dict, key: str, value) -> None:
    """A single value stays plain, several values with the same key become a list."""
    if key not in values:
        values[key] = value
    elif isinstance(values[key], list):
        values[key].append(value)
    else:
        values[key] = [values[key], value]


async def save_body(request: Request, file: Path, max_mb: int) -> None:
    limit = max_mb * 1024 * 1024
    too_large = EngineError(413, t("request.too_large", max=max_mb))
    if int(request.headers.get("content-length", 0)) > limit:
        raise too_large
    received = 0
    with file.open("wb") as f:
        async for chunk in request.stream():
            received += len(chunk)
            if received > limit:
                raise too_large
            f.write(chunk)


async def read_form(request: Request, exchange: Path, params: dict, max_mb: int) -> dict:
    """Adds the form fields to the params and returns the files, saved on disk."""
    content_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    files = {}
    if content_type == "application/x-www-form-urlencoded":
        text = (exchange / "body").read_bytes().decode(errors="replace")
        for key, value in parse_qsl(text, keep_blank_values=True):
            add_value(params, key, value)
    elif content_type == "multipart/form-data":
        with (exchange / "body").open("rb") as body:

            async def receive():
                chunk = body.read(64 * 1024)
                return {"type": "http.request", "body": chunk, "more_body": bool(chunk)}

            try:
                async with Request(request.scope, receive).form(max_part_size=max_mb * 1024 * 1024) as form:
                    (exchange / "files").mkdir()
                    for number, (key, value) in enumerate(form.multi_items()):
                        if not isinstance(value, UploadFile):
                            add_value(params, key, value)
                            continue
                        # the original name comes from outside: it must never become a path
                        path = exchange / "files" / str(number)
                        with path.open("wb") as f:
                            shutil.copyfileobj(value.file, f)
                        # relative: every attempt has its own exchange folder
                        add_value(files, key, {"path": f"files/{number}", "name": value.filename, "type": value.content_type})
            except (HTTPException, MultiPartException) as e:
                raise EngineError(400, t("request.form", reason=getattr(e, "detail", e))) from e
    return files


async def read_request(request: Request, path: str, exchange: Path, max_mb: int, test: bool) -> FunctionRequest:
    await save_body(request, exchange / "body", max_mb)
    params = {}
    for key, value in request.query_params.multi_items():
        add_value(params, key, value)
    files = await read_form(request, exchange, params, max_mb)
    headers = {k: ", ".join(request.headers.getlist(k)) for k in request.headers if k != TOKEN_HEADER}
    if test:
        for name in ("cookie", VARIABLES_HEADER, VERSIONS_HEADER):  # the first belongs to the address of the console, not to the test
            headers.pop(name, None)
    return FunctionRequest(request.method, path, params, headers, files)


def expected_method(settings: Settings) -> str:
    """The methods filter HTTP calls. What starts a function in another way uses one that the function expects."""
    return "POST" if "POST" in settings.methods else settings.methods[0]


def next_request(response: Response, exchange: Path, max_mb: int) -> FunctionRequest:
    """The output of a step of a chain becomes the request of the next one."""
    if len(response.body) > max_mb * 1024 * 1024:
        raise EngineError(413, t("request.too_large", max=max_mb), private=True)  # not what the caller sent
    (exchange / "body").write_bytes(response.body)
    headers = {k: v for k, v in response.headers.items() if k == "content-type"}
    return FunctionRequest("POST", "", {}, headers, {})


def refused(response: Response) -> EngineError:
    """The error for a step that answered with something other than a success."""
    message = t("chain.refused", status=response.status_code)
    try:
        if text := response.body.decode().strip():
            message += f": {text[:MAX_QUOTE]}"
    except UnicodeDecodeError:
        pass
    return EngineError(response.status_code if response.status_code >= 400 else 500, message, private=True)


def missing_variables(release: Release, targets: list[Target]) -> dict[str, str]:
    """The header with which a trial says which variables the functions need and do not have. A real call never checks them."""
    names = dict.fromkeys(name for _, _, _, settings, env in targets if release.test for name in settings.missing(env))
    return {"x-missing-variables": json.dumps([*names])} if names else {}


@contextmanager
def in_step(number: int, step: Step) -> Iterator[None]:
    """Adds the step to the errors raised inside."""
    try:
        yield
    except EngineError as e:
        e.details |= {"function": step.function, "step": number}
        raise


@contextmanager
def copy_of(exchange: Path) -> Iterator[Path]:
    """A new exchange folder with the same request. The processes left by an attempt can still write in their own."""
    with tempfile.TemporaryDirectory(prefix="litefunc-", ignore_cleanup_errors=True) as temporary:
        folder = Path(temporary).resolve()
        shutil.copytree(exchange, folder, dirs_exist_ok=True)
        yield folder


def to_response(outcome: Outcome) -> Response:
    """ValueError if the function set a header that HTTP does not allow."""
    headers = {"content-security-policy": SANDBOX}
    if outcome.type:
        headers["content-type"] = outcome.type
    headers |= {k.lower(): v.strip(" \t") for k, v in outcome.headers.items() if k.lower() not in IGNORED}
    for name, value in headers.items():
        if not re.fullmatch(r"[a-z0-9!#$%&'*+.^_`|~-]+", name) or not re.fullmatch(r"[\t\x20-\x7e\xa0-\xff]*", value):
            raise ValueError(t("response.header", name=name))
    body = b"" if outcome.status in (204, 304) else outcome.body
    return Response(body, outcome.status, headers)


def error_response(code: int, message: str, **details) -> Response:
    return JSONResponse({"error": {"code": code, "message": message} | details}, code)


def _mark(file: Path) -> object:
    """Changes when the file does."""
    try:
        found = file.stat()
    except OSError as e:
        return e.errno
    return found.st_mtime_ns, found.st_size, found.st_ino


class Engine:
    """
    Runs the functions. The one that answers the calls and starts the schedules never opens the database of the log, nor
    writes among the data out of its own folder. The console has another one for its trials, with a few places of their own.
    """

    def __init__(self, data: Path, environments: Path, concurrent: int, waiting: int, console: bool = False):
        self.data, self.console = data.resolve(), console
        self.initial = Options(concurrent=concurrent, waiting=waiting)
        self.options_error = None  # why the file of the options cannot be read
        self.options_mark = _mark(self.data / "settings.json")  # before reading it: a change that comes meanwhile is seen later
        try:
            self.options = read_options(self.data, self.initial)
        except ValueError as e:
            # it could say that the schedules are stopped, or that the log must last: nothing starts and nothing is deleted by mistake
            self.options = replace(self.initial, schedules_stopped="", log_days=max(LOG_DAYS))
            self.options_error = str(e)
            print(t("options.unreadable", reason=e), file=sys.stderr)
        self.places = Places(TRIALS, TRIALS_WAITING) if console else Places(self.options.concurrent, self.options.waiting)
        self.executor = Executor(environments, self.places)
        if console:
            self.call_log = self.history = CallLog(data / "calls.db", self.options.log_days)
        else:
            self.call_log = Spool(engine_folder(self.data) / "calls")
        self.monitor = Monitor(self.data, environments)
        self.tokens = Tokens(self.data)
        self.recorder = recordings.Recorder(self.data)
        self.clean_at, self.cleaned = 0.0, True  # when to look again for expired recordings, false while they cannot be deleted
        # when each call without a place was refused. shortcut: in memory, and only the latest; enough for a few minutes
        self.refused: deque[float] = deque(maxlen=100_000)
        self.state_saved = True  # false while the state cannot be written
        self.schedules_checked = time.time()  # until when Scheduler has looked at the times. At first, the start of the service

    def set_options(self, options: Options) -> None:
        """From now on, without a restart. OSError if they cannot be saved: then nothing changes."""
        write_options(self.data, options, self.initial)
        self.refresh()

    def refresh(self) -> None:
        """Reads the options again if their file has changed: the other program may have saved them. If it cannot, those of before stay."""
        mark = _mark(self.data / "settings.json")
        if mark == self.options_mark:
            return
        self.options_mark = mark
        try:
            options = read_options(self.data, self.initial)
        except ValueError as e:
            self.options_error = str(e)
            print(t("options.kept", reason=e), file=sys.stderr)
            return
        if self.console:
            self.history.days = options.log_days
        else:
            self.places.limit(options.concurrent, options.waiting)
        self.options, self.options_error = options, None

    async def tick(self) -> None:
        """Leaves on the disk how the engine is, for the console. Whatever goes wrong, the calls go on."""
        try:
            self.refresh()
            self.monitor.sample()
            now = time.time()
            state = {
                "time": now, "running": self.places.running.total(), "waiting": len(self.places.queue),
                "refused": sum(moment >= now - WINDOW for moment in self.refused), "schedules_checked": self.schedules_checked,
                "unlogged": bool(self.call_log.waiting) or self.call_log.refused_at > now - WINDOW,
                "settings_error": self.options_error, "schedules_stopped": self.options.schedules_stopped,
            } | self.monitor.live()  # fmt: skip
            with suppress(OSError):  # if the disk does not say how many are in service, nothing changes
                self.places.shared = await asyncio.to_thread(count_active, self.data) > 1
            await asyncio.to_thread(lambda: write_state(self.data, state | {"isolation": asdict(sandbox.check())}))
            self.state_saved = True
        except Exception as e:
            if self.state_saved:  # not a line every ten seconds
                print(t("service.no_state", reason=explained(e)), file=sys.stderr)
            self.state_saved = False
        await self.clean()

    async def clean(self) -> None:
        """Deletes the recordings that have expired. Once a minute is enough."""
        if time.monotonic() < self.clean_at:
            return
        self.clean_at = time.monotonic() + 60
        try:
            await asyncio.to_thread(recordings.clean, self.data)
            self.cleaned = True
        except Exception as e:
            if self.cleaned:  # not a line every minute
                print(t("debug.not_deleted", reason=explained(e)), file=sys.stderr)
            self.cleaned = False

    async def leave_state(self) -> None:
        while True:
            await self.tick()
            await asyncio.sleep(monitor.EVERY)

    async def __call__(self, scope, receive, send):
        deployment, _, rest = scope["path"].removeprefix("/").partition("/")
        name, slash, rest = rest.partition("/")
        request = Request(scope, receive)
        self.refresh()
        response = await self.handle(request, lambda: active_release(self.data, deployment), name, slash + rest, check=True)
        await response(scope, receive, send)

    async def handle(self, request: Request, load: Callable[[], Release], name: str, path: str, check: bool = False) -> Response:
        """Runs a function or a chain of the release that `load` returns. Every error comes out in the same JSON format.

        The release is read once: activating another version does not change a call that has already started.
        `check` is for the public addresses: the API has already checked who is asking.
        """
        language.set(choose_language(request.headers.get("accept-language", ""), self.options.language or DEFAULT))
        id = uuid.uuid4().hex
        extra = {"x-call-id": id}  # headers added to every response, errors included
        subject = {}
        detailed, failure = True, None
        try:
            release, detailed = self._admit(request, load, name) if check else (load(), True)
            if release.deployment:
                extra["x-deployment"] = f"{release.deployment}/{release.version}"
                subject["deployment"] = release.deployment
            if name in release.chains:
                subject["chain"] = name
                if path:
                    raise EngineError(404, t("address.not_found"))
                response = await self._call_chain(request, id, release, name, extra)
            elif name in release.functions:
                subject["function"] = name
                response = await self._call(request, id, release, name, path, extra)
            elif name:
                raise EngineError(404, t("deployment.no_name", name=name, deployment=release.deployment))
            else:
                raise EngineError(404, t("address.not_found"))
        except EngineError as e:
            failure, logged = e, "x-version" in extra  # set when all is ready to run: from there on, the log has the private errors
        except ClientDisconnect:
            response = Response(status_code=400)  # nobody will read it
        except Exception:
            traceback.print_exc()
            failure, logged = EngineError(500, t("service.failed")), False
        if failure and detailed:
            response = error_response(failure.code, failure.message, **subject | failure.details, call=id)
        elif failure:
            if failure.private and not logged:  # the caller is told to look there
                outcome = Outcome(failure.code, None, {}, b"", failure.message, "", 0)
                self._log(id, release, f"chains/{name}" if "chain" in subject else name, release.functions.get(name, ""), time.time(), outcome)
            response = error_response(failure.code, t("call.failed") if failure.private else failure.message, call=id)
        if not detailed:
            extra = {key: value for key, value in extra.items() if key not in ("x-version", "x-deployment")}
        response.headers.update(extra)
        return response

    def _admit(self, request: Request, load: Callable[[], Release], name: str) -> tuple[Release, bool]:
        """The release, and whether the caller can see the details: only with a token. EngineError if it cannot call this name."""
        release = failure = None
        try:
            release = load()
        except Exception as e:  # without a token, it must look like any other address
            failure = e
        try:
            secret = request.headers.get(TOKEN_HEADER)
            if secret is None:
                raise EngineError(401, t("token.required"))
            token = self.tokens.check(secret)
            if release and not token.allows("call", release.project, release.deployment):
                raise EngineError(403, t("access.deployment", permission="call"))
        except EngineError:
            if release and answers_anyone(self.data, release, name):
                return release, False
            if failure and getattr(failure, "code", None) != 404:  # the caller is not told. One line: a stranger can ask again and again
                print(f"{type(failure).__name__}: {' '.join(str(failure).split())}", file=sys.stderr)
            raise
        if isinstance(failure, EngineError) and failure.private and not token.allows("call"):
            traceback.print_exception(failure)  # only here: the message can show some of the file, and nobody knows whose it is
            raise EngineError(failure.code, t("service.failed"))
        if failure:
            raise failure
        return replace(release, caller=(token.id, token.name)), True

    async def _call(self, request: Request, id: str, release: Release, name: str, path: str, extra: dict) -> Response:
        target = _, version, _, settings, _ = self._target(release, name)
        extra["x-version"] = version
        extra |= missing_variables(release, [target])
        period = NO_PERIOD
        if settings.schedule:
            if not release.test:
                raise EngineError(404, t("schedule.no_address", name=name))
            now, zone = time.time() // 60 * 60, settings.schedule.timezone  # as if it started in this minute
            period = now, last_run(settings.schedule.times[0].cron, zone, now - 60), zone
        elif request.method not in settings.methods:
            extra["allow"] = ", ".join(settings.methods)
            raise EngineError(405, t("request.method", method=request.method, allowed=extra["allow"]))
        with self._exchange(release) as exchange:
            function_request = await read_request(request, path, exchange, settings.max_request, release.test)
            outcome, response = await self._run(id, release, target, function_request, exchange, period=period)
        if response is None:
            raise EngineError(outcome.status, outcome.error, private=not outcome.chosen)
        return response

    async def _call_chain(self, request: Request, id: str, release: Release, chain: str, extra: dict) -> Response:
        if request.method != "POST":
            extra["allow"] = "POST"
            raise EngineError(405, t("request.method", method=request.method, allowed="POST"))
        try:
            steps = parse_chain(release.chains[chain])
        except ValueError as e:
            raise EngineError(500, str(e)) from e

        # everything that can be checked first, so that the chain does not stop halfway for a known reason
        targets = []
        for number, step in enumerate(steps, 1):
            with in_step(number, step):
                targets.append(self._target(release, step.function))
        versions = extra["x-version"] = ", ".join(t[1] for t in targets)
        extra |= missing_variables(release, targets)

        start, clock = time.time(), time.monotonic()
        log, failure, response = [], None, None
        done = []  # the outcomes of the steps
        logged = None  # the message for the call log, when it must differ from the one for the caller
        with self._exchange(release) as exchange:
            try:
                for number, (step, target) in enumerate(zip(steps, targets, strict=True), 1):
                    with in_step(number, step):
                        function, version, _, settings, _ = target
                        folder = exchange / str(number)
                        folder.mkdir()
                        if response is None:
                            function_request = await read_request(request, "", folder, settings.max_request, release.test)
                        else:
                            function_request = next_request(response, folder, settings.max_request)
                        function_request.params |= step.params
                        function_request.method = expected_method(settings)
                        outcome, response = await self._run(uuid.uuid4().hex, release, target, function_request, folder)
                        done.append(outcome)
                        shown = version if version == "draft" else f"v{version}"
                        log.append(f"[{number}] {function} {shown}: {outcome.status}, {outcome.duration_ms} ms\n{outcome.log}")
                        if response is None:
                            raise EngineError(outcome.status, outcome.error, private=not outcome.chosen)
                        if response.status_code >= 300:
                            logged = t("chain.refused", status=response.status_code)  # without the content
                            raise refused(response)
                        if outcome.stop and number < len(steps):
                            log.append(t("chain.stopped", number=number))
                            break
            except EngineError as e:
                failure = e
            except ClientDisconnect:
                raise
            except Exception:  # earlier steps have already run: the caller and the log must say where it stopped
                traceback.print_exc()
                failure = EngineError(500, t("service.failed"), function=step.function, step=number)
        duration = round((time.monotonic() - clock) * 1000)
        status, message = (failure.code, logged or failure.message) if failure else (response.status_code, None)
        cpu = [o.cpu_ms for o in done if o.cpu_ms is not None]
        memory = max((o.memory for o in done if o.memory is not None), default=None)  # the steps are never together
        outcome = Outcome(status, None, {}, b"", message, "\n".join(log), duration, sum(cpu) if cpu else None, memory)
        self._log(id, release, f"chains/{chain}", versions, start, outcome)
        if failure:
            raise failure
        return response

    async def run_scheduled(self, start: Start) -> None:
        """Nobody waits for the answer: whatever happens is in the log."""
        try:
            target = _, _, _, settings, _ = self._target(start.release, start.function)
            with self._exchange(start.release, limited=False) as exchange:
                (exchange / "body").touch()
                request = FunctionRequest(expected_method(settings), "", start.time.params, {}, {})
                period = start.due, start.previous, start.timezone
                await self._run(uuid.uuid4().hex, start.release, target, request, exchange, start.number, period)
        except EngineError as e:
            self.not_run(start, e.code, e.message)
        except asyncio.CancelledError:
            self.not_run(start, 503, t("schedule.interrupted"))
            raise
        except Exception:
            traceback.print_exc()
            self.not_run(start, 500, t("service.failed"))

    def not_run(self, start: Start, status: int, message: str) -> None:
        """Logs a start that did not get to the end."""
        release, name = start.release, start.function
        outcome = Outcome(status, None, {}, b"", message, "", 0)
        self._log(uuid.uuid4().hex, release, name, release.functions[name], time.time(), outcome, schedule=start.number)

    def _target(self, release: Release, name: str) -> Target:
        try:
            if name not in release.functions:
                raise EngineError(404, t("deployment.not_included", name=name))
            version, project = release.functions[name], project_folder(self.data, release.project)
            folder = draft_folder(project, name) if version == "draft" else version_folder(project, name, version)
            return name, version, folder, read_settings(folder), read_variables(project, release.variables)
        except EngineError as e:
            if release.deployment:  # deleted by hand: it is not the caller who asked for something wrong
                e.code, e.private = 500, True
            raise
        except ValueError as e:
            raise EngineError(500, str(e)) from e

    def _log(self, id: str, release: Release, name: str, version: str, start: float, outcome: Outcome, **launch) -> None:
        token, token_name = release.caller or (None, None)
        self.call_log.add(
            id, name, version, start, outcome,
            project=release.project, deployment=release.deployment, deployment_version=release.version, test=release.test,
            token=token, token_name=token_name, **launch,
        )  # fmt: skip

    @contextmanager
    def _exchange(self, release: Release, limited: bool = True) -> Iterator[Path]:
        """
        Lets a call in, if its deployment has not too many of them, and gives it a temporary folder. Without the limit,
        it always waits for its turn: nobody would repeat a refused start.
        """
        if limited and not self.places.admit(release.deployment):
            self.refused.append(time.time())
            raise EngineError(503, t("service.busy"), private=False)
        try:
            # shortcut: after a timeout the sandbox dies an instant later, and a function that writes without pause
            # can leave this folder (or that of copy_of) on the disk; wait for all its processes if they pile up
            with tempfile.TemporaryDirectory(prefix="litefunc-", ignore_cleanup_errors=True) as temporary:
                yield Path(temporary).resolve()
        finally:
            if limited:
                self.places.leave(release.deployment)

    async def _run(
        self, id: str, release: Release, target: Target, request: FunctionRequest, exchange: Path, schedule: int | None = None,
        period: tuple = NO_PERIOD,
    ) -> tuple[Outcome, Response | None]:
        """Runs a function, more than once if it fails and its settings say so. Every attempt is in the log: the last one with this id."""
        name, version, _, settings, _ = target
        attempts = settings.retry.attempts + 1 if settings.retry and not release.test else 1
        for attempt in range(1, attempts + 1):
            start = time.time()
            info = CallInfo(id, name, version, release.deployment, release.test, attempt, schedule, *period, attempt == attempts)
            with self.recorder.recording(release, name, request, exchange) as record:
                # with more attempts, no function ever gets the folder of the request
                with copy_of(exchange) if attempts > 1 else nullcontext(exchange) as folder:
                    outcome, response, failed = await self._attempt(target, request, folder, info)
                last = not failed or attempt == attempts
                call = id if last else uuid.uuid4().hex
                self._log(call, release, name, version, start, outcome, schedule=schedule, attempt=attempt, final=last)
                # without an await in between: an interruption would leave a call out of the log, or write it twice
                # shortcut: the other calls wait for this file, a millisecond or two with the largest bodies; write it in a thread if the disk is slow
                record(call, version, outcome)
            if last:
                return outcome, response
            # Nothing runs while it waits: it gives its place back, or a failing function would stop the calls to the others.
            # shortcut: no limit on how many wait here, add one if their requests can fill the temporary folder
            limited = schedule is None  # see _exchange
            if limited:
                self.places.leave(release.deployment)
            try:
                await asyncio.sleep(settings.retry.delay(attempt))
            finally:
                if limited:
                    self.places.enter(release.deployment)

    async def _attempt(
        self, target: Target, request: FunctionRequest, exchange: Path, info: CallInfo
    ) -> tuple[Outcome, Response | None, bool]:
        """No response if the function failed: the outcome says why. The last value is true if another attempt could go better."""
        _, _, folder, settings, env = target
        try:
            outcome = await self.executor.run(folder, settings, env, request, exchange, info)
            failed = outcome.error is not None and outcome.status >= 500  # not 422: the same data would be rejected again
        except EngineError as e:  # for example a library that cannot be installed
            outcome, failed = Outcome(e.code, None, {}, b"", e.message, "", 0), False
        response = None
        if outcome.error is None:
            try:
                response = to_response(outcome)
            except ValueError as e:  # the name of a header can have lone surrogates: see Executor.run
                outcome.status, outcome.error = 500, str(e).encode(errors="replace").decode()
        return outcome, response, failed


async def health(request: Request) -> Response:
    return JSONResponse({"ok": True})


def create_engine(data: Path, environments: Path, concurrent: int = 4, waiting: int = 20) -> Starlette:
    """The program that answers the calls and starts the schedules. The console is another one: see `create_console`."""
    engine = Engine(data, environments, concurrent, waiting)

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        scheduler = Scheduler(engine)
        tasks = [asyncio.create_task(work) for work in (engine.leave_state(), scheduler.run())]
        yield
        for task in tasks:
            task.cancel()
        await scheduler.stop()

    return Starlette(routes=[Route("/health", health), Route("/{path:path}", engine)], lifespan=lifespan)
