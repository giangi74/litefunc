import asyncio
import errno
import json
import os
import textwrap
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from functools import cached_property
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from litefunc import call_log, i18n
from litefunc.console import Endpoint, create_console
from litefunc.deployments import activate, create_deployment, create_version
from litefunc.functions import publish
from litefunc.i18n import language
from litefunc.sandbox import isolation
from litefunc.server import create_engine
from litefunc.tokens import TOKEN_HEADER, Tokens


def call_token(data) -> str:
    """The secret of a new token that can call everything, and do nothing else."""
    return Tokens(data).create("caller", "client", {"*": ["call"]}, None)[1]


def management_token(data, name="console") -> str:
    """The secret of a new token that can do everything, like the one the console asks for."""
    return Tokens(data).create(name, "management", {}, None)[1]


def create_app(data, environments, concurrent=4, waiting=20, functions_url=None) -> Starlette:
    """Engine and console behind one address, as a proxy that looks at the paths would do. The state is already on the disk."""
    engine, console = create_engine(data, environments, concurrent, waiting), create_console(data, environments, functions_url)

    @asynccontextmanager
    async def lifespan(app):
        async with engine.router.lifespan_context(engine), console.router.lifespan_context(console):
            await app.routes[-1].endpoint.tick()
            yield

    app = Starlette(routes=[*console.routes, *engine.routes], lifespan=lifespan)
    app.state.console = next(route.endpoint.engine for route in app.routes if isinstance(getattr(route, "endpoint", None), Endpoint))
    return app


def tick(app) -> None:
    """The engine writes now the state that it writes every few seconds."""
    with ThreadPoolExecutor(1) as pool:  # in the tests with a browser this thread already has a loop
        pool.submit(asyncio.run, app.routes[-1].endpoint.tick()).result()


class Caller(TestClient):
    """Calls the functions with a token that can only do that. To the API it sends one only after `log_in`, as the console does."""

    management = None

    def __init__(self, app, data, **options):
        super().__init__(app, **options)
        self.data = data

    @cached_property
    def secret(self) -> str:  # only if needed: some tests look at the list of the tokens
        return call_token(self.data)

    def build_request(self, *args, **options):
        request = super().build_request(*args, **options)
        if not request.url.path.startswith("/api/"):
            request.headers.setdefault(TOKEN_HEADER, self.secret)
        elif self.management:
            request.headers.setdefault(TOKEN_HEADER, self.management)
        return request

    def log_in(self) -> None:
        self.management = management_token(self.data)


@pytest.fixture(autouse=True)
def default_language(monkeypatch):
    """The tests must not depend on the language of the computer, nor on each other. They read the messages in Italian."""
    for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(i18n, "DEFAULT", "it")
    language.set("it")


@pytest.fixture
def sandboxed():
    """For the tests that need the sandbox: it is in the image, where it must work."""
    if not os.environ.get("LITEFUNC_FILTERS"):
        pytest.skip("the sandbox is in the image")
    assert isolation().active, isolation()


@pytest.fixture
def log_takes(monkeypatch):
    """From the call on, the files of the calls refuse the rows beyond this number, as with a full disk. With None, they take them all again."""
    limit = None

    def limited(file, mode):
        rows = sum(bool(line) for other in file.parent.glob("*.jsonl") for line in other.read_bytes().splitlines())
        if limit is not None and rows >= limit:
            raise OSError(errno.ENOSPC, "No space left on device")
        return open(file, mode)

    def _takes(rows):
        nonlocal limit
        limit = rows

    monkeypatch.setattr(call_log, "open", limited, raising=False)
    return _takes


@pytest.fixture
def data(tmp_path):
    return tmp_path / "data"


@pytest.fixture
def project(data):
    """The folder of the project called p."""
    folder = data / "projects/p"
    folder.mkdir(parents=True)
    return folder


@pytest.fixture
def make(project):
    """Writes the draft of a function and returns its folder."""

    def _make(name, code="def handler(event, context):\n    return 1\n", yaml="", requirements=""):
        draft = project / "functions" / name / "draft"
        draft.mkdir(parents=True, exist_ok=True)
        (draft / "handler.py").write_text(textwrap.dedent(code), encoding="utf-8")
        (draft / "function.yaml").write_text(yaml, encoding="utf-8")
        (draft / "requirements.txt").write_text(requirements, encoding="utf-8")
        return draft

    return _make


@pytest.fixture
def add_wheel():
    """Writes a library in the folder wheels of a draft, to install it without the Internet."""

    def _add_wheel(draft, name, *requires, code=""):
        info = f"{name}-1.0.dist-info"
        files = {
            f"{name}.py": code,
            f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n" + "".join(f"Requires-Dist: {r}\n" for r in requires),
            f"{info}/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        }
        (draft / "wheels").mkdir(exist_ok=True)
        with zipfile.ZipFile(draft / f"wheels/{name}-1.0-py3-none-any.whl", "w") as z:
            for path, text in files.items():
                z.writestr(path, text)
            z.writestr(f"{info}/RECORD", "".join(f"{path},,\n" for path in [*files, f"{info}/RECORD"]))

    return _add_wheel


@pytest.fixture
def write_chain(project):
    def _write_chain(name, *steps, text=None):
        file = project / "chains" / f"{name}.yaml"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text or json.dumps({"steps": [s if isinstance(s, dict) else {"function": s} for s in steps]}))
        return file

    return _write_chain


@pytest.fixture
def deploy(make, data, project):
    """Publishes a function, if given. Then puts everything the project has, in its latest version, in the deployment d."""

    def _deploy(name=None, code="def handler(event, context): return 1", yaml=""):
        if name:
            make(name, code, yaml)
            publish(project, name)
        functions = {}
        for version in sorted(project.glob("functions/*/versions/[0-9]*")):
            if version.is_dir():
                functions[version.parent.parent.name] = version.name
        chains = {f.stem: f.read_text() for f in project.glob("chains/*.yaml")}
        parts = {"functions": functions, "chains": chains, "variables": "v" if (project / "variables/v.env").exists() else None}
        if (data / "deployments/d").exists():
            number = create_version(data, "d", parts)
        else:
            number = create_deployment(data, "p", "d", parts)
        activate(data, "d", number)
        return number

    return _deploy


class Outside:
    """What is outside the function: it gets there through the network, which the sandbox leaves open."""

    def __init__(self, port):
        self.url = f"http://127.0.0.1:{port}/"
        self.messages: list[str] = []  # what the functions said, in the order of arrival
        self.open = threading.Event()  # while it is not set, whoever asks waits
        self.open.set()

    def ask(self, expression: str) -> str:
        """The Python expression with which a function says str(expression). Its value is how many times that was said."""
        return f"int(__import__('urllib.request').request.urlopen({self.url!r}, str({expression}).encode()).read())"


@pytest.fixture
def outside():
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            said = self.rfile.read(int(self.headers["Content-Length"])).decode()
            with lock:
                outside.messages.append(said)
                times = outside.messages.count(said)
            outside.open.wait()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(str(times).encode())

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:  # its threads are daemons
        outside = Outside(server.server_port)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield outside
        outside.open.set()
        server.shutdown()


@pytest.fixture
def flaky(outside):
    """The code of a function that counts its runs, told outside, and fails the first `times`."""

    def code(times, failure="raise RuntimeError('no')"):
        return f"""
from litefunc import InvalidData, Response
def handler(event, context):
    n = {outside.ask("'run'")}
    if n <= {times}:
        {failure}
    return n
"""

    code.count = lambda: outside.messages.count("run")
    return code


@pytest.fixture(scope="session")
def environments(tmp_path_factory):
    """Shared by the tests: installing libraries is the slow part."""
    return tmp_path_factory.mktemp("environments")
