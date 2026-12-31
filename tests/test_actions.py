import errno
import fcntl
import io
import json
import os
import stat
import subprocess
import sys
import threading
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


def test_groups_of_variables_under_their_first_name(data):
    """They were called metagroups: the rows written then have the text, and the filter, of those of today."""
    actions.add(data, "metagroup.create", 201, project="p")
    assert [row["action"] for row in actions.read(data, kind="variables")["actions"]] == ["variables.create_group"]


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


def write(data, month, *rows):
    """Lines written by hand, from pairs of time and target."""
    folder = data / "actions"
    folder.mkdir(parents=True, exist_ok=True)
    row = {"token": "bb42380c", "name": "ci", "action": "project.create", "project": None, "detail": None, "status": 201}
    (folder / f"{month}.jsonl").write_text("".join(json.dumps(row | {"time": time, "target": target}) + "\n" for time, target in rows))


def test_rows_out_of_order(data):
    """The clock has gone back. With the same time, the last one written comes first."""
    write(data, "2026-11", (5, "a"), (9, "b"), (5, "c"))
    write(data, "2026-12", (5, "d"), (7, "e"), (5, "f"))
    assert [row["target"] for row in actions.read(data)["actions"]] == ["b", "e", "f", "d", "c", "a"]
    assert [row["target"] for row in actions.read(data, before=9)["actions"]] == ["e", "f", "d", "c", "a"]


def test_a_month_that_disappears_while_reading(data):
    write(data, "2026-12", (1, "a"))
    (data / "actions/2025-11.jsonl").symlink_to("gone")  # in the list of the files, but not there any more
    found = actions.read(data)
    assert [row["target"] for row in found["actions"]] == ["a"] and found["damaged"] == 0


def test_projects_to_choose_from(data):
    """Those there are, and those of the rows. Not the names that a refused attempt can invent."""
    (data / "projects/quiet").mkdir(parents=True)
    for n in range(300):
        actions.add(data, "function.create", 403, token=TOKEN, project=f"invented{n}")
    actions.add(data, "project.delete", 204, token=TOKEN, project="deleted")
    found = actions.read(data)
    assert found["projects"] == ["deleted", "quiet"]
    assert found["actions"][1]["project"] == "invented299" and found["more"]
    assert actions.read(data, project="invented7")["actions"][0]["status"] == 403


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


def test_the_secret_of_a_token_in_an_address(data):
    secret = "lf_" + "aB3-_" * 8 + "xyz"
    for text in (secret, secret[: len(secret) // 2], f"rules/{secret}.txt", "x" * 290 + secret):  # the last one would be cut in the middle
        actions.add(data, "function.save", 404, project=text, target=text, detail=text)
    assert b"lf_" not in month(data).read_bytes()
    assert [(row["project"], row["target"], row["detail"]) for row in actions.read(data, minor=True)["actions"]] == [
        (text, text, text) for text in ("x" * 290 + "?", "rules/?.txt", "?", "?")]  # fmt: skip


def test_names_that_only_look_like_a_secret(data):
    names = "self_service_password_reset.py, +shelf_inventory_database_url, lf_-_-_-_-_-_-_-_-_-_-_-"
    actions.add(data, "function.delete_files", 204, detail=names)
    assert actions.read(data, minor=True)["actions"][0]["detail"] == names


def test_many_actions_on_a_slow_disk(data, capsys, monkeypatch):
    """The threads of the console wait in line: trying again and again, the unlucky ones would never find the file free."""
    monkeypatch.setattr(actions, "_cut", lambda text, most: time.sleep(0.005))  # three times for each row, with the file locked
    threads = [threading.Thread(target=lambda: [actions.add(data, "project.create", 201) for _ in range(6)]) for _ in range(30)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert capsys.readouterr().err == ""
    assert month(data).read_bytes().count(b"project.create") == 180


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


def test_a_lock_that_nobody_releases(data, capsys):
    """Held by a program that is stuck: the actions do not wait for it for ever."""
    actions.add(data, "project.create", 201)
    held = month(data).open()
    fcntl.flock(held, fcntl.LOCK_EX)
    release = threading.Timer(6, held.close)  # if it does wait, the test fails and does not hang
    release.start()
    start = time.monotonic()
    actions.add(data, "function.publish", 200)
    assert 1.5 < time.monotonic() - start < 4
    release.cancel()
    held.close()
    said = capsys.readouterr().err
    assert "function.publish" in said and os.strerror(errno.EAGAIN) in said
    actions.add(data, "project.delete", 204)
    assert codes(data) == ["project.delete", "project.create"]


def test_a_disk_without_locks(data, capsys, monkeypatch):
    """Some network disks: nothing to wait for, and a log without locks is better than none."""
    def refused(*_):
        raise OSError(errno.ENOLCK, os.strerror(errno.ENOLCK))

    monkeypatch.setattr(fcntl, "flock", refused)
    start = time.monotonic()
    actions.add(data, "function.publish", 200)
    assert time.monotonic() - start < 1 and capsys.readouterr().err == ""
    assert codes(data) == ["function.publish"]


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
