import pytest

from litefunc import drafts
from litefunc.chains import create_chain, duplicate_chain
from litefunc.functions import EngineError
from litefunc.projects import (
    changed_variables,
    create_group,
    create_metagroup,
    create_project,
    delete_project,
    group_file,
    list_groups,
    list_metagroups,
    list_projects,
    members,
    project_folder,
    read_group,
    users_of,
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


@pytest.fixture
def live(tmp_path):
    """The example of the guide: three groups, and the metagroup that puts one after the other."""
    for name, text in (("common", "SMTP_HOST=mail.test\nLANG=it"), ("mail-live", "SMTP_HOST=mail.live\nSMTP_USER=shop"), ("db-live", "DB_HOST=db.live")):
        create_group(tmp_path, name)
        group_file(tmp_path, name).write_text(text)
    create_metagroup(tmp_path, "live", ["common", "mail-live", "db-live"])
    return tmp_path


def test_in_a_metagroup_the_last_one_wins(live):
    assert members(live, "live") == ["common", "mail-live", "db-live"] and members(live, "common") == ["common"]
    assert read_group(live, "live") == {"SMTP_HOST": "mail.live", "LANG": "it", "SMTP_USER": "shop", "DB_HOST": "db.live"}
    create_metagroup(live, "reversed", ["mail-live", "common"])
    assert read_group(live, "reversed") == {"SMTP_HOST": "mail.test", "SMTP_USER": "shop", "LANG": "it"}
    group_file(live, "db-live").write_text("LANG=")
    assert read_group(live, "live")["LANG"] == ""  # an empty value is a value
    assert (list_groups(live), list_metagroups(live)) == (["common", "db-live", "mail-live"], ["live", "reversed"])
    assert users_of(live, "common") == ["common", "live", "reversed"] and users_of(live, "db-live") == ["db-live", "live"]


def test_what_a_change_would_give(live):
    """Without writing anything."""
    assert read_group(live, "live", {"db-live": {"LANG": "en"}})["LANG"] == "en"
    assert read_group(live, "live", {"live": ["mail-live", "common"]})["SMTP_HOST"] == "mail.test"
    assert read_group(live, "common", {"common": {"A": "1"}}) == {"A": "1"}
    assert read_group(live, "live")["LANG"] == "it" and members(live, "live")[0] == "common"


def test_metagroups_and_groups_share_the_names(live):
    assert "«live»" in fails(409, create_group, live, "live")
    assert "«common»" in fails(409, create_metagroup, live, "common", ["db-live"])
    fails(409, create_metagroup, live, "live", ["common"])
    fails(422, create_metagroup, live, "Not valid", ["common"])
    (live / "variables/common.yaml").write_text("groups: [db-live]")  # by hand: the group goes on as before
    assert read_group(live, "common")["LANG"] == "it" and "common" not in list_metagroups(live)


@pytest.mark.parametrize("wrong", [[], ["common", "common"], ["live"], ["nothing"], ["../common"]])
def test_wrong_groups_in_a_metagroup(live, wrong):
    fails(422, create_metagroup, live, "other", wrong)
    assert list_metagroups(live) == ["live"]


@pytest.mark.parametrize("text", ["", "groups: common", "groups: []", "groups: [common, common]", "groups: [", "a: 1", "groups: [common]\nother: 1", "\x00"])
def test_a_damaged_metagroup_says_which_one(live, text):
    (live / "variables/live.yaml").write_text(text)
    assert "«live»" in fails(500, read_group, live, "live")


def test_a_group_that_disappears_stops_the_metagroup(live):
    """Going on without it would give wrong values in silence."""
    group_file(live, "mail-live").unlink()
    message = fails(404, read_group, live, "live")
    assert "«mail-live»" in message and "«live»" in message
    group_file(live, "common").write_text("only-a-secret")
    message = fails(500, read_group, live, "live")
    assert "«common»" in message and "secret" not in message
    fails(404, read_group, live, "../projects")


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
