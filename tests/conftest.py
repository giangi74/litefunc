import json
import textwrap
import zipfile
from functools import cached_property

import pytest
from starlette.testclient import TestClient

from litefunc.deployments import activate, create_deployment, create_version
from litefunc.functions import publish
from litefunc.i18n import DEFAULT, language
from litefunc.tokens import TOKEN_HEADER, Tokens


def call_token(data) -> str:
    """The secret of a new token that can call everything, and do nothing else."""
    return Tokens(data).create("caller", "client", {"*": ["call"]}, None)[1]


class Caller(TestClient):
    """Calls the functions with a token. To the API it does not send it: there the session counts, as in the console."""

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
        return request


@pytest.fixture(autouse=True)
def default_language(monkeypatch):
    """The tests must not depend on the language of the computer, nor on each other."""
    for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
        monkeypatch.delenv(name, raising=False)
    language.set(DEFAULT)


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

    def _add_wheel(draft, name, *requires):
        info = f"{name}-1.0.dist-info"
        files = {
            f"{name}.py": "",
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


@pytest.fixture
def flaky(tmp_path):
    """The code of a function that counts its runs in a file and fails the first `times`."""
    count = tmp_path / "count"

    def code(times, failure="raise RuntimeError('no')"):
        return f"""
from pathlib import Path
from litefunc import InvalidData, Response
def handler(event, context):
    count = Path({str(count)!r})
    n = len(count.read_text()) + 1 if count.exists() else 1
    count.write_text('x' * n)
    if n <= {times}:
        {failure}
    return n
"""

    code.count = lambda: len(count.read_text()) if count.exists() else 0
    return code


@pytest.fixture(scope="session")
def environments(tmp_path_factory):
    """Shared by the tests: installing libraries is the slow part."""
    return tmp_path_factory.mktemp("environments")
