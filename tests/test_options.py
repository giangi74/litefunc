import asyncio
import json

import httpx2
import pytest
from conftest import Caller, call_token, create_app

from litefunc.i18n import LANGUAGES
from litefunc.options import Options, read_options, write_options
from litefunc.server import Engine
from litefunc.tokens import TOKEN_HEADER

BASE = "http://localhost:8080"
CHOSEN = Options(name="Produzione", language="en", functions_url="https://functions.example.com", concurrent=2, waiting=0, log_days=90)


def write(data, content):
    data.mkdir(parents=True, exist_ok=True)
    (data / "settings.json").write_text(content if isinstance(content, str) else json.dumps(content))


def test_without_a_file_nothing_changes(data):
    assert read_options(data, Options()) == Options() == Options("", None, "", 4, 20, 30, None)


def test_only_what_changes_is_written(data):
    data.mkdir()
    write_options(data, CHOSEN, Options())
    assert read_options(data, Options()) == CHOSEN
    write_options(data, Options(concurrent=8), Options())
    assert json.loads((data / "settings.json").read_text()) == {"concurrent": 8}


def test_a_later_release_can_add_options(data):
    write(data, {"concurrent": 8, "invented": True})
    assert read_options(data, Options()) == Options(concurrent=8)


@pytest.mark.parametrize("wrong", [
    {"name": "x" * 41}, {"name": "a\nb"}, {"name": 1}, {"language": "xx"}, {"language": ["it"]},
    {"functions_url": "ftp://a.it"}, {"functions_url": "https://a.it/x"}, {"functions_url": "https://u:p@a.it"}, {"functions_url": "a.it"},
    {"functions_url": "https://a.it?x"}, {"functions_url": "https://a.it#x"}, {"functions_url": "https://a.it:99999"}, {"functions_url": "https://a b.it"},
    {"concurrent": 0}, {"concurrent": 65}, {"concurrent": True}, {"concurrent": 1.5}, {"waiting": -1}, {"waiting": 1001}, {"log_days": 7},
    {"schedules_stopped": 1},
])  # fmt: skip
def test_wrong_values(data, wrong):
    with pytest.raises(ValueError):
        Options(**wrong)
    write(data, wrong)
    with pytest.raises(ValueError):
        read_options(data, Options())


@pytest.mark.parametrize("content", ["{", "[]", "", {"concurrent": 0}, "[" * 100_000])
def test_a_damaged_file_stops_only_the_schedules(data, environments, deploy, content):
    deploy("f")
    write(data, content)
    app = create_app(data, environments)
    assert Caller(app, data, base_url=BASE).get("/d/f").status_code == 200
    engine = Engine(data, environments, 4, 20)
    assert engine.options == Options(schedules_stopped="", log_days=365) and engine.options_error  # nothing goes from the log either


def test_saving_repairs_a_damaged_file(data, environments):
    write(data, "{")
    engine = Engine(data, environments, 4, 20)
    engine.set_options(engine.options)
    assert engine.options_error is None
    assert Engine(data, environments, 4, 20).options.schedules_stopped == ""  # they start again only when someone says so


def test_a_file_damaged_while_running(data, environments, capsys):
    engine = Engine(data, environments, 4, 20)
    write(data, {"concurrent": 2})
    engine.refresh()
    assert engine.options == Options(concurrent=2) and engine.places.concurrent == 2
    write(data, "{")
    engine.refresh()
    engine.refresh()
    assert engine.options == Options(concurrent=2) and engine.options_error
    assert len(capsys.readouterr().err.splitlines()) == 1  # not one at each call
    write(data, {"concurrent": 3})
    engine.refresh()
    assert engine.options == Options(concurrent=3) and engine.options_error is None
    (data / "settings.json").unlink()
    engine.refresh()
    assert engine.options == Options()


def test_the_console_does_not_undo_a_change_by_hand(data, environments):
    client = Caller(create_app(data, environments), data, base_url=BASE)
    client.log_in()
    assert client.get("/api/settings").json()["values"]["log_days"] == 30
    write(data, {"log_days": 90, "name": "by hand"})
    assert client.put("/api/settings/schedules").status_code == 204
    found = json.loads((data / "settings.json").read_text())
    assert found.pop("schedules_stopped") and found == {"log_days": 90, "name": "by hand"}
    assert client.get("/api/settings").json()["values"]["name"] == client.get("/api/status").json()["name"] == "by hand"
    write(data, "{")
    for method in ("PUT", "DELETE"):  # what is in there can still be put right by hand: only who saves writes it again
        assert client.request(method, "/api/settings/schedules").status_code == 409
    assert (data / "settings.json").read_text() == "{"


def test_what_cannot_be_written_does_not_apply(data, environments, monkeypatch):
    engine = Engine(data, environments, 4, 20)

    def full(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("litefunc.options._replace", full)
    with pytest.raises(OSError):
        engine.set_options(CHOSEN)
    assert engine.options == Options() and (engine.places.concurrent, engine.places.waiting) == (4, 20)


def test_new_limits_apply_at_once(data, environments, deploy, outside):
    """With 1 and 0 the second call has no place; with 1 and 1 it waits; the third one has no place again."""
    outside.open.clear()
    deploy("f", f"def handler(event, context):\n    {outside.ask("'waiting'")}")
    app = create_app(data, environments)
    engine = app.routes[-1].endpoint

    async def scenario():
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url=BASE, headers={TOKEN_HEADER: call_token(data)}) as client:

            async def launch():
                task = asyncio.create_task(client.get("/d/f"))
                while not task.done() and engine.places.admitted.total() == before:
                    await asyncio.sleep(0.01)
                return task

            engine.set_options(Options(concurrent=1, waiting=0))
            before = engine.places.admitted.total()
            tasks = [await launch()]
            assert (await client.get("/d/f")).status_code == 503
            engine.set_options(Options(concurrent=1, waiting=1))
            before = engine.places.admitted.total()
            tasks.append(await launch())
            assert (await client.get("/d/f")).status_code == 503
            while not (engine.places.running.total() and engine.places.queue):
                await asyncio.sleep(0.01)
            assert (engine.places.running.total(), len(engine.places.queue)) == (1, 1)
            engine.set_options(Options())
            while engine.places.running.total() < 2:
                await asyncio.sleep(0.01)
            outside.open.set()
            assert [(await task).status_code for task in tasks] == [204, 204]
            assert engine.places.admitted.total() == engine.places.running.total() == 0

    asyncio.run(asyncio.wait_for(scenario(), 20))


def test_language_of_who_does_not_ask_for_one(data, environments):
    write(data, {"language": "en"})
    client = Caller(create_app(data, environments), data, base_url=BASE, headers={"accept-language": ""})

    def message(**headers):
        return client.get("/missing/f", headers=headers).json()["error"]["message"]

    assert message().startswith("the deployment") and message(**{"accept-language": "xx"}).startswith("the deployment")
    assert message(**{"accept-language": "it"}).startswith("il deployment")
    assert client.get("/api/projects").json()["error"]["message"] == LANGUAGES["en"]["token.missing"]
