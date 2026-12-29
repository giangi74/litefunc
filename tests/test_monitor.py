import os

import pytest
from starlette.testclient import TestClient

from litefunc import monitor, sandbox
from litefunc.i18n import LANGUAGES
from litefunc.monitor import Monitor
from litefunc.sandbox import Isolation
from litefunc.server import create_app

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
    with TestClient(create_app(data, environments), base_url="http://localhost:8080") as client:
        assert client.get("/api/monitor").status_code == client.get("/api/monitor/disk").status_code == 401
        client.post("/api/password", json={"password": "una password lunga"})
        for _ in range(500):
            if client.get("/api/monitor").json()["samples"]:
                break
        else:
            pytest.fail("no samples")
        assert [d["name"] for d in client.get("/api/monitor/disk").json()] == ["functions", "log", "libraries"]


def test_says_whether_the_functions_are_isolated(data, environments, monkeypatch):
    monkeypatch.setattr(sandbox, "_check", lambda: Isolation(False, "refused", "isolation.timeout"))
    with TestClient(create_app(data, environments), base_url="http://localhost:8080") as client:
        client.post("/api/password", json={"password": "una password lunga"})
        found = client.get("/api/monitor", headers={"accept-language": "en"}).json()
        assert found.pop("isolation") == {"active": False, "reason": "refused", "detail": LANGUAGES["en"]["isolation.timeout"]}
        assert set(found) == {"available", "samples", "cores", "memory_limit"}
