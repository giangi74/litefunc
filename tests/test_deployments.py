import json
import os
import shutil
import time
from datetime import datetime

import pytest

from litefunc import drafts
from litefunc.call_log import CallLog
from litefunc.deployments import (
    Release,
    activate,
    active_release,
    active_version,
    answers_anyone,
    create_deployment,
    create_version,
    delete_deployment,
    delete_version,
    deployments_by_project,
    deployments_using,
    describe,
    in_service,
    list_deployments,
    pause,
    paused,
    public_names,
    read_release,
    resume,
    scheduled,
)
from litefunc.executor import Outcome
from litefunc.functions import EngineError, publish
from litefunc.projects import create_project, create_variables, variables_file


@pytest.fixture(autouse=True)
def published(make, project):
    make("a")
    publish(project, "a")


def parts(**changes):
    return {"functions": {"a": "0001"}, "chains": {}, "variables": None} | changes


def fails(code, work, *arguments):
    with pytest.raises(EngineError) as e:
        work(*arguments)
    assert e.value.code == code, e.value.message
    return e.value.message


def test_versions_are_immutable_and_one_is_active(data):
    assert create_deployment(data, "p", "shop", parts()) == "0001"
    assert "nessuna versione attiva" in fails(404, active_release, data, "shop")
    activate(data, "shop", "0001")
    assert active_release(data, "shop") == Release("p", {"a": "0001"}, {}, None, "shop", "0001")
    assert not (data / "deployments/shop/versions/0001.yaml").stat().st_mode & 0o222
    assert create_version(data, "shop", parts()) == "0002" and active_release(data, "shop").version == "0001"
    activate(data, "shop", "0002")
    assert active_release(data, "shop").version == "0002"
    activate(data, "shop", "0001")
    assert active_release(data, "shop").version == "0001"
    fails(404, activate, data, "shop", "0009")
    fails(404, activate, data, "shop", "../../x")


def test_numbers_are_never_reused(data):
    create_deployment(data, "p", "shop", parts())
    create_version(data, "shop", parts())
    delete_version(data, "shop", "0002")
    assert create_version(data, "shop", parts()) == "0003"


def test_what_cannot_be_deleted(data):
    create_deployment(data, "p", "shop", parts())
    fails(409, delete_version, data, "shop", "0001")  # the only one
    create_version(data, "shop", parts())
    activate(data, "shop", "0002")
    fails(409, delete_version, data, "shop", "0002")  # active
    fails(404, delete_version, data, "shop", "0009")
    delete_version(data, "shop", "0001")
    delete_deployment(data, "shop")
    fails(404, delete_deployment, data, "shop")
    assert list((data / "deployments").iterdir()) == [] and create_deployment(data, "p", "shop", parts()) == "0001"


@pytest.mark.parametrize("change, expected", [
    ({"functions": {}}, "almeno una funzione"),
    ({"functions": {"a": "0009"}}, "0009"),
    ({"functions": {"a": "draft"}}, "draft"),
    ({"functions": {"a": 1}}, "functions"),
    ({"functions": {"../a": "0001"}}, "non esiste"),
    ({"variables": "prod"}, "prod"),
    ({"chains": {"c": "steps: ["}}, "«c».*YAML"),
    ({"chains": {"c": ["x"]}}, "chains"),
    ({"chains": {"c": "steps: [{function: a}, {function: b}]"}}, "«c».*passo 2.*«b»"),
    ({"chains": {"a": "steps: [{function: a}]"}}, "«a»"),
    ({"chains": {"../c": "steps: [{function: a}]"}}, "nome"),
])  # fmt: skip
def test_wrong_parts_are_refused(data, change, expected):
    with pytest.raises(EngineError, match=expected) as e:
        create_deployment(data, "p", "shop", parts(**change))
    assert e.value.code == 422 and not (data / "deployments").exists()
    create_deployment(data, "p", "shop", parts())
    with pytest.raises(EngineError, match=expected):
        create_version(data, "shop", parts(**change))
    assert [v["version"] for v in describe(data, "shop")["versions"]] == ["0001"]


def test_names_of_deployments(data):
    for name in ("../x", "", "A"):
        fails(422, create_deployment, data, "p", name, parts())
    create_project(data, "q")
    create_deployment(data, "p", "shop", parts())
    fails(409, create_deployment, data, "p", "shop", parts())  # one name for all the projects
    assert list_deployments(data, "p") == [{"name": "shop", "active": None}] and list_deployments(data, "q") == []
    for name in ("missing", "..", "../projects"):
        fails(404, active_release, data, name)
        fails(404, describe, data, name)


def test_names_and_texts_survive_yaml(data, make, project):
    for name in ("yes", "123", "1e3"):
        make(name)
        publish(project, name)
    text = "steps:  \r\n  - { function: yes }\r\n# perché\n\n"
    functions = {"yes": "0001", "123": "0001", "1e3": "0001"}
    create_deployment(data, "p", "null", parts(functions=functions, chains={"on": text}))
    release = read_release(data, "null", "0001")
    assert release.functions == functions and release.chains == {"on": text}


def test_chain_is_readable_in_the_file(data):
    create_deployment(data, "p", "shop", parts(chains={"c": "steps:\n  - { function: a }  # why\n"}))
    assert "steps:\n      - { function: a }  # why\n" in (data / "deployments/shop/versions/0001.yaml").read_text()


def test_describe_and_who_uses_what(data, project):
    create_variables(project, "prod")
    create_deployment(data, "p", "shop", parts(variables="prod"))
    activate(data, "shop", "0001")
    create_version(data, "shop", parts(chains={"c": "steps: [{function: a}]"}))
    found = describe(data, "shop")
    assert (found["name"], found["project"], found["active"]) == ("shop", "p", "0001")
    second, first = found["versions"]
    assert first["created"].endswith("Z") and first | {"created": None} == {
        "version": "0001", "created": None, "active": True, "variables": "prod", "functions": {"a": "0001"}, "chains": {},
    }  # fmt: skip
    assert (second["version"], second["active"], second["variables"], second["chains"]) == ("0002", False, None, {"c": "steps: [{function: a}]"})
    assert deployments_using(data, "p", function="a") == [
        {"name": "shop", "version": "0002", "active": False}, {"name": "shop", "version": "0001", "active": True},
    ]  # fmt: skip
    assert deployments_using(data, "p", variables="prod") == [{"name": "shop", "version": "0001", "active": True}]
    assert deployments_using(data, "p", function="b") == deployments_using(data, "q", function="a") == []


def test_activating_checks_again(data, project):
    create_variables(project, "prod")
    create_deployment(data, "p", "shop", parts(variables="prod"))
    variables_file(project, "prod").unlink()  # by hand
    assert "prod" in fails(422, activate, data, "shop", "0001")
    fails(404, active_release, data, "shop")


def test_a_strict_function_is_not_in_service_without_its_variables(data, project, make):
    for name, strict in (("mail", "true"), ("sms", "true"), ("note", "false")):
        make(name, yaml=f"variables: {{ names: [HOST, {name.upper()}_KEY], strict: {strict} }}")
        publish(project, name)
    functions = {"mail": "0001", "sms": "0001", "note": "0001"}
    message = fails(422, create_deployment, data, "p", "shop", parts(functions=functions))
    assert all(word in message for word in ("«mail»", "MAIL_KEY", "«sms»", "SMS_KEY", "non usa variabili")) and "note" not in message
    create_variables(project, "live")
    variables_file(project, "live").write_text("HOST=secret-1\nMAIL_KEY=secret-2\nSMS_KEY=")
    message = fails(422, create_deployment, data, "p", "shop", parts(functions=functions, variables="live"))
    assert "«live»" in message and "SMS_KEY" in message and "mail" not in message and "HOST" not in message and "secret" not in message
    variables_file(project, "live").write_text("HOST=1\nMAIL_KEY=1\nSMS_KEY=1")
    create_deployment(data, "p", "shop", parts(functions=functions, variables="live"))  # note only warns
    variables_file(project, "live").write_text("HOST=1\nMAIL_KEY=1")  # by hand
    assert "SMS_KEY" in fails(422, activate, data, "shop", "0001")
    assert "SMS_KEY" in fails(422, create_version, data, "shop", parts(functions=functions, variables="live"))
    activate_anyway = data / "deployments/shop/active"
    activate_anyway.write_text("0001")
    [service] = in_service(data, "p")
    assert service["problems"] == {"variables": None, "names": {}}  # what is in service goes on answering


@pytest.mark.parametrize("content", ["project: [", "", "project: p\nfunctions: [a]", "functions: {a: '0001'}", "\x00"])
def test_unreadable_version_does_not_block_the_others(data, content):
    create_deployment(data, "p", "shop", parts())
    create_version(data, "shop", parts())
    file = data / "deployments/shop/versions/0002.yaml"
    file.chmod(0o644)
    file.write_text(content)
    fails(500, read_release, data, "shop", "0002")
    broken, good = describe(data, "shop")["versions"]
    assert (broken["version"], broken["active"], good["functions"]) == ("0002", False, {"a": "0001"}) and "0002" in broken["error"]
    assert list_deployments(data, "p") == [{"name": "shop", "active": None}]
    activate(data, "shop", "0001")
    assert create_version(data, "shop", parts()) == "0003"
    delete_version(data, "shop", "0002")


def test_active_version_deleted_by_hand(data):
    create_deployment(data, "p", "shop", parts())
    create_version(data, "shop", parts())
    activate(data, "shop", "0002")
    (data / "deployments/shop/versions/0002.yaml").unlink()
    assert "0002" in fails(500, active_release, data, "shop")


def test_published_versions_can_still_grow(data, project, make):
    """A new version of a function changes nothing in the deployments."""
    create_deployment(data, "p", "shop", parts())
    activate(data, "shop", "0001")
    publish(project, "a")
    assert len(drafts.list_versions(project, "a")) == 2 and active_release(data, "shop").functions == {"a": "0001"}


def test_in_service(data):
    create_deployment(data, "p", "never", parts())
    create_deployment(data, "p", "shop", parts())
    activate(data, "shop", "0001")
    create_version(data, "shop", parts())
    [shop] = in_service(data, "p")
    assert (shop["name"], shop["version"], shop["release"].functions, shop["error"]) == ("shop", "0001", {"a": "0001"}, None)
    assert shop["problems"] == {"variables": None, "names": {}} and shop["paused"] == {}
    file = data / "deployments/shop/versions/0001.yaml"
    file.chmod(0o644)
    file.write_text("project: [")
    [shop] = in_service(data, "p")
    assert (shop["release"], shop["problems"], shop["paused"]) == (None, None, {}) and "0001" in shop["error"]
    assert (active_version(data, "never"), active_version(data, "shop")) == (None, "0001")
    fails(404, active_version, data, "missing")


def test_deployments_by_project(data):
    shutil.copytree(data / "projects/p", data / "projects/q")
    for project, name in (("p", "shop"), ("p", "api-2"), ("q", "other"), ("q", "lost")):
        create_deployment(data, project, name, parts())
    activate(data, "shop", "0001")
    file = data / "deployments/lost/versions/0001.yaml"
    file.chmod(0o644)
    file.write_text("project: [")
    p, q = [{"name": "api-2", "active": None}, {"name": "shop", "active": "0001"}], [{"name": "other", "active": None}]
    assert deployments_by_project(data) == {"p": p, "q": q}  # "lost" cannot be read: nobody knows whose it is
    assert (list_deployments(data, "p"), list_deployments(data, "q")) == (p, q)


def test_trials_of_a_recreated_deployment(data):
    """Numbers start again from 0001: the trials of the old one do not count."""
    log, now = CallLog(data / "calls.db"), time.time()  # recent times: what is older than 30 days is deleted
    for name, ago, status, version, test in (
        ("f", 100, 200, "0001", True), ("f", 50, 500, "0001", True), ("chains/c", 80, 200, "0001", True),
        ("f", 20, 200, "0001", False), ("f", 10, 200, "0002", True),
    ):  # fmt: skip
        outcome = Outcome(status, None, {}, b"", None, "", 5)
        log.add(str(ago), name, "0001", now - ago, outcome, project="p", deployment="shop", deployment_version=version, test=test)
    f, c = {"start": now - 50, "status": 500}, {"start": now - 80, "status": 200}
    assert log.trials("shop", "0001", 0) == {"f": f, "chains/c": c}
    assert log.trials("shop", "0001", now - 60) == {"f": f}


# ---------- functions that start by themselves ----------

EVERY_DAY = "schedule: { timezone: Europe/Rome, times: [{ cron: '0 7 * * *' }] }"


@pytest.fixture
def shop(data, make, project):
    """In service: report and clean start by themselves, a answers to HTTP calls. Version 0002 has only a."""
    for name in ("report", "clean"):
        make(name, yaml=EVERY_DAY)
        publish(project, name)
    create_deployment(data, "p", "shop", parts(functions={"a": "0001", "report": "0001", "clean": "0001"}))
    create_version(data, "shop", parts())
    activate(data, "shop", "0001")
    return data / "deployments/shop/paused.json"


def now_paused(data):
    return paused(data, active_release(data, "shop"))


def test_scheduled_functions(data, shop, project):
    found = scheduled(data, active_release(data, "shop"))
    assert {name: schedule.timezone for name, schedule in found.items()} == {"report": "Europe/Rome", "clean": "Europe/Rome"}
    settings = project / "functions/clean/versions/0001/function.yaml"
    settings.chmod(0o644)
    settings.write_text("schedule: [")
    assert list(scheduled(data, active_release(data, "shop"))) == ["report"]


def test_pause_and_resume(data, shop):
    assert now_paused(data) == {}
    pause(data, "shop", "report")
    since = now_paused(data)["report"]
    assert abs(datetime.fromisoformat(since).timestamp() - time.time()) < 60
    shop.write_text('{"report": "2026-12-27T09:40:00Z"}')
    pause(data, "shop", "report")
    assert now_paused(data) == {"report": "2026-12-27T09:40:00Z"} == in_service(data, "p")[0]["paused"]
    assert not resume(data, "shop", "clean")
    assert list(now_paused(data)) == ["report"]
    assert resume(data, "shop", "report")
    assert now_paused(data) == {} and active_release(data, "shop").version == "0001"


def test_only_scheduled_functions_can_be_paused(data, shop):
    create_deployment(data, "p", "idle", parts())
    for name, function in (("shop", "a"), ("shop", "missing"), ("idle", "a"), ("missing", "a")):
        fails(404, pause, data, name, function)
    fails(404, resume, data, "missing", "a")
    assert not shop.exists()


def test_pause_survives_other_versions(data, shop):
    pause(data, "shop", "report")
    before = now_paused(data)
    activate(data, "shop", "0002")
    assert now_paused(data) == {} and list(paused(data, read_release(data, "shop", "0001"))) == ["report"]
    activate(data, "shop", "0001")
    assert now_paused(data) == before


@pytest.mark.parametrize("content", ["[", "[]", '{"report": 5}', "\ufffd"])
def test_unreadable_pauses_stop_everything(data, shop, content):
    shop.write_text(content)
    assert now_paused(data) == {"report": "", "clean": ""}
    resume(data, "shop", "report")
    assert now_paused(data) == {"clean": ""} == json.loads(shop.read_text())


def test_pauses_that_cannot_be_opened_stop_everything(data, shop):
    pause(data, "shop", "report")
    shop.chmod(0)
    assert now_paused(data) == {"report": "", "clean": ""}


def test_public_names(data, make, project):
    functions = {
        "open": "public: true",
        "closed": "",
        "timed": 'public: true\nschedule: {timezone: UTC, times: [{cron: "0 8 * * *"}]}',
        "broken": "public: true",
    }
    for name, yaml in functions.items():
        make(name, yaml=yaml)
        publish(project, name)
    broken = project / "functions/broken/versions/0001/function.yaml"
    broken.chmod(0o644)
    broken.write_text("public: true\ntimeout: !!bool maybe")  # PyYAML fails here with a KeyError
    step = "steps: [{function: closed}]"
    chains = {"z-open": f"{step}\npublic: true", "a-closed": "steps: [{function: open}]", "damaged": "public: true"}
    release = Release("p", {name: "0001" for name in functions}, chains)
    assert public_names(data, release) == ["open", "z-open"]
    for name in ("closed", "timed", "broken", "a-closed", "damaged", "missing", "../open"):
        assert answers_anyone(data, release, name) is False, name
    # a call runs the chain before the function with the same name
    assert answers_anyone(data, Release("p", {"open": "0001"}, {"open": step}), "open") is False
    for unreadable in (Release("p", {"open": "0002"}), Release("p", {"open": "draft"}), Release("gone", {"open": "0001"})):
        assert answers_anyone(data, unreadable, "open") is False


def test_a_file_is_on_the_disk_before_it_takes_the_place_of_the_old_one(data, monkeypatch):
    """Otherwise after a power cut it could be empty."""
    create_deployment(data, "p", "live", parts())
    fsync, replace, done = os.fsync, os.replace, []
    monkeypatch.setattr(os, "fsync", lambda file: (done.append(os.fstat(file).st_size), fsync(file)))
    monkeypatch.setattr(os, "replace", lambda *files: (done.append(files[1].name), replace(*files)))
    activate(data, "live", "0001")
    assert done == [4, "active"]
