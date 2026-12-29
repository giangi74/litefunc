import json
import os
import time

import pytest
from conftest import Caller, tick

from litefunc import monitor, sandbox
from litefunc.i18n import LANGUAGES
from litefunc.monitor import Monitor
from litefunc.sandbox import Isolation
from litefunc.server import create_app
from litefunc.state import STALE, engine_folder, read_state, silent_since

MB = 1024 * 1024


@pytest.fixture
def cgroup(tmp_path, monkeypatch):
    """The counters that Linux gives to a container. Returns a function that changes them."""
    folder = tmp_path / "cgroup"
    folder.mkdir()
    monkeypatch.setattr(monitor, "CGROUP", folder)

    def write(seconds=0, memory=100, cache=0, cpu_max="max 100000", memory_max="max"):
        (folder / "cpu.stat").write_text(f"usage_usec {round(seconds * 1_000_000)}\nuser_usec 5\n")
        (folder / "cpu.max").write_text(f"{cpu_max}\n")
        (folder / "memory.current").write_text(f"{memory * MB}\n")
        (folder / "memory.stat").write_text(f"anon 1\ninactive_file {cache * MB}\n")
        (folder / "memory.max").write_text(f"{memory_max}\n")

    write()
    return write


def test_cpu_and_memory(cgroup, data, environments, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(monitor.time, "monotonic", lambda: clock[0])
    m = Monitor(data, environments)
    cgroup(seconds=7, cpu_max="200000 100000", memory_max=512 * MB)
    m.sample()
    assert m.live()["samples"] == []  # a percentage needs two readings
    clock[0] += 10
    cgroup(seconds=12, memory=80, cache=30, cpu_max="200000 100000", memory_max=512 * MB)
    m.sample()
    live = m.live()
    [sample] = live["samples"]
    assert sample["cpu"] == 25  # 5 seconds of work out of 10, on 2 cores
    assert sample["memory"] == 50 * MB  # the cache of the files is not memory in use
    assert (live["available"], live["cores"], live["memory_limit"]) == (True, 2, 512 * MB)


def test_without_limits_counts_the_whole_machine(cgroup, data, environments):
    live = Monitor(data, environments).live()
    assert live["cores"] == os.process_cpu_count() and live["memory_limit"] > 512 * MB


def test_keeps_one_hour(cgroup, data, environments):
    m = Monitor(data, environments)
    for _ in range(400):
        m.sample()
    assert len(m.live()["samples"]) == 3600 / monitor.EVERY


def test_outside_a_container(data, environments, monkeypatch, tmp_path):
    monkeypatch.setattr(monitor, "CGROUP", tmp_path / "missing")
    m = Monitor(data, environments)
    m.sample()
    assert m.live() == {"available": False, "samples": [], "cores": None, "memory_limit": None}


def test_disk(data, make, tmp_path):
    def write(file, size):
        file.parent.mkdir(parents=True, exist_ok=True)
        with file.open("wb") as f:
            f.write(os.urandom(size))
            os.fsync(f.fileno())  # some disks assign the space only now

    draft = make("f")
    write(draft / "big", 200_000)
    write(data / "deployments/d/versions/0001.yaml", 100_000)
    write(data / "calls.db", 100_000)
    environments = tmp_path / "environments"
    m = Monitor(data, environments)
    disk = {d["name"]: d for d in m.disk()}
    assert list(disk) == ["functions", "log", "libraries"]
    assert 300_000 <= disk["functions"]["used"] < 400_000 and 100_000 <= disk["log"]["used"] < 200_000
    assert disk["libraries"]["used"] == 0  # the folder does not exist yet
    assert all(0 < d["free"] <= d["total"] for d in disk.values())

    write(environments / ".cache/lib", 200_000)
    (environments / "abc").mkdir()
    os.link(environments / ".cache/lib", environments / "abc/lib")  # uv links the files of its cache
    (environments / "abc/link").symlink_to(draft / "big")
    assert 200_000 <= m.disk()[2]["used"] < 300_000


def test_the_libraries_can_be_on_another_disk(data, tmp_path):
    """Through a link chosen by whoever installs LiteFunc. Those inside are not followed."""
    (tmp_path / "disk").mkdir()
    (tmp_path / "disk/lib").write_bytes(os.urandom(200_000))
    (tmp_path / "environments").symlink_to(tmp_path / "disk")
    assert Monitor(data, tmp_path / "environments").disk()[2]["used"] >= 200_000
    assert monitor._size(tmp_path / "environments") < 200_000


def test_service_samples_while_it_runs(cgroup, data, environments, monkeypatch):
    monkeypatch.setattr(monitor, "EVERY", 0.01)
    with Caller(create_app(data, environments), data, base_url="http://localhost:8080") as client:
        assert client.get("/api/monitor").status_code == client.get("/api/monitor/disk").status_code == 401
        client.log_in()
        for _ in range(500):
            if client.get("/api/monitor").json()["samples"]:
                break
        else:
            pytest.fail("no samples")
        assert [d["name"] for d in client.get("/api/monitor/disk").json()] == ["functions", "log", "libraries"]


def test_says_whether_the_functions_are_isolated(data, environments, monkeypatch):
    monkeypatch.setattr(sandbox, "check", lambda: Isolation(False, "refused", "isolation.timeout"))
    with Caller(create_app(data, environments), data, base_url="http://localhost:8080") as client:
        client.log_in()
        found = client.get("/api/monitor", headers={"accept-language": "en"}).json()
        assert found.pop("isolation") == {"active": False, "reason": "refused", "detail": LANGUAGES["en"]["isolation.timeout"]}
        assert set(found) == {"available", "samples", "cores", "memory_limit", "engine_silent"}


# ---------- the state that the engine leaves for the console ----------


def leave(data, **changes):
    """Changes what the engine has written."""
    file = engine_folder(data) / "state.json"
    file.write_text(json.dumps(json.loads(file.read_bytes()) | changes))


def test_state_on_disk(cgroup, data, environments, capsys):
    assert read_state(data) is None
    app = create_app(data, environments)
    tick(app)
    cgroup(seconds=1)
    tick(app)
    found = read_state(data)
    assert set(found) == {
        "time", "available", "samples", "cores", "memory_limit", "running", "waiting", "refused", "schedules_checked", "isolation",
        "unlogged", "settings_error", "schedules_stopped",
    }  # fmt: skip
    assert abs(found["time"] - time.time()) < 5 and len(found["samples"]) == 1
    assert (found["running"], found["refused"], found["unlogged"], found["settings_error"], found["schedules_stopped"]) == (0, 0, False, None, None)
    file = engine_folder(data) / "state.json"
    for wrong in ("{", "[]", "{}", json.dumps(found | {"time": "now"}), "\udcff"):
        file.write_text(wrong, errors="surrogateescape")
        assert read_state(data) is None, wrong
    file.unlink()
    file.mkdir()  # the disk refuses it
    capsys.readouterr()
    tick(app)
    tick(app)
    assert len(capsys.readouterr().err.splitlines()) == 1 and read_state(data) is None  # not one each time
    file.rmdir()
    tick(app)
    assert read_state(data)


def test_when_the_engine_is_silent():
    now = time.time()
    assert silent_since(None) == 0
    assert silent_since({"time": now - STALE + 1}) is None
    assert silent_since({"time": now - STALE - 1}) == now - STALE - 1


def test_the_page_says_that_the_engine_is_silent(data, environments):
    with Caller(create_app(data, environments), data, base_url="http://localhost:8080") as client:
        client.log_in()
        assert client.get("/api/monitor").json()["engine_silent"] is client.get("/api/status").json()["engine_silent"] is None
        last = time.time() - 60
        leave(data, time=last)
        assert client.get("/api/monitor").json()["engine_silent"] == client.get("/api/status").json()["engine_silent"] == last
        (engine_folder(data) / "state.json").unlink()
        found = client.get("/api/monitor").json()
        assert (found["engine_silent"], found["samples"], found["available"]) == (0, [], False)


def test_isolation_needs_both(data, environments, monkeypatch):
    refused = {"active": False, "reason": "refused", "detail": "isolation.timeout"}
    ubuntu = {"active": False, "reason": "ubuntu", "detail": "bwrap"}
    active = {"active": True, "reason": None, "detail": ""}
    with Caller(create_app(data, environments), data, base_url="http://localhost:8080") as client:
        client.log_in()

        def seen(engine, console):
            leave(data, isolation=engine)
            monkeypatch.setattr(sandbox, "check", lambda: Isolation(**console))
            [found, again] = [client.get(f"/api/{page}", headers={"accept-language": "en"}).json()["isolation"] for page in ("monitor", "status")]
            assert found == again
            return found

        assert seen(active, active) == active
        assert seen(active, ubuntu) == ubuntu
        assert seen(ubuntu, active) == ubuntu
        assert seen(refused, ubuntu) == refused | {"detail": LANGUAGES["en"]["isolation.timeout"]}


def test_the_notices_say_what_the_engine_sees(data, environments):
    """It is the one that starts the schedules. After a change it needs a moment to see it."""
    with Caller(create_app(data, environments), data, base_url="http://localhost:8080") as client:
        client.log_in()

        def notices():
            found, page = client.get("/api/status").json(), client.get("/api/settings").json()
            assert (found["settings_error"], found["schedules_stopped"]) == (page["error"], page["stopped"])
            return found["settings_error"], found["schedules_stopped"]

        assert notices() == (None, None)
        leave(data, settings_error="Permission denied", schedules_stopped="")
        assert notices() == ("Permission denied", "")
        leave(data, time=time.time() - 60)  # it does not count any more
        assert notices() == (None, None)
        leave(data, time=time.time())
        client.put("/api/settings/schedules")
        assert notices()[0] is None and notices()[1].endswith("Z")
