import io
import json
import os
import stat
import subprocess
import sys
import time
from datetime import UTC, datetime

import pytest

from litefunc import actions
from litefunc.tokens import Token

TOKEN = Token("bb42380c", "release script", "client", {"shop": ["deploy"]}, "2026-12-30T00:00:00Z", None)


def month(data):
    return data / "actions" / f"{time.strftime('%Y-%m', time.gmtime())}.jsonl"


def codes(data, **filters):
    return [row["action"] for row in actions.read(data, **filters)["actions"]]


def test_a_row(data):
    before = time.time()
    actions.add(data, "deployment.activate", 204, token=TOKEN, project="shop", target="live", detail="0001 → 0002")
    [row] = actions.read(data)["actions"]
    assert before <= row.pop("time") <= time.time()
    assert row == {"token": "bb42380c", "name": "release script", "action": "deployment.activate",
                   "project": "shop", "target": "live", "detail": "0001 → 0002", "status": 204}  # fmt: skip
    assert stat.S_IMODE(month(data).stat().st_mode) == 0o600
    assert stat.S_IMODE((data / "actions").stat().st_mode) == 0o700


def test_without_a_token(data):
    actions.add(data, "token.create", 201)
    actions.add(data, "project.create", 201, token=TOKEN)
    found = actions.read(data, token="terminal")
    [row] = found["actions"]
    assert row["token"] is None and row["name"] is None
    assert {"id": "terminal", "name": None} in found["tokens"]


def test_filters(data):
    other = Token("3f9c1a2b", "old name", "management", {}, "2026-12-30T00:00:00Z", None)
    renamed = Token("3f9c1a2b", "ci", "management", {}, "2026-12-30T00:00:00Z", None)
    actions.add(data, "deployment.activate", 204, token=TOKEN, project="shop")
    actions.add(data, "function.publish", 200, token=other, project="blog")
    actions.add(data, "deployment.create", 201, token=renamed, project="blog")
    actions.add(data, "token.create", 201)
    assert codes(data, kind="deployment") == ["deployment.create", "deployment.activate"]
    assert codes(data, project="shop") == ["deployment.activate"]
    assert codes(data, token="3f9c1a2b") == ["deployment.create", "function.publish"]
    found = actions.read(data, kind="function", project="blog", token="3f9c1a2b")
    assert len(found["actions"]) == 1 and found["projects"] == ["blog", "shop"]
    assert sorted(found["tokens"], key=lambda t: t["id"]) == [
        {"id": "3f9c1a2b", "name": "ci"}, {"id": "bb42380c", "name": "release script"}, {"id": "terminal", "name": None}]  # fmt: skip


def test_saves_and_trials_are_asked_for(data):
    actions.add(data, "function.save", 200)
    actions.add(data, "function.run", 200, detail="id1")
    actions.add(data, "function.save", 403)
    actions.add(data, "function.run", 403, detail="id2")  # the function answered 403: the trial was not refused
    assert [(r["action"], r["status"]) for r in actions.read(data)["actions"]] == [("function.save", 403)]
    assert len(codes(data, minor=True)) == 4


def test_pages(data):
    for n in range(250):
        actions.add(data, "project.create", 201, target=str(n))
    pages, before = [], None
    while True:
        found = actions.read(data, before=before)
        pages.append([row["target"] for row in found["actions"]])
        if not found["more"]:
            break
        before = found["actions"][-1]["time"]
        actions.add(data, "project.create", 201, target="new")
    assert [len(page) for page in pages] == [100, 100, 50]
    assert sum(pages, []) == [str(n) for n in reversed(range(250))]


def test_a_year_is_kept(data, monkeypatch):
    monkeypatch.setattr(actions.time, "time", lambda: datetime(2026, 12, 31, 12, tzinfo=UTC).timestamp())
    folder = data / "actions"
    folder.mkdir(parents=True)
    for name in ("2025-11", "2025-12", "2026-11"):
        (folder / f"{name}.jsonl").touch()
    actions.add(data, "project.create", 201)
    assert sorted(f.stem for f in folder.iterdir()) == ["2025-12", "2026-11", "2026-12"]
    (folder / "2024-01.jsonl").touch()
    actions.add(data, "project.create", 201)
    assert (folder / "2024-01.jsonl").exists()


def test_damaged_lines(data):
    actions.add(data, "project.create", 201)
    good = month(data).read_bytes().strip()
    row = json.loads(good)
    bad = [good[:20], b"[1]", json.dumps(row | {"time": float("nan")}).encode(), json.dumps(row | {"name": "\ud800"}).encode()]
    with month(data).open("ab") as f:
        f.write(b"\n".join([*bad, good, good[:20]]))  # the last one is being written
    found = actions.read(data)
    assert found["damaged"] == 4 and len(found["actions"]) == 2


def test_after_a_line_cut_in_half(data):
    """The disk was full: what comes after does not end in the same line."""
    actions.add(data, "project.create", 201)
    month(data).write_bytes(month(data).read_bytes()[:-20])
    actions.add(data, "project.delete", 204)
    assert codes(data) == ["project.delete"] and actions.read(data)["damaged"] == 1


def test_long_and_strange_names(data):
    actions.add(data, "function.save", 404, project="p" * 5000, target="a\n<b>" + "x" * 5000, detail="d\ud800" * 5000)
    assert len([line for line in month(data).read_bytes().split(b"\n") if line]) == 1
    [row] = actions.read(data, minor=True)["actions"]
    assert row["target"] == ("a\n<b>" + "x" * 5000)[:300]
    assert len(row["project"]) == 300 and len(row["detail"]) == 1000


def test_two_programs_write_together(data):
    script = "import sys, pathlib\nfrom litefunc import actions\nfor _ in range(200):\n    actions.add(pathlib.Path(sys.argv[1]), 'project.create', 201, detail='x' * 1000)\n"
    running = [subprocess.Popen([sys.executable, "-c", script, str(data)]) for _ in range(4)]
    assert [p.wait() for p in running] == [0] * 4
    times = [json.loads(line)["time"] for file in sorted((data / "actions").iterdir()) for line in file.read_bytes().split(b"\n") if line]
    assert len(times) == 800 and times == sorted(times)
    assert actions.read(data)["damaged"] == 0


def test_it_cannot_be_written(data, capsys):
    data.mkdir()
    (data / "actions").touch()
    actions.add(data, "function.publish", 200)
    assert "function.publish" in capsys.readouterr().err


def test_not_even_the_reason_can_be_written(data, monkeypatch):
    class Closed(io.StringIO):
        def write(self, text):
            raise BrokenPipeError

    data.mkdir()
    (data / "actions").touch()
    monkeypatch.setattr(sys, "stderr", Closed())
    actions.add(data, "function.publish", 200)  # it has been published


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads everything")
def test_it_cannot_be_read(data):
    assert actions.read(data) == {"actions": [], "more": False, "damaged": 0, "projects": [], "tokens": []}
    actions.add(data, "project.create", 201)
    for path, mode in ((month(data), 0o600), (data / "actions", 0o700)):
        path.chmod(0)
        try:
            with pytest.raises(PermissionError):
                actions.read(data)
        finally:
            path.chmod(mode)


def test_few():
    assert actions.few("abc") == "a, b, c"
    assert actions.few("abcdefgh") == "a, b, c, d, e, +3"


def test_described():
    token = Token("3f9c1a2b", "ci", "client", {"shop/live": ["call"], "p": ["read", "write"]}, "2026-12-30T00:00:00Z", None)
    assert actions.described(token) == "ci (3f9c1a2b): shop/live: call; p: read, write"
    assert actions.described(Token("3f9c1a2b", "casa", "management", {}, "", None)) == "casa (3f9c1a2b): management"
