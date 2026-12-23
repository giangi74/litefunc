"""HTTP service: checks the request, passes it to the function and returns the result."""

import re
import shutil
import tempfile
import time
import traceback
import uuid
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from starlette.applications import Starlette
from starlette.datastructures import Headers, UploadFile
from starlette.exceptions import HTTPException
from starlette.formparsers import MultiPartException
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from openlambda.call_log import CallLog
from openlambda.executor import Executor, FunctionRequest, Outcome
from openlambda.functions import (
    EngineError,
    active_version,
    draft_folder,
    function_folder,
    read_settings,
    read_variables,
)

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
# The console shares this address: without it, a page produced by a function could use the console
# API with the user's session. A function that serves a whole web app can set its own policy.
SANDBOX = "sandbox allow-scripts allow-forms allow-modals allow-popups allow-downloads"
# handled by the server: repeating them would produce an invalid HTTP response
IGNORED = {"content-length", "transfer-encoding", "connection"}


def is_external(headers: Headers) -> bool:
    """True if the request comes from another web page or uses a non-local host name.

    The Host check stops DNS rebinding: a site whose name is made to point to 127.0.0.1.
    """
    host = headers.get("host", "")
    try:
        if urlsplit(f"//{host}").hostname not in LOCAL_HOSTS:
            return True
    except ValueError:
        return True
    if headers.get("origin", f"http://{host}") != f"http://{host}":
        return True
    return headers.get("sec-fetch-site", "none") not in ("none", "same-origin")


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
    too_large = EngineError(413, f"la richiesta supera {max_mb} MB")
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
                        add_value(files, key, {"path": str(path), "name": value.filename, "type": value.content_type})
            except (HTTPException, MultiPartException) as e:
                raise EngineError(400, f"modulo malformato: {getattr(e, 'detail', e)}") from e
    return files


def to_response(outcome: Outcome) -> Response:
    """ValueError if the function set a header that HTTP does not allow."""
    headers = {"content-security-policy": SANDBOX}
    if outcome.type:
        headers["content-type"] = outcome.type
    headers |= {k.lower(): v.strip(" \t") for k, v in outcome.headers.items() if k.lower() not in IGNORED}
    for name, value in headers.items():
        if not re.fullmatch(r"[a-z0-9!#$%&'*+.^_`|~-]+", name) or not re.fullmatch(r"[\t\x20-\x7e\xa0-\xff]*", value):
            raise ValueError(f"intestazione della risposta non valida: {name}")
    body = b"" if outcome.status in (204, 304) else outcome.body
    return Response(body, outcome.status, headers)


def error_response(code: int, message: str, **details) -> Response:
    return JSONResponse({"error": {"code": code, "message": message} | details}, code)


class Engine:
    def __init__(self, data: Path, environments: Path, concurrent: int, waiting: int):
        self.data = data.resolve()
        self.executor = Executor(environments, concurrent)
        self.call_log = CallLog(data / "calls.db")
        self.slots = concurrent + waiting

    async def __call__(self, scope, receive, send):
        name, slash, rest = scope["path"].removeprefix("/").partition("/")
        response = await self.handle(Request(scope, receive), name, slash + rest)
        await response(scope, receive, send)

    async def handle(self, request: Request, name: str, path: str, draft: bool = False) -> Response:
        """Runs the active version, or the draft. Every error comes out in the same JSON format."""
        id = uuid.uuid4().hex
        extra = {"x-call-id": id}  # headers added to every response, errors included
        try:
            response = await self._call(request, id, name, path, draft, extra)
        except EngineError as e:
            response = error_response(e.code, e.message, function=name, call=id)
        except ClientDisconnect:
            response = Response(status_code=400)  # nobody will read it
        except Exception:
            traceback.print_exc()
            response = error_response(500, "errore interno del motore: i dettagli sono nel suo log", function=name, call=id)
        response.headers.update(extra)
        return response

    async def _call(self, request: Request, id: str, name: str, path: str, draft: bool, extra: dict) -> Response:
        if is_external(request.headers):
            raise EngineError(403, "richiesta rifiutata: parte da un'altra pagina web")
        if draft:
            version, folder = "draft", draft_folder(self.data, name)
        else:
            version, folder = active_version(self.data, name)
        extra["x-version"] = version
        try:
            settings = read_settings(folder)
            env = read_variables(function_folder(self.data, name) / "variables.env")
        except ValueError as e:
            raise EngineError(500, str(e)) from e
        if request.method not in settings.methods:
            extra["allow"] = ", ".join(settings.methods)
            raise EngineError(405, f"metodo {request.method} non ammesso, usare {extra['allow']}")
        if self.slots <= 0:
            raise EngineError(503, "troppe chiamate in attesa, riprovare tra poco")

        self.slots -= 1
        try:
            with tempfile.TemporaryDirectory(prefix="openlambda-", ignore_cleanup_errors=True) as temporary:
                exchange = Path(temporary).resolve()
                await save_body(request, exchange / "body", settings.max_request)
                params = {}
                for key, value in request.query_params.multi_items():
                    add_value(params, key, value)
                files = await read_form(request, exchange, params, settings.max_request)
                headers = {k: ", ".join(request.headers.getlist(k)) for k in request.headers}
                if draft:
                    headers.pop("cookie", None)  # it holds the console session
                function_request = FunctionRequest(request.method, path, params, headers, files)

                start = time.time()
                try:
                    outcome = await self.executor.run(folder, settings, env, function_request, exchange)
                except EngineError as e:  # for example a library that cannot be installed
                    outcome = Outcome(e.code, None, {}, b"", e.message, "", 0)
        finally:
            self.slots += 1

        if outcome.error is None:
            try:
                response = to_response(outcome)
            except ValueError as e:
                outcome.status, outcome.error = 500, str(e)
        self.call_log.add(id, name, version, start, outcome)
        if outcome.error is not None:
            raise EngineError(outcome.status, outcome.error)
        return response


async def health(request: Request) -> Response:
    return JSONResponse({"ok": True})


def create_app(data: Path, environments: Path, concurrent: int = 4, waiting: int = 20) -> Starlette:
    from openlambda.console import console_routes  # it needs this module

    engine = Engine(data, environments, concurrent, waiting)
    return Starlette(routes=[Route("/health", health), *console_routes(engine), Route("/{path:path}", engine)])
