"""Web console: static files, login and the API to edit, run and publish functions."""

import ast
import hashlib
import hmac
import json
import math
import os
import secrets
import tempfile
import traceback
import warnings
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from importlib import metadata
from pathlib import Path

from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect, Request
from starlette.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from openlambda import drafts, packages
from openlambda.chains import (
    chain_file,
    chains_using,
    check_chain,
    create_chain,
    delete_chain,
    duplicate_chain,
    list_chains,
)
from openlambda.environments import prepare
from openlambda.functions import (
    EngineError,
    Settings,
    draft_folder,
    function_folder,
    parse_settings,
    parse_variables,
    publish,
)
from openlambda.i18n import LANGUAGES, choose_language, language, t
from openlambda.server import Engine, error_response, is_external, save_body

STATIC = Path(__file__).parent / "static"
COOKIE = "openlambda_session"
MIN_PASSWORD = 8
# Monaco needs inline styles, data fonts and workers created from blobs
PAGE_POLICY = (
    "default-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self' data:; "
    "img-src 'self' data: blob:; worker-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)

# no-cache: after an update the browser must not use old files
PAGE_HEADERS = {"content-security-policy": PAGE_POLICY, "cache-control": "no-cache"}


class Access:
    """One password, stored as a hash in data/console.json, and sessions kept in memory."""

    def __init__(self, file: Path):
        self.file = file
        self.sessions: set[str] = set()

    @staticmethod
    def _hash(password: str, salt: bytes) -> str:
        return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()

    def configured(self) -> bool:
        return self.file.exists()

    def logged_in(self, request: Request) -> bool:
        # deleting the file is how a forgotten password is reset: it must also close the sessions
        return self.configured() and request.cookies.get(COOKIE) in self.sessions

    def choose(self, password: str) -> None:
        if len(password) < MIN_PASSWORD:
            raise EngineError(422, t("password.short", count=MIN_PASSWORD))
        salt = secrets.token_bytes(16)
        content = json.dumps({"salt": salt.hex(), "hash": self._hash(password, salt)})
        try:
            # O_EXCL: whoever arrives second cannot replace the password
            descriptor = os.open(self.file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            raise EngineError(409, t("password.chosen")) from None
        with os.fdopen(descriptor, "w") as f:
            f.write(content)
        self.sessions.clear()

    def check(self, password: str) -> None:
        stored = json.loads(self.file.read_text()) if self.configured() else None
        if not stored or not hmac.compare_digest(self._hash(password, bytes.fromhex(stored["salt"])), stored["hash"]):
            raise EngineError(401, t("password.wrong"))

    def open_session(self) -> Response:
        token = secrets.token_urlsafe(32)
        self.sessions.add(token)
        response = Response(status_code=204)
        # limited to /api: functions never receive it
        response.set_cookie(COOKIE, token, path="/api", httponly=True, samesite="strict")
        return response


class Endpoint:
    """Wraps an API handler: checks origin and login, turns results and errors into JSON."""

    def __init__(self, handler: Callable[[Request], Awaitable], access: Access, public: bool):
        self.handler, self.access, self.public = handler, access, public

    async def __call__(self, scope, receive, send):
        response = await self.respond(Request(scope, receive))
        await response(scope, receive, send)

    async def respond(self, request: Request) -> Response:
        language.set(choose_language(request.headers.get("accept-language", "")))
        try:
            if is_external(request.headers):
                raise EngineError(403, t("request.external"))
            if not self.public and not self.access.logged_in(request):
                raise EngineError(401, t("login.required"))
            result = await self.handler(request)
        except EngineError as e:
            return error_response(e.code, e.message)
        except drafts.Conflict as e:
            return error_response(409, str(e), current=e.current)
        except UnicodeEncodeError:
            return error_response(422, t("request.characters"))
        except ValueError as e:
            return error_response(422, str(e))
        except OSError as e:
            traceback.print_exc()
            return error_response(500, t("service.disk", reason=e.strerror))
        except ClientDisconnect:
            return Response(status_code=400)  # nobody will read it
        if isinstance(result, Response):
            return result
        return Response(status_code=204) if result is None else JSONResponse(result)


async def fields(request: Request, **expected) -> list:
    """Reads the named fields from the JSON body, checking their types."""
    try:
        body = json.loads(await request.body())
    except ValueError:
        raise EngineError(400, t("request.not_json")) from None
    if not isinstance(body, dict):
        raise EngineError(400, t("request.not_object"))
    for name, kind in expected.items():
        if name not in body or not isinstance(body[name], kind):
            raise EngineError(400, t("request.field", name=name))
    return [body[name] for name in expected]


def syntax_error(text: str) -> dict | None:
    try:
        with warnings.catch_warnings(action="ignore"):
            ast.parse(text)
    except SyntaxError as e:
        return {"line": e.lineno or 1, "column": e.offset or 1, "message": e.msg}
    except (ValueError, RecursionError, MemoryError) as e:  # null bytes, extreme nesting
        return {"line": 1, "column": 1, "message": str(e) or type(e).__name__}
    return None


def saved_tests(folder: Path) -> list[dict]:
    found = []
    for file in drafts.list_files(folder):
        if file["path"].endswith(".json"):
            state = drafts.read(folder, file["path"])
            found.append({"name": file["path"].removesuffix(".json"), "text": state["text"], "fingerprint": state["fingerprint"]})
    return found


class ConsoleFiles(StaticFiles):
    def file_response(self, *args, **kwargs) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers.update(PAGE_HEADERS)
        return response


async def zip_response(name: str, write: Callable) -> Response:
    """Sends the zip that `write(file)` produces."""
    file = tempfile.TemporaryFile()  # closed at the end of the response
    try:
        await run_in_threadpool(write, file)
        size = file.tell()
        file.seek(0)
    except BaseException:
        file.close()
        raise

    def chunks():
        with file:
            while chunk := file.read(256 * 1024):
                yield chunk

    headers = {"content-disposition": f'attachment; filename="{name}.zip"', "content-length": str(size)}
    return StreamingResponse(chunks(), media_type="application/zip", headers=headers)


async def read_package(request: Request, read: Callable) -> object:
    """Passes the zip in the body of the request to `read(file)`."""
    with tempfile.TemporaryDirectory(prefix="openlambda-") as folder:
        path = Path(folder) / "package.zip"
        await save_body(request, path, packages.MAX_ZIP_MB)
        with path.open("rb") as file:
            return await run_in_threadpool(read, file)


def console_routes(engine: Engine) -> list[Route | Mount]:
    data = engine.data
    access = Access(data / "console.json")
    routes = []

    def api(method: str | None, path: str, public: bool = False):
        def register(handler):
            methods = [method] if method else None
            routes.append(Route(f"/api{path}", Endpoint(handler, access, public), methods=methods))
            return handler

        return register

    def tests_folder(request: Request) -> Path:
        name = request.path_params["name"]
        if request.url.path.startswith("/api/chains/"):
            return chain_file(data, name).parent / "tests" / name
        return function_folder(data, name) / "tests"

    @api("GET", "/status", public=True)
    async def status(request):
        return {"configured": access.configured(), "logged_in": access.logged_in(request), "version": metadata.version("openlambda")}

    @api("GET", "/languages", public=True)
    async def languages(request):
        return {code: texts["language.name"] for code, texts in LANGUAGES.items()}

    @api("POST", "/password", public=True)
    async def choose_password(request):
        [password] = await fields(request, password=str)
        access.choose(password)
        return access.open_session()

    @api("POST", "/login", public=True)
    async def login(request):
        [password] = await fields(request, password=str)
        access.check(password)
        return access.open_session()

    @api("POST", "/logout")
    async def logout(request):
        access.sessions.discard(request.cookies.get(COOKIE))

    @api("GET", "/functions")
    async def list_functions(request):
        return drafts.list_functions(data)

    @api("POST", "/functions")
    async def create(request):
        name, template = await fields(request, name=str, template=str)
        drafts.create(data, name, template)
        return JSONResponse({"name": name}, 201)

    @api("DELETE", "/functions/{name}")
    async def delete_function(request):
        name = request.path_params["name"]
        if used := chains_using(data, name):
            raise EngineError(409, t("function.in_use", name=name, chains=", ".join(used)))
        drafts.delete_function(data, name)

    @api("POST", "/functions/{name}/duplicate")
    async def duplicate(request):
        [name] = await fields(request, name=str)
        drafts.duplicate_function(data, request.path_params["name"], name)
        return JSONResponse({"name": name}, 201)

    @api("GET", "/functions/{name}/package")
    async def download_function(request):
        name, options = request.path_params["name"], request.query_params
        function_folder(data, name)
        calls = engine.call_log.all(name) if "logs" in options else None
        history, values = "history" in options, "values" in options
        return await zip_response(name, lambda file: packages.export_function(data, name, file, calls, history, values))

    @api("GET", "/packages/template")
    async def download_template(request):
        return await zip_response(t("package.example"), packages.export_template)

    @api("POST", "/packages/inspect")
    async def inspect_package(request):
        return await read_package(request, lambda file: packages.inspect_package(data, file))

    @api("POST", "/packages")
    async def import_package(request):
        return await read_package(request, lambda file: packages.import_package(data, file))

    @api("GET", "/functions/{name}")
    async def detail(request):
        name = request.path_params["name"]
        draft, folder = draft_folder(data, name), function_folder(data, name)
        files = drafts.list_files(draft)
        try:
            settings, error = parse_settings(drafts.read(draft, "function.yaml")["text"] or ""), None
        except EngineError:  # the file is optional
            settings, error = Settings(), None
        except ValueError as e:
            settings, error = Settings(), str(e)
        variables = {"text": "", "fingerprint": None}
        if (folder / "variables.env").exists():
            try:
                variables = drafts.read(folder, "variables.env")
            except EngineError:  # a link to the outside: the function can use it, the console cannot edit it
                variables = {"text": None, "fingerprint": None}
        return {
            "name": name,
            "active": next((v["version"] for v in drafts.list_versions(data, name) if v["active"]), None),
            "files": files,
            "settings": {
                "values": asdict(settings),
                "error": error,
                "fingerprint": next((f["fingerprint"] for f in files if f["path"] == "function.yaml"), None),
            },
            "variables": variables,
            "tests": saved_tests(folder / "tests"),
            "versions": drafts.list_versions(data, name),
            "stash": drafts.list_stash(data, name),
        }

    @api("GET", "/functions/{name}/files/{path:path}")
    async def read_file(request):
        return drafts.read(draft_folder(data, request.path_params["name"]), request.path_params["path"])

    @api("PUT", "/functions/{name}/files/{path:path}")
    async def write_file(request):
        text, fingerprint = await fields(request, text=str, fingerprint=str | None)
        folder = draft_folder(data, request.path_params["name"])
        return drafts.write(folder, request.path_params["path"], text, fingerprint)

    @api("DELETE", "/functions/{name}/files/{path:path}")
    async def delete_file(request):
        [fingerprint] = await fields(request, fingerprint=str)
        drafts.delete(draft_folder(data, request.path_params["name"]), request.path_params["path"], fingerprint)

    @api("PUT", "/functions/{name}/settings")
    async def write_settings(request):
        values, fingerprint = await fields(request, values=dict, fingerprint=str | None)
        return drafts.update_settings(draft_folder(data, request.path_params["name"]), values, fingerprint)

    @api("PUT", "/functions/{name}/variables")
    async def write_variables(request):
        text, fingerprint = await fields(request, text=str, fingerprint=str | None)
        parse_variables(text)
        return drafts.write(function_folder(data, request.path_params["name"]), "variables.env", text, fingerprint)

    @api("PUT", "/functions/{name}/tests/{test}")
    @api("PUT", "/chains/{name}/tests/{test}")
    async def write_test(request):
        text, fingerprint = await fields(request, text=str, fingerprint=str | None)
        json.loads(text)
        return drafts.write(tests_folder(request), f"{request.path_params['test']}.json", text, fingerprint)

    @api("DELETE", "/functions/{name}/tests/{test}")
    @api("DELETE", "/chains/{name}/tests/{test}")
    async def delete_test(request):
        [fingerprint] = await fields(request, fingerprint=str)
        drafts.delete(tests_folder(request), f"{request.path_params['test']}.json", fingerprint)

    @api(None, "/functions/{name}/run{path:path}")
    async def run(request):
        path = request.path_params["path"]
        if path and not path.startswith("/"):
            raise EngineError(404, t("address.not_found"))
        return await engine.handle(request, request.path_params["name"], path, draft=True)

    @api("POST", "/functions/{name}/publish")
    async def publish_draft(request):
        name = request.path_params["name"]
        await prepare(engine.executor.environments, draft_folder(data, name))
        return {"version": publish(data, name)}

    @api("POST", "/functions/{name}/restore")
    async def restore(request):
        [version] = await fields(request, version=str)
        drafts.restore(data, request.path_params["name"], version)

    @api("POST", "/functions/{name}/load")
    async def load_draft(request):
        [side] = await fields(request, side=str)
        return drafts.load_draft(data, request.path_params["name"], side)

    @api("POST", "/functions/{name}/stash")
    async def stash_draft(request):
        [label] = await fields(request, label=str)
        return JSONResponse({"id": drafts.stash_draft(data, request.path_params["name"], label)}, 201)

    @api("DELETE", "/functions/{name}/stash/{id}")
    async def delete_stash(request):
        drafts.delete_stash(data, request.path_params["name"], request.path_params["id"])

    @api("GET", "/functions/{name}/diff/{before}/{after}")
    async def diff(request):
        """Each side is "draft", the number of a version or the id of a draft kept aside."""
        folders = [drafts.side_folder(data, request.path_params["name"], request.path_params[side]) for side in ("before", "after")]
        return await run_in_threadpool(drafts.compare, *folders)

    @api("GET", "/functions/{name}/calls")
    async def calls(request):
        function_folder(data, request.path_params["name"])
        return engine.call_log.recent(request.path_params["name"])

    @api("GET", "/chains")
    async def chains(request):
        return list_chains(data)

    @api("POST", "/chains")
    async def new_chain(request):
        [name] = await fields(request, name=str)
        create_chain(data, name)
        return JSONResponse({"name": name}, 201)

    @api("DELETE", "/chains/{name}")
    async def remove_chain(request):
        delete_chain(data, request.path_params["name"])

    @api("POST", "/chains/{name}/duplicate")
    async def copy_chain(request):
        [name] = await fields(request, name=str)
        duplicate_chain(data, request.path_params["name"], name)
        return JSONResponse({"name": name}, 201)

    @api("GET", "/dashboard")
    async def dashboard(request):
        """The page chooses where each column of the chart starts, because only it knows the local time."""
        try:
            edges = [float(edge) for edge in request.query_params.getlist("edge")]
        except ValueError:
            edges = []
        if not 1 <= len(edges) <= 100 or not all(math.isfinite(e) for e in edges) or edges != sorted(edges):
            raise EngineError(400, t("request.field", name="edge"))
        names = {f["name"] for f in drafts.list_functions(data)} | {f"chains/{c['name']}" for c in list_chains(data)}
        return engine.call_log.stats(names, edges, "tests" in request.query_params)

    @api("GET", "/monitor")
    async def monitor(request):
        return engine.monitor.live()

    @api("GET", "/monitor/disk")
    async def disk(request):
        return await run_in_threadpool(engine.monitor.disk)

    # The page treats a chain like a function with one file, without draft and versions

    @api("GET", "/chains/{name}")
    async def chain_detail(request):
        file = chain_file(data, request.path_params["name"])
        state = drafts.read(file.parent, file.name)
        return {
            "name": file.stem,
            "active": None,
            "files": [{"path": file.name, "fingerprint": state["fingerprint"]}],
            "tests": saved_tests(tests_folder(request)),
            "versions": [],
        }

    def requested_chain_file(request) -> Path:
        file = chain_file(data, request.path_params["name"])
        if request.path_params["path"] != file.name:
            raise EngineError(404, t("chain.single_file"))
        return file

    @api("GET", "/chains/{name}/files/{path:path}")
    async def read_chain_file(request):
        file = requested_chain_file(request)
        return drafts.read(file.parent, file.name)

    @api("PUT", "/chains/{name}/files/{path:path}")
    async def write_chain_file(request):
        text, fingerprint = await fields(request, text=str, fingerprint=str | None)
        file = requested_chain_file(request)
        check_chain(data, text)
        return drafts.write(file.parent, file.name, text, fingerprint)

    @api(None, "/chains/{name}/run{path:path}")
    async def run_chain(request):
        name, path = request.path_params["name"], request.path_params["path"]
        if path and not path.startswith("/"):
            raise EngineError(404, t("address.not_found"))
        return await engine.handle(request, "chains", f"/{name}{path}", draft=True)

    @api("GET", "/chains/{name}/calls")
    async def chain_calls(request):
        file = chain_file(data, request.path_params["name"])
        return engine.call_log.recent(f"chains/{file.stem}")

    @api("GET", "/calls/{id}")
    async def call(request):
        found = engine.call_log.get(request.path_params["id"])
        if found is None:
            raise EngineError(404, t("call.not_found"))
        return found

    @api("POST", "/syntax")
    async def syntax(request):
        [text] = await fields(request, text=str)
        return {"error": syntax_error(text)}

    async def page(request):
        return FileResponse(STATIC / "index.html", headers=PAGE_HEADERS)

    async def to_page(request):
        return RedirectResponse("/console")

    routes += [Route("/console", page), Route("/console/", to_page), Route("/", to_page)]
    routes += [Mount("/console", ConsoleFiles(directory=STATIC, check_dir=False))]
    return routes
