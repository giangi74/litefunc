import json
import multiprocessing
import re
import stat
import time
from datetime import UTC, datetime

import pytest

from litefunc import actions, main
from litefunc.deployments import create_deployment
from litefunc.functions import EngineError, publish
from litefunc.tokens import ON_PROJECTS, PERMISSIONS, Tokens


@pytest.fixture
def tokens(data, project):
    return Tokens(data)


def make_token(tokens, permissions, type="client"):
    return tokens.create("t", type, permissions, None)[0]


def refused(code, call, *arguments):
    with pytest.raises(EngineError) as e:
        call(*arguments)
    assert e.value.code == code
    return e.value.message


def test_a_secret_is_shown_once_and_never_stored(tokens, data):
    token, secret = tokens.create("ci", "client", {"p": ["deploy"]}, None)
    assert re.fullmatch(r"lf_[\w-]{43}", secret) and re.fullmatch(r"[0-9a-f]{8}", token.id)
    file = data / "tokens.json"
    assert secret not in file.read_text() and stat.S_IMODE(file.stat().st_mode) == 0o600
    assert Tokens(data).check(secret) == token == tokens.list()[0]


def test_the_latest_comes_first(tokens):
    made = [make_token(tokens, {"p": ["read"]}) for _ in range(3)]
    assert tokens.list() == made[::-1]


@pytest.mark.parametrize("given, allowed", [
    ({"p": ["read"]}, {"read"}),
    ({"p": ["call"]}, {"call"}),
    ({"p": ["deploy"]}, {"read", "deploy"}),
    ({"p": ["secrets"]}, {"read", "secrets"}),
    ({"*": ["write"]}, {"read", "write"}),
    ({"*": ["read"], "p": ["call"]}, {"read", "call"}),
    ({"q": ["write"]}, set()),
])  # fmt: skip
def test_permissions(tokens, data, given, allowed):
    (data / "projects/q").mkdir()
    token = make_token(tokens, given)
    assert {x for x in PERMISSIONS if token.allows(x, "p")} == allowed
    assert not token.allows("admin", "p")


@pytest.fixture
def deployments(make, data, project):
    """p has live and trial, q has other."""
    make("f")
    publish(project, "f")
    other = data / "projects/q"
    (other / "functions/f/draft").mkdir(parents=True)
    for file in (project / "functions/f/draft").iterdir():
        (other / "functions/f/draft" / file.name).write_bytes(file.read_bytes())
    publish(other, "f")
    for owner, name in (("p", "live"), ("p", "trial"), ("q", "other")):
        create_deployment(data, owner, name, {"functions": {"f": "1"}, "chains": {}, "variables": None})


@pytest.mark.parametrize("given, live, trial, whole, read, releases", [
    ({"p/live": ["call"]}, {"call"}, set(), set(), False, False),
    ({"p/live": ["deploy"]}, {"deploy"}, set(), set(), True, True),
    ({"p": ["call"], "p/trial": ["deploy"]}, {"call"}, {"call", "deploy"}, {"call"}, True, True),
    ({"*": ["deploy"]}, {"deploy"}, {"deploy"}, {"deploy"}, True, True),
    ({"q/other": ["call", "deploy"]}, set(), set(), set(), False, False),
])  # fmt: skip
def test_permissions_on_a_deployment(tokens, deployments, given, live, trial, whole, read, releases):
    token = make_token(tokens, given)
    for deployment, expected in (("live", live), ("trial", trial), (None, whole)):
        assert {x for x in ("call", "deploy") if token.allows(x, "p", deployment)} == expected, deployment
    assert token.allows("read", "p") == read
    assert token.releases("p") == releases


@pytest.mark.parametrize("given, allowed", [
    ({"*": ["monitor"]}, True), ({"*": ["read"]}, True), ({"*": ["deploy"]}, True), ({"*": ["secrets"]}, True), ({"*": ["write"]}, True),
    ({"*": ["call"]}, False), ({"p": ["read"]}, False), ({"p": ["write"]}, False),
    ({"p/live": ["deploy"]}, False),
])  # fmt: skip
def test_who_can_monitor(tokens, deployments, given, allowed):
    assert make_token(tokens, given).allows("monitor") is allowed


def test_monitor_opens_nothing_else(tokens):
    token = make_token(tokens, {"*": ["monitor"]})
    assert [x for x in PERMISSIONS if token.allows(x) or token.allows(x, "p") or token.allows(x, "p", "live")] == ["monitor"]
    assert not token.releases("p")


@pytest.mark.parametrize("scope", ["p", "p/live"])
def test_monitor_only_on_every_project(tokens, deployments, scope):
    refused(422, tokens.create, "t", "client", {scope: ["monitor"]}, None)


def test_every_project_needs_a_star(tokens, data):
    one, every = make_token(tokens, {"p": ["read"]}), make_token(tokens, {"*": ["read"]})
    (data / "projects/later").mkdir()
    assert not one.allows("read") and not one.allows("read", "later")
    assert every.allows("read") and every.allows("read", "later")


def test_management_can_do_everything(tokens):
    token = make_token(tokens, {}, "management")
    assert all(token.allows(x) and token.allows(x, "p") and token.allows(x, "p", "live") for x in ON_PROJECTS)
    assert token.allows("monitor")
    assert token.releases("p") and not token.allows("admin")


@pytest.mark.parametrize("name, type, permissions, expires, reason", [
    ("", "client", {"p": ["read"]}, None, "nome"),
    ("x" * 65, "client", {"p": ["read"]}, None, "nome"),
    ("a\nb", "client", {"p": ["read"]}, None, "nome"),
    (" a", "client", {"p": ["read"]}, None, "nome"),
    ("a", "admin", {}, None, "admin"),
    ("a", "client", {}, None, "permesso"),
    ("a", "client", [], None, "permesso"),
    ("a", "client", {"p": []}, None, "«p»"),
    ("a", "client", {"p": ["admin"]}, None, "«p»"),
    ("a", "client", {"p": "read"}, None, "«p»"),
    ("a", "client", {"missing": ["read"]}, None, "«missing»"),
    ("a", "client", {"p/missing": ["call"]}, None, "«missing»"),
    ("a", "client", {"p/live": ["read"]}, None, "«p/live»"),
    ("a", "client", {"p/live": ["call", "write"]}, None, "«p/live»"),
    ("a", "client", {"q/live": ["call"]}, None, "«live»"),
    ("a", "client", {"*/live": ["call"]}, None, r"«\*/live»"),
    ("a", "management", {"p": ["read"]}, None, "gestione"),
    ("a", "management", {}, "2020-01-01", "2020-01-01"),
    ("a", "management", {}, "domani", "domani"),
    ("a", "management", {}, 5, "scadenza"),
    ("a", "management", {}, "9999-12-31T23:00:00-05:00", "scadenza"),
])  # fmt: skip
def test_wrong_tokens(tokens, deployments, data, name, type, permissions, expires, reason):
    with pytest.raises(EngineError, match=reason) as e:
        tokens.create(name, type, permissions, expires)
    assert e.value.code == 422 and not (data / "tokens.json").exists()


def test_expiry(tokens, monkeypatch):
    assert tokens.create("a", "management", {}, "2099-03-27T10:00:00+02:00")[0].expires == "2099-03-27T08:00:00Z"
    today = datetime.now(UTC).date().isoformat()
    token, secret = tokens.create("today", "management", {}, today)
    assert token.expires == f"{today}T23:59:59Z" and tokens.check(secret) == token and not token.expired
    later = time.time() + 2 * 86400
    monkeypatch.setattr(time, "time", lambda: later)
    assert "«today»" in refused(401, tokens.check, secret)
    assert token in tokens.list() and token.expired


def test_revoked(tokens):
    token, secret = tokens.create("a", "management", {}, None)
    _, other = tokens.create("b", "management", {}, None)
    tokens.revoke(token.id)
    assert secret not in refused(401, tokens.check, secret)
    assert tokens.check(other).name == "b"
    refused(404, tokens.revoke, token.id)


def check_closed(tokens, data):
    """Nothing works and the file stays as it is."""
    file = data / "tokens.json"
    text = file.read_text()
    for call, arguments in ((tokens.list, ()), (tokens.check, ("lf_x",)), (tokens.create, ("a", "management", {}, None)), (tokens.revoke, ("a",))):
        message = refused(500, call, *arguments)
        assert not text or text not in message
    assert file.read_text() == text


@pytest.mark.parametrize("text", ["", "{", "[]", '{"a": 1}', '{"a": {"name": "x"}}'])
def test_a_damaged_file_lets_nobody_in(tokens, data, text):
    data.mkdir(exist_ok=True)
    (data / "tokens.json").write_text(text)
    check_closed(tokens, data)


@pytest.mark.parametrize("field, value", [
    ("name", ""), ("type", "admin"), ("permissions", {}), ("permissions", {"p": ["admin"]}), ("permissions", {"p/live": ["write"]}), ("permissions", {"p": ["monitor"]}),
    ("created", "yesterday"), ("expires", "2027-03-27"), ("expires", 5), ("hash", "à" * 64), ("extra", 1),
])  # fmt: skip
def test_one_wrong_entry_makes_the_file_unreadable(tokens, data, field, value):
    make_token(tokens, {"p": ["read"]})
    token = make_token(tokens, {"p": ["read"]})
    file = data / "tokens.json"
    content = json.loads(file.read_text())
    content[token.id][field] = value
    file.write_text(json.dumps(content))
    check_closed(tokens, data)


def create_five(data):
    for _ in range(5):
        Tokens(data).create("t", "management", {}, None)


def test_two_writers_lose_nothing(data, project):
    context = multiprocessing.get_context("spawn")
    writers = [context.Process(target=create_five, args=(data,)) for _ in range(8)]
    for writer in writers:
        writer.start()
    for writer in writers:
        writer.join()
    assert [writer.exitcode for writer in writers] == [0] * 8
    assert len(Tokens(data).list()) == 40


def test_create_from_the_terminal(data, monkeypatch, capsys):
    monkeypatch.setenv("LITEFUNC_DATA", str(data))
    main(["token", "create", "casa"])
    out, err = capsys.readouterr()
    token = Tokens(data).check(out.removesuffix("\n"))
    assert token.id in err and out.removesuffix("\n") not in err and (token.name, token.type) == ("casa", "management")
    left = datetime.fromisoformat(token.expires) - datetime.now(UTC)
    assert 89 <= left.days <= 90
    (data / "tokens.json").write_text("{")
    with pytest.raises(SystemExit, match="il file dei token non si legge"):
        main(["token", "create", "casa"])


def test_the_terminal_says_when_the_data_folder_cannot_be_used(tmp_path, monkeypatch):
    (tmp_path / "data").write_text("a file")
    monkeypatch.setenv("LITEFUNC_DATA", str(tmp_path / "data"))
    with pytest.raises(SystemExit, match="operazione sul disco non riuscita"):
        main(["token", "create", "casa"])


def test_the_terminal_leaves_a_row(data, environments, make, monkeypatch, capsys):
    make("f")
    monkeypatch.setenv("LITEFUNC_DATA", str(data))
    monkeypatch.setenv("LITEFUNC_ENVIRONMENTS", str(environments))
    main(["token", "create", "casa"])
    secret = capsys.readouterr().out.strip()
    main(["publish", "p/f"])
    capsys.readouterr()
    main(["publish", "p/f"])
    said = capsys.readouterr()
    assert said.out == "p/f 1\n" and "nulla è cambiato rispetto alla versione 1" in said.err
    for wrong in (["token", "create", " casa"], ["publish", "p/missing"], ["publish", "f"]):
        with pytest.raises(SystemExit):
            main(wrong)
    [token] = Tokens(data).list()
    published, created = actions.read(data)["actions"]
    del published["time"], created["time"]
    nobody = {"token": None, "name": None}
    assert created == nobody | {"action": "token.create", "project": None, "target": None, "detail": f"casa ({token.id}): management", "status": 201}
    assert published == nobody | {"action": "function.publish", "project": "p", "target": "f", "detail": "v1", "status": 200}
    assert all(secret.encode() not in file.read_bytes() for file in (data / "actions").iterdir())
