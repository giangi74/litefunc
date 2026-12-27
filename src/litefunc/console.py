"""Web console: static files, login and the API to edit, run and publish functions."""

import ast
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import tempfile
import time
import traceback
import warnings
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import asdict, replace
from importlib import metadata
from pathlib import Path

from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect, Request
from starlette.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from litefunc import drafts, packages
from litefunc.chains import (
    chain_file,
    chain_text,
    chains_using,
    check_chain,
    create_chain,
    delete_chain,
    duplicate_chain,
    list_chains,
    parse_chain,
)
from litefunc.deployments import (
    Release,
    activate,
    active_version,
    create_deployment,
    create_version,
    delete_deployment,
    delete_version,
    deployments_using,
    describe,
    list_deployments,
    pause,
    read_release,
    resume,
)
from litefunc.environments import publish_draft
from litefunc.functions import (
    EngineError,
    Settings,
    draft_folder,
    function_folder,
    parse_settings,
    parse_variables,
)
from litefunc.i18n import LANGUAGES, choose_language, language, t
from litefunc.overview import activation, deployment_state, deployments_with_pauses, home, overview, tests_using, where_in_service
from litefunc.projects import (
    changed_variables,
    create_group,
    create_project,
    delete_project,
    group_file,
    list_groups,
    list_projects,
    project_folder,
)
from litefunc.schedules import next_run
from litefunc.server import GROUP_HEADER, VERSIONS_HEADER, Engine, error_response, is_external, save_body

STATIC = Path(__file__).parent / "static"
COOKIE = "litefunc_session"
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
    with tempfile.TemporaryDirectory(prefix="litefunc-") as folder:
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

    def project(request: Request) -> Path:
        return project_folder(data, request.path_params["project"])

    def tests_folder(request: Request) -> Path:
        name = request.path_params["name"]
        if request.url.path.split("/")[4] == "chains":  # /api/projects/<project>/chains/...
            return chain_file(project(request), name).parent / "tests" / name
        return function_folder(project(request), name) / "tests"

    def functions_and_versions(folder: Path) -> list[dict]:
        return [
            {"name": f["name"], "versions": [v["version"] for v in drafts.list_versions(folder, f["name"])]}
            for f in drafts.list_functions(folder)
        ]

    def listed(used: list[dict]) -> str:
        return ", ".join(f"{d['name']}/{d['version']}" for d in used)

    @api("GET", "/status", public=True)
    async def status(request):
        return {"configured": access.configured(), "logged_in": access.logged_in(request), "version": metadata.version("litefunc")}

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

    @api("GET", "/home")
    async def projects_overview(request):
        return await run_in_threadpool(home, data, engine.call_log)

    @api("GET", "/projects")
    async def projects(request):
        return list_projects(data)

    @api("POST", "/projects")
    async def new_project(request):
        [name] = await fields(request, name=str)
        create_project(data, name)
        return JSONResponse({"name": name}, 201)

    @api("DELETE", "/projects/{project}")
    async def remove_project(request):
        name = project(request).name
        if used := list_deployments(data, name):
            raise EngineError(409, t("project.in_use", name=name, deployments=", ".join(d["name"] for d in used)))
        delete_project(data, name)

    @api("GET", "/projects/{project}/parts")
    async def parts(request):
        """What a deployment can be made of."""
        folder = project(request)
        chains = {}
        for chain in list_chains(folder):
            with suppress(EngineError):  # it cannot be read: the page of the project shows why
                chains[chain["name"]] = chain_text(folder, chain["name"])
        return {"functions": functions_and_versions(folder), "chains": chains, "variables": list_groups(folder)}

    @api("GET", "/projects/{project}/overview")
    async def project_overview(request):
        return await run_in_threadpool(overview, data, project(request), engine.call_log)

    # ---------- groups of variables ----------

    @api("GET", "/projects/{project}/variables")
    async def groups(request):
        return list_groups(project(request))

    @api("POST", "/projects/{project}/variables")
    async def new_group(request):
        [name] = await fields(request, name=str)
        create_group(project(request), name)
        return JSONResponse({"name": name}, 201)

    def requested_group(request: Request) -> tuple[Path, list[dict]]:
        """The file, and the versions of the deployments that use it."""
        file = group_file(project(request), request.path_params["group"])
        return file, deployments_using(data, project(request).name, group=file.stem)

    @api("GET", "/projects/{project}/variables/{group}")
    async def read_group_file(request):
        file, used = requested_group(request)
        try:
            state = drafts.read(file.parent, file.name)
        except EngineError:  # a link to the outside: the functions can use it, the console cannot edit it
            state = {"text": None, "fingerprint": None}
        tests = await run_in_threadpool(tests_using, project(request), file.stem)
        return {"name": file.stem, "text": state["text"], "fingerprint": state["fingerprint"], "deployments": used, "tests": tests}

    @api("PUT", "/projects/{project}/variables/{group}")
    async def write_group(request):
        file, _ = requested_group(request)
        text, fingerprint = await fields(request, text=str, fingerprint=str)
        parse_variables(text)
        return drafts.write(file.parent, file.name, text, fingerprint)

    @api("POST", "/projects/{project}/variables/{group}/changes")
    async def group_changes(request):
        """What saving a text would do, and to which deployments in service. Only names, never values."""
        file, used = requested_group(request)
        [text] = await fields(request, text=str)
        active = [{"name": d["name"], "version": d["version"]} for d in used if d["active"]]
        return changed_variables(file.read_text(encoding="utf-8", errors="replace"), text) | {"deployments": active}

    @api("DELETE", "/projects/{project}/variables/{group}")
    async def delete_group(request):
        file, used = requested_group(request)
        if used:
            raise EngineError(409, t("group.in_use", name=file.stem, versions=listed(used)))
        file.unlink()

    # ---------- deployments ----------

    @api("GET", "/projects/{project}/deployments")
    async def deployments(request):
        return deployments_with_pauses(data, project(request).name)

    async def requested_parts(request: Request) -> dict:
        functions, chains, variables = await fields(request, functions=dict, chains=dict, variables=str | None)
        return {"functions": functions, "chains": chains, "variables": variables}

    @api("POST", "/projects/{project}/deployments")
    async def new_deployment(request):
        [name] = await fields(request, name=str)
        return JSONResponse({"version": create_deployment(data, project(request).name, name, await requested_parts(request))}, 201)

    @api("GET", "/deployments/{name}")
    async def deployment(request):
        return deployment_state(data, request.path_params["name"], engine.call_log)

    @api("DELETE", "/deployments/{name}")
    async def remove_deployment(request):
        delete_deployment(data, request.path_params["name"])

    @api("PUT", "/deployments/{name}/paused/{function}")
    async def pause_function(request):
        pause(data, request.path_params["name"], request.path_params["function"])

    @api("DELETE", "/deployments/{name}/paused/{function}")
    async def resume_function(request):
        resume(data, request.path_params["name"], request.path_params["function"])

    @api("POST", "/schedule/next")
    async def next_runs(request):
        """The next three starts of a schedule, also before it is saved."""
        cron, timezone = await fields(request, cron=str, timezone=str)
        found = [time.time()]
        for _ in range(3):
            found.append(next_run(cron, timezone, found[-1]))
        return {"next": found[1:]}

    @api("POST", "/deployments/{name}/versions")
    async def new_version(request):
        return JSONResponse({"version": create_version(data, request.path_params["name"], await requested_parts(request))}, 201)

    @api("DELETE", "/deployments/{name}/versions/{version}")
    async def remove_version(request):
        delete_version(data, request.path_params["name"], request.path_params["version"])

    @api("POST", "/deployments/{name}/activate")
    async def activate_version(request):
        """`active` is the version that this one replaces: what the user has read does not hold for another one."""
        name = request.path_params["name"]
        version, active = await fields(request, version=str, active=str | None)
        if active != active_version(data, name):
            raise EngineError(409, t("deployment.changed", name=name))
        activate(data, name, version)

    @api("GET", "/deployments/{name}/versions/{version}/activation")
    async def before_activating(request):
        return activation(data, request.path_params["name"], request.path_params["version"], engine.call_log)

    @api(None, "/deployments/{name}/versions/{version}/run/{target}{path:path}")
    async def run_deployment(request):
        name, version, target, path = (request.path_params[key] for key in ("name", "version", "target", "path"))
        return await engine.handle(request, lambda: replace(read_release(data, name, version), test=True), target, path)

    @api("GET", "/deployments/{name}/calls")
    async def deployment_calls(request):
        return engine.call_log.recent(deployment=describe(data, request.path_params["name"])["name"])

    # ---------- functions ----------

    @api("GET", "/projects/{project}/functions")
    async def list_functions(request):
        return drafts.list_functions(project(request))

    @api("POST", "/projects/{project}/functions")
    async def create(request):
        name, template = await fields(request, name=str, template=str)
        drafts.create(project(request), name, template)
        return JSONResponse({"name": name}, 201)

    @api("DELETE", "/projects/{project}/functions/{name}")
    async def delete_function(request):
        name = request.path_params["name"]
        if used := chains_using(project(request), name):
            raise EngineError(409, t("function.in_use", name=name, chains=", ".join(used)))
        if used := deployments_using(data, project(request).name, function=name):
            raise EngineError(409, t("function.deployed", name=name, versions=listed(used)))
        drafts.delete_function(project(request), name)

    @api("POST", "/projects/{project}/functions/{name}/duplicate")
    async def duplicate(request):
        [name] = await fields(request, name=str)
        drafts.duplicate_function(project(request), request.path_params["name"], name)
        return JSONResponse({"name": name}, 201)

    @api("GET", "/projects/{project}/functions/{name}/package")
    async def download_function(request):
        name, options = request.path_params["name"], request.query_params
        function_folder(project(request), name)
        calls = engine.call_log.all(name, request.path_params["project"]) if "logs" in options else None
        return await zip_response(name, lambda file: packages.export_function(project(request), name, file, calls, "history" in options))

    @api("GET", "/packages/template")
    async def download_template(request):
        return await zip_response(t("package.example"), packages.export_template)

    @api("POST", "/projects/{project}/packages/inspect")
    async def inspect_package(request):
        return await read_package(request, lambda file: packages.inspect_package(project(request), file))

    @api("POST", "/projects/{project}/packages")
    async def import_package(request):
        return await read_package(request, lambda file: packages.import_package(project(request), file))

    @api("GET", "/projects/{project}/functions/{name}")
    async def detail(request):
        name = request.path_params["name"]
        draft, folder = draft_folder(project(request), name), function_folder(project(request), name)
        files = drafts.list_files(draft)
        try:
            settings, error = parse_settings(drafts.read(draft, "function.yaml")["text"] or ""), None
        except EngineError:  # the file is optional
            settings, error = Settings(), None
        except ValueError as e:
            settings, error = Settings(), str(e)
        versions = drafts.list_versions(project(request), name)
        return {
            "name": name,
            "latest": versions[0]["version"] if versions else None,
            "files": files,
            "settings": {
                "values": asdict(settings),
                "error": error,
                "fingerprint": next((f["fingerprint"] for f in files if f["path"] == "function.yaml"), None),
            },
            "tests": saved_tests(folder / "tests"),
            "versions": versions,
            "stash": drafts.list_stash(project(request), name),
            "deployments": where_in_service(data, project(request).name, "functions", name),
        }

    @api("GET", "/projects/{project}/functions/{name}/files/{path:path}")
    async def read_file(request):
        return drafts.read(draft_folder(project(request), request.path_params["name"]), request.path_params["path"])

    @api("PUT", "/projects/{project}/functions/{name}/files/{path:path}")
    async def write_file(request):
        text, fingerprint = await fields(request, text=str, fingerprint=str | None)
        folder = draft_folder(project(request), request.path_params["name"])
        return drafts.write(folder, request.path_params["path"], text, fingerprint)

    @api("DELETE", "/projects/{project}/functions/{name}/files/{path:path}")
    async def delete_file(request):
        [fingerprint] = await fields(request, fingerprint=str)
        drafts.delete(draft_folder(project(request), request.path_params["name"]), request.path_params["path"], fingerprint)

    @api("PUT", "/projects/{project}/functions/{name}/settings")
    async def write_settings(request):
        values, fingerprint = await fields(request, values=dict, fingerprint=str | None)
        return drafts.update_settings(draft_folder(project(request), request.path_params["name"]), values, fingerprint)

    @api("PUT", "/projects/{project}/functions/{name}/tests/{test}")
    @api("PUT", "/projects/{project}/chains/{name}/tests/{test}")
    async def write_test(request):
        text, fingerprint = await fields(request, text=str, fingerprint=str | None)
        json.loads(text)
        return drafts.write(tests_folder(request), f"{request.path_params['test']}.json", text, fingerprint)

    @api("DELETE", "/projects/{project}/functions/{name}/tests/{test}")
    @api("DELETE", "/projects/{project}/chains/{name}/tests/{test}")
    async def delete_test(request):
        [fingerprint] = await fields(request, fingerprint=str)
        drafts.delete(tests_folder(request), f"{request.path_params['test']}.json", fingerprint)

    @api(None, "/projects/{project}/functions/{name}/run{path:path}")
    async def run(request):
        path = request.path_params["path"]
        if path and not path.startswith("/"):
            raise EngineError(404, t("address.not_found"))
        name = request.path_params["name"]
        trial = Release(project(request).name, {name: "draft"}, variables=request.headers.get(GROUP_HEADER), test=True)
        return await engine.handle(request, lambda: trial, name, path)

    @api("POST", "/projects/{project}/functions/{name}/publish")
    async def publish(request):
        return {"version": await publish_draft(engine.executor.environments, project(request), request.path_params["name"])}

    @api("POST", "/projects/{project}/functions/{name}/load")
    async def load_draft(request):
        [side] = await fields(request, side=str)
        return drafts.load_draft(project(request), request.path_params["name"], side)

    @api("POST", "/projects/{project}/functions/{name}/stash")
    async def stash_draft(request):
        [label] = await fields(request, label=str)
        return JSONResponse({"id": drafts.stash_draft(project(request), request.path_params["name"], label)}, 201)

    @api("DELETE", "/projects/{project}/functions/{name}/stash/{id}")
    async def delete_stash(request):
        drafts.delete_stash(project(request), request.path_params["name"], request.path_params["id"])

    @api("GET", "/projects/{project}/functions/{name}/diff/{before}/{after}")
    async def diff(request):
        """Each side is "draft", the number of a version or the id of a draft kept aside."""
        folders = [drafts.side_folder(project(request), request.path_params["name"], request.path_params[side]) for side in ("before", "after")]
        return await run_in_threadpool(drafts.compare, *folders)

    @api("GET", "/projects/{project}/functions/{name}/calls")
    async def calls(request):
        function_folder(project(request), request.path_params["name"])
        return engine.call_log.recent(request.path_params["name"], project=request.path_params["project"])

    @api("GET", "/projects/{project}/chains")
    async def chains(request):
        return list_chains(project(request))

    @api("POST", "/projects/{project}/chains")
    async def new_chain(request):
        [name] = await fields(request, name=str)
        create_chain(project(request), name)
        return JSONResponse({"name": name}, 201)

    @api("DELETE", "/projects/{project}/chains/{name}")
    async def remove_chain(request):
        delete_chain(project(request), request.path_params["name"])

    @api("POST", "/projects/{project}/chains/{name}/duplicate")
    async def copy_chain(request):
        [name] = await fields(request, name=str)
        duplicate_chain(project(request), request.path_params["name"], name)
        return JSONResponse({"name": name}, 201)

    @api("GET", "/projects/{project}/dashboard")
    async def dashboard(request):
        """The page chooses where each column of the chart starts, because only it knows the local time."""
        try:
            edges = [float(edge) for edge in request.query_params.getlist("edge")]
        except ValueError:
            edges = []
        if not 1 <= len(edges) <= 100 or not all(math.isfinite(e) for e in edges) or edges != sorted(edges):
            raise EngineError(400, t("request.field", name="edge"))
        folder = project(request)
        deployments = {d["name"] for d in list_deployments(data, folder.name)}
        names = {f["name"] for f in drafts.list_functions(folder)} | {f"chains/{c['name']}" for c in list_chains(folder)}
        return engine.call_log.stats(folder.name, deployments, names, edges, "tests" in request.query_params)

    @api("GET", "/monitor")
    async def monitor(request):
        return engine.monitor.live()

    @api("GET", "/monitor/disk")
    async def disk(request):
        return await run_in_threadpool(engine.monitor.disk)

    # The page treats a chain like a function with one file, without draft and versions

    @api("GET", "/projects/{project}/chains/{name}")
    async def chain_detail(request):
        file = chain_file(project(request), request.path_params["name"])
        state = drafts.read(file.parent, file.name)
        try:
            used = dict.fromkeys(step.function for step in parse_chain(state["text"] or ""))
        except ValueError:  # the page opens the file so that it can be fixed
            used = {}
        existing = {f["name"]: f for f in functions_and_versions(project(request))}
        return {
            "name": file.stem,
            "latest": None,
            "files": [{"path": file.name, "fingerprint": state["fingerprint"]}],
            "tests": saved_tests(tests_folder(request)),
            "versions": [],
            "functions": [existing[name] for name in used if name in existing],
            "deployments": where_in_service(data, project(request).name, "chains", file.stem, state["text"]),
        }

    def requested_chain_file(request) -> Path:
        file = chain_file(project(request), request.path_params["name"])
        if request.path_params["path"] != file.name:
            raise EngineError(404, t("chain.single_file"))
        return file

    @api("GET", "/projects/{project}/chains/{name}/files/{path:path}")
    async def read_chain_file(request):
        file = requested_chain_file(request)
        return drafts.read(file.parent, file.name)

    @api("PUT", "/projects/{project}/chains/{name}/files/{path:path}")
    async def write_chain_file(request):
        text, fingerprint = await fields(request, text=str, fingerprint=str | None)
        file = requested_chain_file(request)
        check_chain(project(request), text)
        return drafts.write(file.parent, file.name, text, fingerprint)

    @api(None, "/projects/{project}/chains/{name}/run{path:path}")
    async def run_chain(request):
        name, path = request.path_params["name"], request.path_params["path"]
        if path and not path.startswith("/"):
            raise EngineError(404, t("address.not_found"))
        text = chain_file(project(request), name).read_text(encoding="utf-8")

        def load() -> Release:
            chosen = dict(re.findall(r"([^\s,=]+)=([^\s,=]+)", request.headers.get(VERSIONS_HEADER, "")))
            try:
                functions = {step.function: chosen.get(step.function, "draft") for step in parse_chain(text)}
            except ValueError:  # the engine explains what is wrong
                functions = {}
            return Release(project(request).name, functions, {name: text}, request.headers.get(GROUP_HEADER), test=True)

        return await engine.handle(request, load, name, path)

    @api("GET", "/projects/{project}/chains/{name}/calls")
    async def chain_calls(request):
        file = chain_file(project(request), request.path_params["name"])
        return engine.call_log.recent(f"chains/{file.stem}", project=request.path_params["project"])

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
