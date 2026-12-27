import pytest

from litefunc import drafts
from litefunc.chains import create_chain, duplicate_chain
from litefunc.functions import EngineError
from litefunc.projects import (
    changed_variables,
    create_group,
    create_project,
    delete_project,
    group_file,
    list_groups,
    list_projects,
    project_folder,
    read_group,
)


def fails(code, work, *arguments):
    with pytest.raises(EngineError) as e:
        work(*arguments)
    assert e.value.code == code, e.value.message
    return e.value.message


def test_projects(data):
    assert list_projects(data) == []
    create_project(data, "shop")
    create_project(data, "api")  # reserved only for deployments
    (data / "projects/Not valid").mkdir()
    assert list_projects(data) == ["api", "shop"] and project_folder(data, "shop") == data / "projects/shop"
    for name, code in (("shop", 409), ("../x", 422), ("", 422)):
        fails(code, create_project, data, name)
    delete_project(data, "shop")
    for name in ("shop", "..", "../projects/api"):
        fails(404, project_folder, data, name)
        fails(404, delete_project, data, name)
    assert sorted(p.name for p in (data / "projects").iterdir()) == ["Not valid", "api"]


def test_groups(tmp_path):
    assert list_groups(tmp_path) == []
    create_group(tmp_path, "test")
    for name, code in (("test", 409), ("../x", 422)):
        fails(code, create_group, tmp_path, name)
    assert read_group(tmp_path, "test") == {}
    group_file(tmp_path, "test").write_text("A=1\nB='x y'\n")
    assert list_groups(tmp_path) == ["test"] and read_group(tmp_path, "test") == {"A": "1", "B": "x y"} and read_group(tmp_path, None) == {}
    fails(404, read_group, tmp_path, "missing")
    fails(404, group_file, tmp_path, "../test")


@pytest.mark.parametrize("content", [b"A=1\nsecret-1", b"A=secret-\xff"])
def test_unreadable_group_keeps_its_secrets(tmp_path, content):
    create_group(tmp_path, "test")
    group_file(tmp_path, "test").write_bytes(content)
    message = fails(500, read_group, tmp_path, "test")
    assert "«test»" in message and "secret" not in message


def test_changed_variables():
    assert changed_variables("A=1\nB=2\nC=3", "B=2\nA=9\nD=4") == {"added": ["D"], "changed": ["A"], "removed": ["C"]}
    assert changed_variables("broken", "A=1") == {"added": ["A"], "changed": [], "removed": []}


def test_functions_and_chains_share_the_names(data, project, make):
    make("a")
    create_chain(project, "c")
    fails(409, drafts.create, data, project, "c", "json")
    fails(409, drafts.duplicate_function, project, "a", "c")
    fails(409, create_chain, project, "a")
    fails(409, duplicate_chain, project, "c", "a")
    assert [p.name for p in (project / "functions").iterdir()] == ["a"] and [p.name for p in (project / "chains").iterdir()] == ["c.yaml"]
