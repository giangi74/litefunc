import pytest

from litefunc import drafts
from litefunc.chains import create_chain, duplicate_chain
from litefunc.functions import EngineError
from litefunc.projects import (
    changed_variables,
    create_group,
    create_project,
    create_variables,
    delete_project,
    list_groups,
    list_projects,
    list_variables,
    members,
    project_folder,
    read_variables,
    users_of,
    variables_file,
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


def test_variables(tmp_path):
    assert list_variables(tmp_path) == []
    create_variables(tmp_path, "test")
    for name, code in (("test", 409), ("../x", 422)):
        fails(code, create_variables, tmp_path, name)
    assert read_variables(tmp_path, "test") == {}
    variables_file(tmp_path, "test").write_text("A=1\nB='x y'\n")
    assert list_variables(tmp_path) == ["test"] and read_variables(tmp_path, "test") == {"A": "1", "B": "x y"} and read_variables(tmp_path, None) == {}
    fails(404, read_variables, tmp_path, "missing")
    fails(404, variables_file, tmp_path, "../test")


@pytest.mark.parametrize("content", [b"A=1\nsecret-1", b"A=secret-\xff"])
def test_unreadable_variables_keep_their_secrets(tmp_path, content):
    create_variables(tmp_path, "test")
    variables_file(tmp_path, "test").write_bytes(content)
    message = fails(500, read_variables, tmp_path, "test")
    assert "«test»" in message and "secret" not in message


@pytest.fixture
def live(tmp_path):
    """The example of the guide: variables with three names, and the group that puts them one after the other."""
    for name, text in (("common", "SMTP_HOST=mail.test\nLANG=it"), ("mail-live", "SMTP_HOST=mail.live\nSMTP_USER=shop"), ("db-live", "DB_HOST=db.live")):
        create_variables(tmp_path, name)
        variables_file(tmp_path, name).write_text(text)
    create_group(tmp_path, "live", ["common", "mail-live", "db-live"])
    return tmp_path


def test_in_a_group_the_last_one_wins(live):
    assert members(live, "live") == ["common", "mail-live", "db-live"] and members(live, "common") == ["common"]
    assert read_variables(live, "live") == {"SMTP_HOST": "mail.live", "LANG": "it", "SMTP_USER": "shop", "DB_HOST": "db.live"}
    create_group(live, "reversed", ["mail-live", "common"])
    assert read_variables(live, "reversed") == {"SMTP_HOST": "mail.test", "SMTP_USER": "shop", "LANG": "it"}
    variables_file(live, "db-live").write_text("LANG=")
    assert read_variables(live, "live")["LANG"] == ""  # an empty value is a value
    assert (list_variables(live), list_groups(live)) == (["common", "db-live", "mail-live"], ["live", "reversed"])
    assert users_of(live, "common") == ["common", "live", "reversed"] and users_of(live, "db-live") == ["db-live", "live"]


def test_what_a_change_would_give(live):
    """Without writing anything."""
    assert read_variables(live, "live", {"db-live": {"LANG": "en"}})["LANG"] == "en"
    assert read_variables(live, "live", {"live": ["mail-live", "common"]})["SMTP_HOST"] == "mail.test"
    assert read_variables(live, "common", {"common": {"A": "1"}}) == {"A": "1"}
    assert read_variables(live, "live")["LANG"] == "it" and members(live, "live")[0] == "common"


def test_a_group_written_in_the_first_way(live):
    """They were called metagroups, made of groups."""
    (live / "variables/live.yaml").write_text("groups: [mail-live, common]")
    assert members(live, "live") == ["mail-live", "common"]


def test_groups_and_variables_share_the_names(live):
    assert "«live»" in fails(409, create_variables, live, "live")
    assert "«common»" in fails(409, create_group, live, "common", ["db-live"])
    fails(409, create_group, live, "live", ["common"])
    fails(422, create_group, live, "Not valid", ["common"])
    (live / "variables/common.yaml").write_text("variables: [db-live]")  # by hand: the variables go on as before
    assert read_variables(live, "common")["LANG"] == "it" and "common" not in list_groups(live)


@pytest.mark.parametrize("wrong", [[], ["common", "common"], ["live"], ["nothing"], ["../common"]])
def test_wrong_variables_in_a_group(live, wrong):
    fails(422, create_group, live, "other", wrong)
    assert list_groups(live) == ["live"]


@pytest.mark.parametrize("text", ["", "variables: common", "variables: []", "variables: [common, common]", "variables: [", "a: 1", "variables: [common]\ngroups: [common]", "[variables]", "\x00"])
def test_a_damaged_group_says_which_one(live, text):
    (live / "variables/live.yaml").write_text(text)
    assert "«live»" in fails(500, read_variables, live, "live")


def test_variables_that_disappear_stop_the_group(live):
    """Going on without it would give wrong values in silence."""
    variables_file(live, "mail-live").unlink()
    message = fails(404, read_variables, live, "live")
    assert "«mail-live»" in message and "«live»" in message
    variables_file(live, "common").write_text("only-a-secret")
    message = fails(500, read_variables, live, "live")
    assert "«common»" in message and "secret" not in message
    fails(404, read_variables, live, "../projects")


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
