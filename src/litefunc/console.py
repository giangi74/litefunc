"""Web console: static files, login and the API to edit, run and publish functions."""

import ast
import asyncio
import json
import math
import re
import sqlite3
import tempfile
import time
import traceback
import uuid
import warnings
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict, replace
from importlib import metadata
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect, Request
from starlette.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from litefunc import actions, drafts, metrics, packages, recordings
from litefunc.chains import (
    chain_file,
    chain_text,
    chains_using,
    check_chain,
    create_chain,
    delete_chain,
    duplicate_chain,
    is_public,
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
    deployment_project,
    deployments_using,
    describe,
    list_deployments,
    losses,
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
    is_valid_name,
    parse_settings,
    parse_variables,
    wrong_line,
)
from litefunc.i18n import LANGUAGES, choose_language, language, t
from litefunc.libraries import clean, unused
from litefunc.monitor import EVERY
from litefunc.options import LOG_DAYS
from litefunc.overview import (
    activation,
    deployment_state,
    deployments_with_pauses,
    home,
    overview,
    starting_by_themselves,
    tests_using,
    where_in_service,
)
from litefunc.projects import (
    changed_variables,
    compared,
    covering,
    create_group,
    create_project,
    create_variables,
    delete_project,
    group_file,
    group_text,
    list_groups,
    list_projects,
    list_variables,
    members,
    project_folder,
    read_variables,
    results,
    users_of,
    variables_file,
)
from litefunc.sandbox import Isolation, isolation
from litefunc.schedules import next_run
from litefunc.server import VARIABLES_HEADER, VERSIONS_HEADER, Engine, error_response, health, save_body
from litefunc.state import in_force, read_state, silent_since
from litefunc.tokens import TOKEN_HEADER, Token

STATIC = Path(__file__).parent / "static"
# Monaco needs inline styles, data fonts and workers created from blobs
PAGE_POLICY = (
    "default-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self' data:; "
    "img-src 'self' data: blob:; worker-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)

# no-cache: after an update the browser must not use old files
PAGE_HEADERS = {"content-security-policy": PAGE_POLICY, "cache-control": "no-cache"}

# What an operation asks of a token
NEEDS = {
    "anyone",  # nothing: the token is not even looked at
    "token",  # to be valid
    "management",  # to be a management one
    "publish",  # deploy on the project, or on one of its deployments
    "read", "deploy", "secrets", "write", "monitor",  # that permission, where the operation acts
}  # fmt: skip


def allowed(request: Request, permission: str, project: str | None = None, deployment: str | None = None) -> bool:
    return request.state.token.allows(permission, project, deployment)


def caller(request: Request) -> tuple[str, str]:
    """Who is trying a function, for the log."""
    return request.state.token.id, request.state.token.name


class Endpoint:
    """Wraps an API handler: checks who is asking, turns results and errors into JSON, records the action."""

    def __init__(self, handler: Callable[[Request], Awaitable], engine: Engine, path: str, needs: str, action: str | None = None):
        self.handler, self.engine, self.path, self.needs, self.action = handler, engine, path, needs, action

    async def __call__(self, scope, receive, send):
        response = await self.respond(Request(scope, receive))
        await response(scope, receive, send)

    async def respond(self, request: Request) -> Response:
        """The row of an action is written before its answer goes out, and also if an unexpected error leaves none."""
        response = None
        try:
            response = await self.answer(request)
            return response
        finally:
            if self.action and hasattr(request.state, "token") and not getattr(request.state, "nothing_done", False):
                await run_in_threadpool(self.record, request, response)

    def record(self, request: Request, response: Response | None) -> None:
        """An operation that has more to say, once it has succeeded, leaves it in `request.state.detail`. A trial has its call."""
        given, state = request.path_params, request.state
        actions.add(
            self.engine.data, self.action, response.status_code if response else 500, token=state.token, project=state.project,
            target=next((given[key] for key in ("name", "id") if key in given), None),
            detail=getattr(state, "detail", None) or (response.headers.get("x-call-id") if response else None),
        )  # fmt: skip

    async def answer(self, request: Request) -> Response:
        self.engine.refresh()  # someone may have changed the file by hand: what is shown, or saved, starts from there
        language.set(choose_language(request.headers.get("accept-language", ""), self.engine.options.language))
        try:
            self.authorize(request)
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

    def authorize(self, request: Request) -> None:
        """EngineError if who is asking cannot use the operation. Leaves the token in `request.state.token`."""
        if self.needs == "anyone":
            return
        secret = request.headers.get(TOKEN_HEADER)
        if secret is None:
            raise EngineError(401, t("token.missing"))
        token = request.state.token = self.engine.tokens.check(secret)
        if self.action:
            request.state.project = self.project(request)  # now: a deployment that has been deleted does not say it any more
        if self.needs == "token":
            return
        if self.needs == "management":
            if token.type != "management":
                raise EngineError(403, t("access.management"))
        elif self.needs == "publish":
            if not token.releases(project := request.path_params["project"]):
                raise EngineError(403, t("access.project", permission="deploy", project=project))
        elif not token.allows(self.needs):  # with it on every project, whose it is does not matter
            project, deployment, refusal = self.place(request)
            if not token.allows(self.needs, project, deployment):
                raise EngineError(403, refusal)

    def project(self, request: Request) -> str | None:
        """Where an action happens, for its row."""
        given = request.path_params
        with suppress(Exception):  # whatever is wrong with the files, the operation answers as if nobody had asked
            if self.path.startswith("/deployments/{name}"):
                return deployment_project(self.engine.data, given["name"])
            if self.path.startswith("/calls/{id}"):
                return logged_call(self.engine, given["id"])["project"]
        return given.get("project")

    def place(self, request: Request) -> tuple[str | None, str | None, str]:
        """The project and the deployment an operation is about, and the answer without the permission. No project means all of them."""
        given, permission = request.path_params, self.needs
        if "project" in given:
            return given["project"], None, t("access.project", permission=permission, project=given["project"])
        if self.path.startswith("/deployments/{name}"):
            return owner(self.engine.data, given["name"]), given["name"], t("access.deployment", permission=permission)
        if self.path == "/calls/{id}" and (project := logged_call(self.engine, given["id"])["project"]) is not None:
            return project, None, t("access.call", permission=permission)
        return None, None, t("access.everywhere", permission=permission)


def owner(data: Path, deployment: str) -> str:
    """The project of a deployment, for a token that may have nothing to do with it."""
    try:
        return deployment_project(data, deployment)
    except EngineError as e:
        if e.code == 404:
            raise
        traceback.print_exc()  # only here: the message can show some of the file, and nobody knows whose it is
        raise EngineError(500, t("service.failed")) from None


def asked_time(request: Request, name: str) -> float | None:
    try:
        found = float(request.query_params[name]) if name in request.query_params else None
    except ValueError:
        found = math.nan
    if found is not None and not math.isfinite(found):
        raise EngineError(400, t("request.field", name=name))
    return found


def asked_calls(request: Request) -> dict:
    """Which calls of a log the address asks for, in the words of `CallLog.recent`."""
    limit = request.query_params.get("limit", "100")
    if not re.fullmatch("[0-9]{1,4}", limit) or not 1 <= int(limit) <= 1000:
        raise EngineError(400, t("request.field", name="limit"))
    times = {name: asked_time(request, name) for name in ("before", "after")}
    return {"errors": "errors" in request.query_params, "limit": int(limit), **times}


def logged_call(engine: Engine, id: str) -> dict:
    found = engine.history.get(id)
    if found is None:
        raise EngineError(404, t("call.not_found"))
    return found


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


async def file_items(request: Request, *names: str) -> list[dict]:
    """The files that an operation is about: each one has these fields, all of them texts."""
    [items] = await fields(request, items=list)
    if not all(isinstance(item, dict) and all(isinstance(item.get(name), str) for name in names) for item in items):
        raise EngineError(400, t("request.field", name="items"))
    return items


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


def console_routes(engine: Engine, functions_url: str | None) -> list[Route | Mount]:
    data = engine.data
    routes = []

    def api(method: str | None, path: str, needs: str, action: str | None = None):
        """`action` is the code of what changes something, runs code, or shows the values of the variables or a recording."""
        if needs not in NEEDS:
            raise ValueError(f"{path}: unknown permission {needs}")

        def register(handler):
            methods = [method] if method else None
            routes.append(Route(f"/api{path}", Endpoint(handler, engine, path, needs, action), methods=methods))
            return handler

        return register

    def check_again(request: Request) -> None:
        """The body arrives when the client wants: by then the name of the deployment may belong to another project."""
        name = request.path_params["name"]
        if not allowed(request, "deploy") and not allowed(request, "deploy", owner(data, name), name):
            raise EngineError(403, t("access.deployment", permission="deploy"))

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

    def saved_chains(folder: Path) -> dict[str, str]:
        found = {}
        for chain in list_chains(folder):
            with suppress(EngineError):  # it cannot be read: the page of the project shows why
                found[chain["name"]] = chain_text(folder, chain["name"])
        return found

    def listed(used: list[dict]) -> str:
        return ", ".join(f"{d['name']} v{d['version']}" for d in used)

    @api("GET", "/metrics", needs="monitor")
    async def metrics_state(request):
        token = request.state.token
        return await run_in_threadpool(metrics.read, engine, token.expires)  # it reads files and the log

    async def seen_from_here(state: dict | None) -> dict:
        """Since when the engine is silent, and whether the functions are isolated: both those it runs and the trials."""
        found = await run_in_threadpool(isolation, Isolation(**state["isolation"]) if state else None)  # the first check takes a while
        return {"engine_silent": silent_since(state), "isolation": asdict(found)}

    @api("GET", "/status", needs="token")
    async def status(request):
        logged_in = request.state.token.type == "management"  # the console opens only for a token that can do everything
        found = {
            "logged_in": logged_in, "version": metadata.version("litefunc"),
            "functions_url": engine.options.functions_url or functions_url, "name": engine.options.name,
        }  # fmt: skip
        if logged_in:
            stopped, error = in_force(engine)
            found |= {"schedules_stopped": stopped, "settings_error": error} | await seen_from_here(read_state(data))
        return found

    @api("GET", "/languages", needs="anyone")
    async def languages(request):
        return {code: texts["language.name"] for code, texts in LANGUAGES.items()}

    @api("GET", "/home", needs="token")
    async def projects_overview(request):
        return [row for row in await run_in_threadpool(home, data, engine.history) if allowed(request, "read", row["name"])]

    @api("GET", "/projects", needs="token")
    async def projects(request):
        return [name for name in list_projects(data) if allowed(request, "read", name)]

    @api("POST", "/projects", needs="write", action="project.create")
    async def new_project(request):
        [name] = await fields(request, name=str)
        create_project(data, name)
        request.state.detail = name
        return JSONResponse({"name": name}, 201)

    @api("DELETE", "/projects/{project}", needs="write", action="project.delete")
    async def remove_project(request):
        name = project(request).name
        if used := list_deployments(data, name):
            raise EngineError(409, t("project.in_use", name=name, deployments=", ".join(d["name"] for d in used)))
        delete_project(data, name)

    @api("GET", "/projects/{project}/parts", needs="read")
    async def parts(request):
        """What a deployment can be made of."""
        folder = project(request)
        return {"functions": functions_and_versions(folder), "chains": saved_chains(folder), "variables": [*list_groups(folder), *list_variables(folder)]}

    @api("GET", "/projects/{project}/overview", needs="read")
    async def project_overview(request):
        return await run_in_threadpool(overview, data, project(request), engine.history)

    # ---------- variables ----------

    @api("GET", "/projects/{project}/variables", needs="read")
    async def variables(request):
        return list_variables(project(request))

    @api("POST", "/projects/{project}/variables", needs="secrets", action="variables.create")
    async def new_variables(request):
        [name] = await fields(request, name=str)
        create_variables(project(request), name)
        request.state.detail = name
        return JSONResponse({"name": name}, 201)

    def active_ones(used: list[dict]) -> list[dict]:
        return [{key: value for key, value in d.items() if key != "active"} for d in used if d["active"]]

    def requested_variables(request: Request) -> tuple[Path, list[dict]]:
        """The file, and the versions of the deployments that use it."""
        file = variables_file(project(request), request.path_params["name"])
        return file, deployments_using(data, project(request).name, variables=file.stem)

    def text_or_none(file: Path) -> dict:
        try:
            return drafts.read(file.parent, file.name)
        except EngineError:  # a link to the outside: the functions can use it, the console cannot edit it. Or it has disappeared
            return {"text": None, "fingerprint": None}

    @api("GET", "/projects/{project}/variables/{name}", needs="secrets", action="variables.read")
    async def read_variables_file(request):
        file, used = requested_variables(request)
        state = text_or_none(file)
        tests = await run_in_threadpool(tests_using, project(request), file.stem)
        return {"name": file.stem, "text": state["text"], "fingerprint": state["fingerprint"], "deployments": used, "tests": tests}

    def logged_name(name: str, *texts: dict[str, str]) -> str:
        """
        The name of a variable, or "?" if it may be a piece of a value: the end of a secret pasted on two lines looks like `name=`,
        or like `name==;other=x` if it was in the middle of a connection string.
        """
        values = [variables.get(name, "") for variables in texts]
        filled = any(any(c.isalnum() for c in value) and value[0] not in "=;&,\"" for value in values)
        return name if filled and re.fullmatch("[A-Za-z_][A-Za-z0-9_]*", name) else "?"

    def refuse_losses(found: list[dict]) -> None:
        """422 and not 409, which for the page means that the file has changed meanwhile."""
        if reasons := [t("variables.strict", **lost | {"names": ", ".join(lost["names"])}) for lost in found if lost["strict"]]:
            raise EngineError(422, "; ".join(reasons))

    @api("PUT", "/projects/{project}/variables/{name}", needs="secrets", action="variables.save")
    async def write_variables(request):
        file, _ = requested_variables(request)
        text, fingerprint = await fields(request, text=str, fingerprint=str)
        new = parse_variables(text)
        try:
            before = file.read_text(encoding="utf-8")
            old, changed = parse_variables(before), changed_variables(before, text)
            marks = {"+": "added", "~": "changed", "-": "removed"}
            detail = ", ".join(mark + logged_name(name, old, new) for mark, kind in marks.items() for name in changed[kind])
        except (OSError, ValueError):
            detail = "?"  # nobody knows what changes: better than wrong names
        refuse_losses(losses(data, project(request).name, file.stem, new))
        saved = drafts.write(file.parent, file.name, text, fingerprint)
        request.state.detail = detail
        return saved

    @api("POST", "/projects/{project}/variables/{name}/changes", needs="secrets")
    async def variables_changes(request):
        """What saving a text would do, and to which deployments in service. Only names, never values."""
        file, used = requested_variables(request)
        [text] = await fields(request, text=str)
        folder, new = project(request), parse_variables(text)
        changed = changed_variables(file.read_text(encoding="utf-8", errors="replace"), text)
        reached = sorted({d["through"] for d in used if d["active"] and "through" in d})
        before, groups = results(folder, reached), []
        for name, after in results(folder, reached, {file.stem: new}).items():
            covered = {v: by for v, by in covering(folder, name, file.stem).items() if any(v in names for names in changed.values())}
            groups.append({"name": name, **compared(before.get(name, {}), after), "covered": covered})
        required = losses(data, folder.name, file.stem, new)
        return changed | {"deployments": active_ones(used), "groups": groups, "required": required}

    @api("DELETE", "/projects/{project}/variables/{name}", needs="secrets", action="variables.delete")
    async def delete_variables(request):
        file, used = requested_variables(request)
        if groups := users_of(project(request), file.stem)[1:]:
            raise EngineError(409, t("variables.in_groups", name=file.stem, groups=", ".join(groups)))
        if used:
            raise EngineError(409, t("variables.in_use", name=file.stem, versions=listed(used)))
        file.unlink()

    # ---------- groups: variables one after the other ----------

    @api("GET", "/projects/{project}/groups", needs="read")
    async def groups(request):
        return list_groups(project(request))

    @api("POST", "/projects/{project}/groups", needs="secrets", action="variables.create_group")
    async def new_group(request):
        name, variables = await fields(request, name=str, variables=list)
        create_group(project(request), name, variables)
        request.state.detail = f"{name}: {', '.join(variables)}"
        return JSONResponse({"name": name}, 201)

    def requested_group(request: Request) -> tuple[Path, list[dict]]:
        file = group_file(project(request), request.path_params["name"])
        return file, deployments_using(data, project(request).name, variables=file.stem)

    @api("GET", "/projects/{project}/groups/{name}", needs="secrets", action="variables.read_group")
    async def read_group(request):
        """With the texts of its variables, and of no other."""
        folder, (file, used) = project(request), requested_group(request)
        fingerprint, error = text_or_none(file)["fingerprint"], None
        try:
            names = members(folder, file.stem)
        except EngineError as e:  # written by hand, and wrong: saving another list puts it right
            names, error = [], e.message
        request.state.detail = ", ".join(names)  # their values have been read
        texts = {name: text_or_none(file.with_name(f"{name}.env"))["text"] for name in names if is_valid_name(name)}
        tests = await run_in_threadpool(tests_using, folder, file.stem)
        return {"name": file.stem, "variables": names, "error": error, "texts": texts, "fingerprint": fingerprint, "deployments": used, "tests": tests}

    def new_group_content(request: Request, name: str, variables: list) -> tuple[str, dict[str, str]]:
        """The text of the file, and the variables it would give. EngineError 422 if they cannot be read: the calls would stop."""
        text = group_text(project(request), variables)
        try:
            return text, read_variables(project(request), name, {name: variables})
        except EngineError as e:
            raise EngineError(422, e.message) from e

    @api("PUT", "/projects/{project}/groups/{name}", needs="secrets", action="variables.save_group")
    async def write_group(request):
        file, _ = requested_group(request)
        variables, fingerprint = await fields(request, variables=list, fingerprint=str)
        text, _ = new_group_content(request, file.stem, variables)
        refuse_losses(losses(data, project(request).name, file.stem, variables))
        saved = drafts.write(file.parent, file.name, text, fingerprint)
        request.state.detail = ", ".join(variables)
        return {"fingerprint": saved["fingerprint"]}

    @api("POST", "/projects/{project}/groups/{name}/changes", needs="secrets")
    async def group_changes(request):
        """As for the variables: only names, never values."""
        folder, (file, used) = project(request), requested_group(request)
        [variables] = await fields(request, variables=list)
        before, (_, after) = results(folder, [file.stem]), new_group_content(request, file.stem, variables)
        required = losses(data, folder.name, file.stem, variables)
        return compared(before.get(file.stem, {}), after) | {"deployments": active_ones(used), "required": required}

    @api("DELETE", "/projects/{project}/groups/{name}", needs="secrets", action="variables.delete_group")
    async def delete_group(request):
        file, used = requested_group(request)
        if used:
            raise EngineError(409, t("group.in_use", name=file.stem, versions=listed(used)))
        file.unlink()

    # ---------- deployments ----------

    @api("GET", "/projects/{project}/deployments", needs="read")
    async def deployments(request):
        return deployments_with_pauses(data, project(request).name)

    async def requested_parts(request: Request) -> dict:
        functions, chains, variables = await fields(request, functions=dict, chains=dict, variables=str | None)
        deployment = request.path_params.get("name")  # None for a new one
        if deployment:
            check_again(request)
        owned_by = request.path_params.get("project") or deployment_project(data, deployment)
        write, deploy = (allowed(request, permission, owned_by) for permission in ("write", "deploy"))
        if not write or not deploy:  # without write no new texts, without deploy on the whole project no variables of another deployment
            versions = describe(data, deployment)["versions"] if deployment else []
            known = [saved_chains(project_folder(data, owned_by)), *(v.get("chains", {}) for v in versions)]
            if not write and not all(any(chain in saved.items() for saved in known) for chain in chains.items()):
                raise EngineError(403, t("access.project", permission="write", project=owned_by))
            if not deploy and variables not in (None, *(v.get("variables") for v in versions)):
                raise EngineError(403, t("access.project", permission="deploy", project=owned_by))
        return {"functions": functions, "chains": chains, "variables": variables}

    @api("POST", "/projects/{project}/deployments", needs="deploy", action="deployment.create")
    async def new_deployment(request):
        [name] = await fields(request, name=str)
        version = create_deployment(data, project(request).name, name, await requested_parts(request))
        request.state.detail = f"{name} v{version}"
        return JSONResponse({"version": version}, 201)

    @api("GET", "/deployments/{name}", needs="read")
    async def deployment(request):
        return deployment_state(data, request.path_params["name"], engine.history)

    @api("DELETE", "/deployments/{name}", needs="write", action="deployment.delete")
    async def remove_deployment(request):
        delete_deployment(data, request.path_params["name"])

    @api("PUT", "/deployments/{name}/paused/{function}", needs="deploy", action="deployment.pause")
    async def pause_function(request):
        pause(data, request.path_params["name"], request.path_params["function"])
        request.state.detail = request.path_params["function"]

    @api("DELETE", "/deployments/{name}/paused/{function}", needs="deploy", action="deployment.resume")
    async def resume_function(request):
        if resume(data, request.path_params["name"], request.path_params["function"]):  # otherwise it can be any name
            request.state.detail = request.path_params["function"]

    @api("PUT", "/deployments/{name}/debug/{function}", needs="management", action="debug.start")
    async def start_debug(request):
        minutes, calls = await fields(request, minutes=int, calls=int)
        name, function = request.path_params["name"], request.path_params["function"]
        debug = recordings.start(data, name, function, minutes, calls)
        request.state.detail = f"{function}, {minutes} min, {calls}"
        return {"until": debug.until, "calls": debug.calls, "recorded": 0}

    @api("DELETE", "/deployments/{name}/debug/{function}", needs="management", action="debug.stop")
    async def stop_debug(request):
        if recordings.stop(data, request.path_params["name"], request.path_params["function"]):  # otherwise it can be any name
            request.state.detail = request.path_params["function"]

    @api("DELETE", "/deployments/{name}/debug/{function}/recordings", needs="management", action="debug.delete")
    async def delete_recordings(request):
        recordings.delete(data, request.path_params["name"], request.path_params["function"])
        request.state.detail = request.path_params["function"]

    @api("POST", "/schedule/next", needs="token")
    async def next_runs(request):
        """The next three starts of a schedule, also before it is saved."""
        cron, timezone = await fields(request, cron=str, timezone=str)
        found = [time.time()]
        for _ in range(3):
            found.append(next_run(cron, timezone, found[-1]))
        return {"next": found[1:]}

    @api("POST", "/deployments/{name}/versions", needs="deploy", action="deployment.version")
    async def new_version(request):
        version = create_version(data, request.path_params["name"], await requested_parts(request))
        request.state.detail = f"v{version}"
        return JSONResponse({"version": version}, 201)

    @api("DELETE", "/deployments/{name}/versions/{version}", needs="write", action="deployment.delete_version")
    async def remove_version(request):
        delete_version(data, request.path_params["name"], request.path_params["version"])
        request.state.detail = f"v{request.path_params['version']}"

    @api("POST", "/deployments/{name}/activate", needs="deploy", action="deployment.activate")
    async def activate_version(request):
        """`active` is the version that this one replaces: what the user has read does not hold for another one."""
        name = request.path_params["name"]
        version, active = await fields(request, version=str, active=str | None)
        check_again(request)
        if active != active_version(data, name):
            raise EngineError(409, t("deployment.changed", name=name))
        activate(data, name, version)
        request.state.detail = f"{f'v{active}' if active else '–'} → v{version}"

    @api("GET", "/deployments/{name}/versions/{version}/activation", needs="read")
    async def before_activating(request):
        return activation(data, request.path_params["name"], request.path_params["version"], engine.history)

    @api(None, "/deployments/{name}/versions/{version}/run/{target}{path:path}", needs="deploy", action="deployment.run")
    async def run_deployment(request):
        name, version, target, path = (request.path_params[key] for key in ("name", "version", "target", "path"))
        return await engine.handle(request, lambda: replace(read_release(data, name, version), test=True, caller=caller(request)), target, path)

    @api("GET", "/deployments/{name}/calls", needs="read")
    async def deployment_calls(request):
        found = describe(data, request.path_params["name"])
        only = "recorded" in request.query_params
        recorded = await run_in_threadpool(recordings.ids, data, found["name"]) if only else None
        # with the project, because another one may have used the name
        rows = engine.history.recent(project=found["project"], deployment=found["name"], among=recorded, **asked_calls(request))
        if not only:  # after the rows, or the latest call could be there without its mark
            recorded = await run_in_threadpool(recordings.ids, data, found["name"])
        return [row | {"recorded": row["id"] in recorded} for row in rows]

    # ---------- functions ----------

    @api("GET", "/projects/{project}/functions", needs="read")
    async def list_functions(request):
        return drafts.list_functions(project(request))

    @api("POST", "/projects/{project}/functions", needs="write", action="function.create")
    async def create(request):
        name, template = await fields(request, name=str, template=str)
        drafts.create(data, project(request), name, template)
        request.state.detail = name
        return JSONResponse({"name": name}, 201)

    @api("DELETE", "/projects/{project}/functions/{name}", needs="write", action="function.delete")
    async def delete_function(request):
        name = request.path_params["name"]
        if used := chains_using(project(request), name):
            raise EngineError(409, t("function.in_use", name=name, chains=", ".join(used)))
        if used := deployments_using(data, project(request).name, function=name):
            raise EngineError(409, t("function.deployed", name=name, versions=listed(used)))
        drafts.delete_function(project(request), name)

    @api("POST", "/projects/{project}/functions/{name}/duplicate", needs="write", action="function.duplicate")
    async def duplicate(request):
        [name] = await fields(request, name=str)
        drafts.duplicate_function(project(request), request.path_params["name"], name)
        request.state.detail = name
        return JSONResponse({"name": name}, 201)

    @api("GET", "/projects/{project}/functions/{name}/package", needs="read")
    async def download_function(request):
        name, options = request.path_params["name"], request.query_params
        function_folder(project(request), name)
        calls = engine.history.all(name, request.path_params["project"]) if "logs" in options else None
        return await zip_response(name, lambda file: packages.export_function(project(request), name, file, calls, "history" in options))

    @api("GET", "/packages/template", needs="token")
    async def download_template(request):
        return await zip_response(t("package.example"), packages.export_template)

    @api("POST", "/projects/{project}/packages/inspect", needs="write")
    async def inspect_package(request):
        return await read_package(request, lambda file: packages.inspect_package(project(request), file))

    @api("POST", "/projects/{project}/packages", needs="write", action="function.import")
    async def import_package(request):
        created = await read_package(request, lambda file: packages.import_package(project(request), file))
        request.state.detail = actions.few(created)
        return created

    @api("GET", "/projects/{project}/functions/{name}", needs="read")
    async def detail(request):
        name = request.path_params["name"]
        draft, folder = draft_folder(project(request), name), function_folder(project(request), name)
        files = drafts.list_files(draft)
        settings, error, line, text = Settings(), None, None, ""
        try:
            text = drafts.read(draft, "function.yaml")["text"] or ""
            settings = parse_settings(text)
        except EngineError:  # the file is optional
            pass
        except ValueError as e:
            error, line = str(e), wrong_line(text)
        versions = drafts.list_versions(project(request), name)
        return {
            "name": name,
            "latest": versions[0]["version"] if versions else None,
            "files": files,
            "settings": {
                "values": asdict(settings),
                "error": error,
                "line": line,
                "fingerprint": next((f["fingerprint"] for f in files if f["path"] == "function.yaml"), None),
            },
            "tests": saved_tests(folder / "tests"),
            "versions": versions,
            "stash": drafts.list_stash(project(request), name),
            "deployments": where_in_service(data, project(request).name, "functions", name),
        }

    @api("GET", "/projects/{project}/functions/{name}/files/{path:path}", needs="read")
    async def read_file(request):
        return drafts.read(draft_folder(project(request), request.path_params["name"]), request.path_params["path"])

    @api("PUT", "/projects/{project}/functions/{name}/files/{path:path}", needs="write", action="function.save")
    async def write_file(request):
        text, fingerprint = await fields(request, text=str, fingerprint=str | None)
        folder = draft_folder(project(request), request.path_params["name"])
        saved = drafts.write(folder, request.path_params["path"], text, fingerprint)
        request.state.detail = request.path_params["path"]
        return saved

    @api("DELETE", "/projects/{project}/functions/{name}/files/{path:path}", needs="write", action="function.delete_files")
    async def delete_file(request):
        [fingerprint] = await fields(request, fingerprint=str)
        drafts.delete(draft_folder(project(request), request.path_params["name"]), request.path_params["path"], fingerprint)
        request.state.detail = request.path_params["path"]

    @api("GET", "/projects/{project}/functions/{name}/content", needs="read")
    async def download_files(request):
        """A file as it is, or a zip with more of them. Never as a page: it would open at the address of the console."""
        name, paths = request.path_params["name"], request.query_params.getlist("path")
        draft = draft_folder(project(request), name)
        if not paths:
            raise EngineError(400, t("request.field", name="path"))
        if len(paths) == 1 and any(f["path"] == paths[0] for f in drafts.list_files(draft)):
            file, headers = draft / paths[0], {"x-content-type-options": "nosniff"}
            return FileResponse(file, media_type="application/octet-stream", filename=file.name, headers=headers)
        return await zip_response(f"{name}-files", lambda file: packages.export_files(draft, paths, file))

    @api("PUT", "/projects/{project}/functions/{name}/content", needs="write", action="function.upload")
    async def upload_file(request):
        draft, path = draft_folder(project(request), request.path_params["name"]), request.query_params.get("path")
        if path is None:
            raise EngineError(400, t("request.field", name="path"))
        received = draft.with_name(f".tmp-{uuid.uuid4().hex}")  # beside the draft: publishing meanwhile would copy half of it
        try:
            await save_body(request, received, drafts.MAX_FILE_MB)
            saved = drafts.upload(draft, path, received, request.query_params.get("fingerprint"))
            request.state.detail = path
            return saved
        finally:
            received.unlink(missing_ok=True)

    @api("POST", "/projects/{project}/functions/{name}/files-move", needs="write", action="function.move_files")
    async def move_files(request):
        items = await file_items(request, "from", "to", "fingerprint")
        drafts.move_files(draft_folder(project(request), request.path_params["name"]), items)
        request.state.detail = actions.few(f"{item['from']} → {item['to']}" for item in items)

    @api("POST", "/projects/{project}/functions/{name}/files-delete", needs="write", action="function.delete_files")
    async def delete_files(request):
        items = await file_items(request, "path", "fingerprint")
        drafts.delete_files(draft_folder(project(request), request.path_params["name"]), items)
        request.state.detail = actions.few(item["path"] for item in items)

    @api("PUT", "/projects/{project}/functions/{name}/settings", needs="write", action="function.settings")
    async def write_settings(request):
        values, fingerprint = await fields(request, values=dict, fingerprint=str | None)
        saved = drafts.update_settings(draft_folder(project(request), request.path_params["name"]), values, fingerprint)
        request.state.detail = ", ".join(values)
        return saved

    @api("PUT", "/projects/{project}/functions/{name}/tests/{test}", needs="write", action="function.save_test")
    @api("PUT", "/projects/{project}/chains/{name}/tests/{test}", needs="write", action="chain.save_test")
    async def write_test(request):
        text, fingerprint = await fields(request, text=str, fingerprint=str | None)
        json.loads(text)
        saved = drafts.write(tests_folder(request), f"{request.path_params['test']}.json", text, fingerprint)
        request.state.detail = request.path_params["test"]
        return saved

    @api("DELETE", "/projects/{project}/functions/{name}/tests/{test}", needs="write", action="function.delete_test")
    @api("DELETE", "/projects/{project}/chains/{name}/tests/{test}", needs="write", action="chain.delete_test")
    async def delete_test(request):
        [fingerprint] = await fields(request, fingerprint=str)
        drafts.delete(tests_folder(request), f"{request.path_params['test']}.json", fingerprint)
        request.state.detail = request.path_params["test"]

    @api(None, "/projects/{project}/functions/{name}/run{path:path}", needs="write", action="function.run")
    async def run(request):
        path = request.path_params["path"]
        if path and not path.startswith("/"):
            raise EngineError(404, t("address.not_found"))
        name = request.path_params["name"]
        trial = Release(project(request).name, {name: "draft"}, variables=request.headers.get(VARIABLES_HEADER), test=True, caller=caller(request))
        return await engine.handle(request, lambda: trial, name, path)

    @api("POST", "/projects/{project}/functions/{name}/publish", needs="publish", action="function.publish")
    async def publish(request):
        version, created = await publish_draft(engine.executor.environments, project(request), request.path_params["name"])
        request.state.detail = f"v{version}"
        request.state.nothing_done = not created
        return {"version": version, "created": created}

    @api("POST", "/projects/{project}/functions/{name}/load", needs="write", action="function.load")
    async def load_draft(request):
        [side] = await fields(request, side=str)
        loaded = drafts.load_draft(project(request), request.path_params["name"], side)
        request.state.detail = f"v{side}" if side.isdigit() else side
        return loaded

    @api("POST", "/projects/{project}/functions/{name}/stash", needs="write", action="function.stash")
    async def stash_draft(request):
        [label] = await fields(request, label=str)
        id = request.state.detail = drafts.stash_draft(project(request), request.path_params["name"], label)
        return JSONResponse({"id": id}, 201)

    @api("DELETE", "/projects/{project}/functions/{name}/stash/{id}", needs="write", action="function.delete_stash")
    async def delete_stash(request):
        drafts.delete_stash(project(request), request.path_params["name"], request.path_params["id"])
        request.state.detail = request.path_params["id"]

    @api("GET", "/projects/{project}/functions/{name}/diff/{before}/{after}", needs="read")
    async def diff(request):
        """Each side is "draft", the number of a version or the id of a draft kept aside."""
        folders = [drafts.side_folder(project(request), request.path_params["name"], request.path_params[side]) for side in ("before", "after")]
        return await run_in_threadpool(drafts.compare, *folders)

    @api("GET", "/projects/{project}/functions/{name}/calls", needs="read")
    async def calls(request):
        function_folder(project(request), request.path_params["name"])
        return engine.history.recent(request.path_params["name"], project=request.path_params["project"], **asked_calls(request))

    @api("GET", "/projects/{project}/chains", needs="read")
    async def chains(request):
        return list_chains(project(request))

    @api("POST", "/projects/{project}/chains", needs="write", action="chain.create")
    async def new_chain(request):
        [name] = await fields(request, name=str)
        create_chain(project(request), name)
        request.state.detail = name
        return JSONResponse({"name": name}, 201)

    @api("DELETE", "/projects/{project}/chains/{name}", needs="write", action="chain.delete")
    async def remove_chain(request):
        delete_chain(project(request), request.path_params["name"])

    @api("POST", "/projects/{project}/chains/{name}/duplicate", needs="write", action="chain.duplicate")
    async def copy_chain(request):
        [name] = await fields(request, name=str)
        duplicate_chain(project(request), request.path_params["name"], name)
        request.state.detail = name
        return JSONResponse({"name": name}, 201)

    @api("GET", "/dashboard", needs="token")
    async def dashboard(request):
        """
        Of one project or, without it, of all those that the token can read. The page chooses where each column of the
        chart starts, because only it knows the local time.
        """
        try:
            edges = [float(edge) for edge in request.query_params.getlist("edge")]
        except ValueError:
            edges = []
        if not 1 <= len(edges) <= 100 or not all(math.isfinite(e) for e in edges) or edges != sorted(edges):
            raise EngineError(400, t("request.field", name="edge"))
        chosen = request.query_params.get("project")
        if chosen is not None and not allowed(request, "read", chosen):
            raise EngineError(403, t("access.project", permission="read", project=chosen))
        projects = {}
        for name in [chosen] if chosen is not None else list_projects(data):
            if allowed(request, "read", name):
                folder = project_folder(data, name)
                names = {f["name"] for f in drafts.list_functions(folder)} | {f"chains/{c['name']}" for c in list_chains(folder)}
                projects[name] = {d["name"] for d in list_deployments(data, name)}, names
        found = await run_in_threadpool(engine.history.stats, projects, edges, "tests" in request.query_params)
        for chain in found["chains"]:  # it can be only in the deployment, no longer in the project
            chain["in_project"] = chain["name"] in projects[chain["project"]][1]
        return found

    @api("GET", "/monitor", needs="read")
    async def monitor(request):
        state = read_state(data)
        nothing = {"available": False, "samples": [], "cores": None, "memory_limit": None}
        return {name: state[name] if state else value for name, value in nothing.items()} | await seen_from_here(state)

    @api("GET", "/monitor/disk", needs="read")
    async def disk(request):
        return await run_in_threadpool(engine.monitor.disk)

    # The page treats a chain like a function with one file, without draft and versions

    @api("GET", "/projects/{project}/chains/{name}", needs="read")
    async def chain_detail(request):
        file = chain_file(project(request), request.path_params["name"])
        state = drafts.read(file.parent, file.name)
        try:
            used = dict.fromkeys(step.function for step in parse_chain(state["text"] or ""))
            public = is_public(state["text"] or "")
        except ValueError:  # the page opens the file so that it can be fixed
            used, public = {}, False
        existing = {f["name"]: f for f in functions_and_versions(project(request))}
        return {
            "name": file.stem,
            "latest": None,
            "files": [{"path": file.name, "fingerprint": state["fingerprint"]}],
            "tests": saved_tests(tests_folder(request)),
            "versions": [],
            "functions": [existing[name] for name in used if name in existing],
            "public": public,
            "deployments": where_in_service(data, project(request).name, "chains", file.stem, state["text"]),
        }

    def requested_chain_file(request) -> Path:
        file = chain_file(project(request), request.path_params["name"])
        if request.path_params["path"] != file.name:
            raise EngineError(404, t("chain.single_file"))
        return file

    @api("GET", "/projects/{project}/chains/{name}/files/{path:path}", needs="read")
    async def read_chain_file(request):
        file = requested_chain_file(request)
        return drafts.read(file.parent, file.name)

    @api("PUT", "/projects/{project}/chains/{name}/files/{path:path}", needs="write", action="chain.save")
    async def write_chain_file(request):
        text, fingerprint = await fields(request, text=str, fingerprint=str | None)
        file = requested_chain_file(request)
        check_chain(project(request), text)
        return drafts.write(file.parent, file.name, text, fingerprint)

    @api(None, "/projects/{project}/chains/{name}/run{path:path}", needs="write", action="chain.run")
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
            return Release(project(request).name, functions, {name: text}, request.headers.get(VARIABLES_HEADER), test=True, caller=caller(request))

        return await engine.handle(request, load, name, path)

    @api("GET", "/projects/{project}/chains/{name}/calls", needs="read")
    async def chain_calls(request):
        file = chain_file(project(request), request.path_params["name"])
        return engine.history.recent(f"chains/{file.stem}", project=request.path_params["project"], **asked_calls(request))

    @api("GET", "/calls/{id}", needs="read")
    async def call(request):
        found = logged_call(engine, request.path_params["id"])
        del found["ended"]  # the monitoring needs it, this operation does not promise it
        return found

    @api("GET", "/calls/{id}/recording", needs="management", action="debug.read")
    async def read_recording(request):
        row = logged_call(engine, request.path_params["id"])
        found = recordings.find(data, row["deployment"], row["function"], row["id"])
        if found is None:
            raise EngineError(404, t("debug.no_recording"))
        request.state.detail = f"{row['deployment']}/{row['function']}"
        return found | {"error": row["error"]}

    @api("POST", "/syntax", needs="token")
    async def syntax(request):
        [text] = await fields(request, text=str)
        return {"error": syntax_error(text)}

    # ---------- templates of functions ----------

    @api("GET", "/templates", needs="token")
    async def templates(request):
        return drafts.list_templates(data)

    @api("POST", "/templates", needs="management", action="server.save_template")
    async def new_template(request):
        name, description, source, function = await fields(request, name=str, description=str, project=str, function=str)
        drafts.save_template(data, project_folder(data, source), function, name, description)
        request.state.detail = name
        return JSONResponse({"name": name}, 201)

    @api("DELETE", "/templates/{name}", needs="management", action="server.delete_template")
    async def remove_template(request):
        drafts.delete_template(data, request.path_params["name"])

    # ---------- options of the server and maintenance ----------

    def shown_options() -> dict:
        now = engine.options
        return {
            "name": now.name, "language": choose_language("", now.language), "functions_url": now.functions_url,
            "concurrent": now.concurrent, "waiting": now.waiting, "log_days": now.log_days,
        }  # fmt: skip

    @api("GET", "/settings", needs="management")
    async def options(request):
        now, log = engine.options, engine.history
        stopped, error = in_force(engine)
        return {
            "values": shown_options(),
            "error": error, "initial_url": functions_url, "stopped": stopped,
            "older": {str(days): await run_in_threadpool(log.older, days) for days in LOG_DAYS if days < now.log_days},
            "schedules": await run_in_threadpool(starting_by_themselves, data),
        }  # fmt: skip

    @api("PUT", "/settings", needs="management", action="server.settings")
    async def set_options(request):
        expected = {"name": str, "language": str, "functions_url": str, "concurrent": int, "waiting": int, "log_days": int}
        values = dict(zip(expected, await fields(request, **expected), strict=True))
        values |= {"name": values["name"].strip(), "functions_url": values["functions_url"].strip().rstrip("/")}
        chosen = replace(engine.options, **values)  # ValueError before anything is touched
        try:
            if chosen.log_days < engine.options.log_days:
                await run_in_threadpool(engine.history.keep, chosen.log_days)
            before = shown_options()
            engine.set_options(replace(engine.options, **values))  # again: meanwhile the schedules may have been stopped
            request.state.detail = ", ".join(name for name, value in values.items() if value != before[name])
        except sqlite3.Error as e:
            raise EngineError(500, t("service.disk", reason=e)) from e
        finally:
            engine.history.days = engine.options.log_days

    def check_options() -> None:
        if engine.options_error:  # the file may hold what can still be put right by hand: only who saves writes it again
            raise EngineError(409, t("options.save_first"))

    @api("PUT", "/settings/schedules", needs="management", action="server.stop_schedules")
    async def stop_schedules(request):
        check_options()
        if engine.options.schedules_stopped is None:
            engine.set_options(replace(engine.options, schedules_stopped=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())))

    @api("DELETE", "/settings/schedules", needs="management", action="server.start_schedules")
    async def start_schedules(request):
        check_options()
        engine.set_options(replace(engine.options, schedules_stopped=None))

    @api("GET", "/libraries/unused", needs="management")
    async def unused_libraries(request):
        return {"bytes": await run_in_threadpool(unused, data, engine.executor.environments)}

    @api("DELETE", "/libraries/unused", needs="management", action="server.clean_libraries")
    async def clean_libraries(request):
        await clean(data, engine.executor.environments)

    # ---------- access tokens ----------

    def token_fields(token: Token) -> dict:
        return asdict(token) | {"expired": token.expired}

    @api("GET", "/tokens", needs="management")
    async def tokens(request):
        return [token_fields(token) for token in engine.tokens.list()]

    @api("POST", "/tokens", needs="management", action="token.create")
    async def new_token(request):
        values = await fields(request, name=str, type=str, permissions=dict, expires=str | None)
        engine.tokens.check(request.headers[TOKEN_HEADER])  # revoked or expired while the body was arriving, it must not leave another behind
        # in a thread: it waits for a lock and for the disk
        token, secret = await run_in_threadpool(engine.tokens.create, *values)
        request.state.detail = actions.described(token)
        return JSONResponse(token_fields(token) | {"token": secret}, 201)

    @api("DELETE", "/tokens/{id}", needs="management", action="token.revoke")
    async def revoke_token(request):
        token = await run_in_threadpool(engine.tokens.revoke, request.path_params["id"])
        request.state.detail = token.name

    # ---------- log of the actions ----------

    @api("GET", "/actions", needs="management")
    async def read_actions(request):
        asked, before = request.query_params, asked_time(request, "before")
        filters = {name: asked.get(name) for name in ("kind", "project", "token")}
        return await run_in_threadpool(actions.read, data, **filters, minor="minor" in asked, before=before)

    async def unknown(request):
        raise EngineError(404, t("address.not_found"))

    # Not an operation, and after all of them: the same answer as the operations, also for what does not exist
    routes.append(Route("/api/{path:path}", Endpoint(unknown, engine, "", "anyone")))

    async def page(request):
        return FileResponse(STATIC / "index.html", headers=PAGE_HEADERS)

    async def to_page(request):
        return RedirectResponse("/console")

    routes += [Route("/console", page), Route("/console/", to_page), Route("/", to_page)]
    routes += [Mount("/console", ConsoleFiles(directory=STATIC, check_dir=False))]
    return routes


def create_console(data: Path, environments: Path, functions_url: str | None = None) -> Starlette:
    """The page and its API: all that is not needed to answer the calls. It knows of the engine only what is in the files."""
    engine = Engine(data, environments, 4, 20, console=True)  # the options it starts from are those of `create_engine`

    async def collect() -> None:
        """The files of the engine do not wait for someone who looks at the log."""
        while True:
            try:
                await run_in_threadpool(engine.history.collect)
            except Exception:  # nobody waits for this task: if it ended, nobody would know
                traceback.print_exc()
            await asyncio.sleep(EVERY)

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        task = asyncio.create_task(collect())
        yield
        task.cancel()

    return Starlette(routes=[Route("/health", health), *console_routes(engine, functions_url)], lifespan=lifespan)
