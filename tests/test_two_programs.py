"""Engine and console as they are installed: two processes that share only files. The engine answers whatever the console does."""

import os
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx2
import pytest
from conftest import management_token
from starlette.testclient import TestClient

from litefunc.call_log import CallLog
from litefunc.deployments import activate, create_deployment
from litefunc.server import create_engine
from litefunc.tokens import TOKEN_HEADER, Tokens

P = "/api/projects/p"
FINE = "def handler(event, context): return 1"


class Program:
    def __init__(self, command, data, environments, errors):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        env = os.environ | {"LITEFUNC_DATA": str(data), "LITEFUNC_ENVIRONMENTS": str(environments), "LITEFUNC_PORT": str(port)}
        env |= {"LITEFUNC_HOST": "127.0.0.1", "LANG": "it_IT.UTF-8"}
        self.errors = errors
        with errors.open("w") as out:
            self.process = subprocess.Popen([sys.executable, "-c", f"from litefunc import main; main([{command!r}])"], env=env, stderr=out)
        limits = httpx2.Limits(max_connections=100)
        self.client = httpx2.Client(base_url=f"http://127.0.0.1:{port}", headers={TOKEN_HEADER: management_token(data)}, timeout=30, limits=limits)

    def ready(self) -> bool:
        """False if it ended instead of answering."""
        while self.process.poll() is None:
            try:
                return self.client.get("/health").status_code == 200
            except httpx2.TransportError:
                time.sleep(0.05)
        return False

    def kill(self) -> None:
        """All of a sudden, as when the memory is over."""
        self.process.kill()
        self.process.wait()


@pytest.fixture
def start(data, environments, tmp_path):
    started = []

    def _start(command):
        started.append(Program(command, data, environments, tmp_path / f"{len(started)}.log"))
        return started[-1]

    yield _start
    for program in started:
        program.kill()
        program.client.close()


@pytest.fixture
def engine(start, deploy):
    deploy("f", FINE)
    program = start("serve")
    assert program.ready(), program.errors.read_text()
    return program


@pytest.fixture
def console(start, engine):
    program = start("console")
    assert program.ready(), program.errors.read_text()
    return program


def test_each_answers_only_for_itself(engine, console):
    assert engine.client.get("/d/f").text == "1"
    for path in ("/api/projects", "/api/status", "/console", "/console/console.js", "/"):
        assert engine.client.get(path).status_code == 404, path
    assert console.client.get("/api/projects").json() == ["p"]
    assert console.client.get("/console").status_code == 200 and console.client.get("/").headers["location"] == "/console"
    assert console.client.get("/d/f").status_code == 404
    assert console.client.get("/api/status").json()["engine_silent"] is None


def test_calls_go_on_without_the_console(engine, console, start, data):
    stop, answers = threading.Event(), []

    def call():
        while not stop.is_set():
            answers.append(engine.client.get("/d/f"))

    with ThreadPoolExecutor(3) as pool:
        for _ in range(3):
            pool.submit(call)
        try:
            for wait in (lambda: console.client.get(f"{P}/overview"), console.kill, lambda: start("console").ready()):
                before = len(answers)
                wait()
                while len(answers) < before + 20:
                    time.sleep(0.01)
        finally:
            stop.set()
    assert {r.status_code for r in answers} == {200}


def test_every_call_is_in_the_log_once(engine, start, data):
    first = start("console")
    assert first.ready()
    ids = [engine.client.get("/d/f").headers["x-call-id"] for _ in range(20)]
    assert first.client.get(f"{P}/overview").status_code == 200
    first.kill()
    ids += [engine.client.get("/d/f").headers["x-call-id"] for _ in range(20)]
    second = start("console")
    assert second.ready()
    assert second.client.get(f"/api/calls/{ids[-1]}").json()["status"] == 200
    second.kill()
    assert sorted(row["id"] for row in CallLog(data / "calls.db").recent()) == sorted(ids)


def test_the_token_of_a_call_reaches_the_console(engine, console, data):
    token, secret = Tokens(data).create("città", "client", {"p/d": ["call"]}, None)
    id = engine.client.get("/d/f", headers={TOKEN_HEADER: secret}).headers["x-call-id"]
    [call] = console.client.get("/api/deployments/d/calls").json()
    assert (call["id"], call["token"], call["token_name"]) == (id, token.id, "città")


def test_trials_take_no_place(engine, console, make, outside):
    outside.open.clear()
    make("slow", f"def handler(event, context):\n    {outside.ask("'here'")}\n    return 'done'")
    with ThreadPoolExecutor(22) as pool:
        trials = [pool.submit(console.client.get, f"{P}/functions/slow/run") for _ in range(22)]
        while len(outside.messages) < 2:
            assert not any(trial.done() for trial in trials), [trial.result().text for trial in trials if trial.done()]
            time.sleep(0.02)
        assert engine.client.get("/d/f").status_code == 200 and not any(trial.done() for trial in trials)
        time.sleep(0.3)
        assert len(outside.messages) == 2  # two together, twenty wait
        assert console.client.get(f"{P}/functions/slow/run").status_code == 503
        outside.open.set()
        assert {trial.result().text for trial in trials} == {"done"}


def test_the_console_works_without_the_engine(engine, console):
    engine.kill()
    file = console.client.get(f"{P}/functions/f/files/handler.py").json()
    saved = console.client.put(f"{P}/functions/f/files/handler.py", json={"text": "def handler(event, context): return 2", "fingerprint": file["fingerprint"]})
    assert saved.status_code < 300, saved.text
    assert console.client.post(f"{P}/functions/f/publish").status_code < 300
    assert console.client.get(f"{P}/functions/f/run").text == "2"


def test_one_engine_at_a_time(engine, start):
    second = start("serve")
    assert not second.ready() and second.process.returncode not in (0, None)
    assert "un altro motore" in second.errors.read_text() and "Traceback" not in second.errors.read_text()
    engine.kill()
    assert start("serve").ready()


def test_saved_options_reach_the_engine(engine, console, deploy, outside):
    outside.open.clear()
    deploy("slow", f"def handler(event, context):\n    {outside.ask("'here'")}")
    values = console.client.get("/api/settings").json()["values"]
    assert console.client.put("/api/settings", json=values | {"concurrent": 1, "waiting": 0}).status_code == 204
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(engine.client.get, "/d/slow")
        while not outside.messages:
            assert not first.done(), first.result().text
            time.sleep(0.02)
        assert engine.client.get("/d/f").status_code == 503
        outside.open.set()
        assert first.result().status_code == 204
    assert engine.client.get("/d/f").status_code == 200


def test_no_name_is_reserved(data, environments, deploy):
    """The addresses of the engine belong to the deployments, except /health alone."""
    deploy("f", "def handler(event, context): return context.deployment")
    client = TestClient(create_engine(data, environments), headers={TOKEN_HEADER: management_token(data)})
    for name in ("api", "console", "health"):
        create_deployment(data, "p", name, {"functions": {"f": "0001"}, "chains": {}, "variables": None})
        activate(data, name, "0001")
        assert client.get(f"/{name}/f").text == name
    assert client.get("/health").json() == {"ok": True}
