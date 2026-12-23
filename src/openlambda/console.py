"""Web console: static files, login and the API to edit, run and publish functions."""

import ast
import hashlib
import hmac
import json
import os
import secrets
import traceback
import warnings
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from pathlib import Path

from starlette.requests import ClientDisconnect, Request
from starlette.responses import FileResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from openlambda import drafts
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
from openlambda.server import Engine, error_response, is_external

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
            raise EngineError(422, f"la password deve avere almeno {MIN_PASSWORD} caratteri")
        salt = secrets.token_bytes(16)
        content = json.dumps({"salt": salt.hex(), "hash": self._hash(password, salt)})
        try:
            # O_EXCL: whoever arrives second cannot replace the password
            descriptor = os.open(self.file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            raise EngineError(409, "la password è già stata scelta") from None
        with os.fdopen(descriptor, "w") as f:
            f.write(content)
        self.sessions.clear()

    def check(self, password: str) -> None:
        stored = json.loads(self.file.read_text()) if self.configured() else None
        if not stored or not hmac.compare_digest(self._hash(password, bytes.fromhex(stored["salt"])), stored["hash"]):
            raise EngineError(401, "password errata")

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
        try:
            if is_external(request.headers):
                raise EngineError(403, "richiesta rifiutata: parte da un'altra pagina web")
            if not self.public and not self.access.logged_in(request):
                raise EngineError(401, "serve l'accesso alla console")
            result = await self.handler(request)
        except EngineError as e:
            return error_response(e.code, e.message)
        except drafts.Conflict as e:
            return error_response(409, str(e), current=e.current)
        except UnicodeEncodeError:
            return error_response(422, "il testo contiene caratteri che non si possono salvare")
        except ValueError as e:
            return error_response(422, str(e))
        except OSError as e:
            traceback.print_exc()
            return error_response(500, f"operazione sul disco non riuscita: {e.strerror}")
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
        raise EngineError(400, "il corpo della richiesta non è JSON valido") from None
    if not isinstance(body, dict):
        raise EngineError(400, "il corpo della richiesta deve essere un oggetto JSON")
    for name, kind in expected.items():
        if name not in body or not isinstance(body[name], kind):
            raise EngineError(400, f"campo mancante o errato: {name}")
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


class ConsoleFiles(StaticFiles):
    def file_response(self, *args, **kwargs) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers.update(PAGE_HEADERS)
        return response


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

    @api("GET", "/status", public=True)
    async def status(request):
        return {"configured": access.configured(), "logged_in": access.logged_in(request)}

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
        tests = drafts.list_files(folder / "tests")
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
            "tests": [
                {"name": t["path"].removesuffix(".json"), "text": state["text"], "fingerprint": state["fingerprint"]}
                for t in tests
                if t["path"].endswith(".json") and (state := drafts.read(folder / "tests", t["path"]))
            ],
            "versions": drafts.list_versions(data, name),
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
    async def write_test(request):
        text, fingerprint = await fields(request, text=str, fingerprint=str | None)
        json.loads(text)
        folder = function_folder(data, request.path_params["name"]) / "tests"
        return drafts.write(folder, f"{request.path_params['test']}.json", text, fingerprint)

    @api("DELETE", "/functions/{name}/tests/{test}")
    async def delete_test(request):
        [fingerprint] = await fields(request, fingerprint=str)
        folder = function_folder(data, request.path_params["name"]) / "tests"
        drafts.delete(folder, f"{request.path_params['test']}.json", fingerprint)

    @api(None, "/functions/{name}/run{path:path}")
    async def run(request):
        path = request.path_params["path"]
        if path and not path.startswith("/"):
            raise EngineError(404, "indirizzo inesistente")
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

    @api("GET", "/functions/{name}/diff/{version}")
    async def diff(request):
        name = request.path_params["name"]
        return drafts.compare(drafts.version_folder(data, name, request.path_params["version"]), draft_folder(data, name))

    @api("GET", "/functions/{name}/calls")
    async def calls(request):
        function_folder(data, request.path_params["name"])
        return engine.call_log.recent(request.path_params["name"])

    @api("GET", "/calls/{id}")
    async def call(request):
        found = engine.call_log.get(request.path_params["id"])
        if found is None:
            raise EngineError(404, "la chiamata non è nel registro")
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
