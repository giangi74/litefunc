import textwrap

import pytest

from litefunc.i18n import DEFAULT, language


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
    return data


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


@pytest.fixture(scope="session")
def environments(tmp_path_factory):
    """Shared by the tests: installing libraries is the slow part."""
    return tmp_path_factory.mktemp("environments")
