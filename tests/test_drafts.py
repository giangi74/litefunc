import os
import shutil
import time
from dataclasses import asdict
from pathlib import Path

import pytest

from litefunc import drafts
from litefunc.drafts import Conflict
from litefunc.functions import EngineError, Required, Settings, read_settings, publish
from litefunc.schedules import Retry


def test_every_built_in_template_is_listed():
    assert set(drafts.BUILT_IN) == {folder.name for folder in drafts.TEMPLATES.iterdir()}
    assert list(drafts.BUILT_IN) == ["json", "api", "file", "site", "email", "webhook", "uptime", "csv", "form"]


@pytest.mark.parametrize("template", drafts.BUILT_IN)
def test_create_from_template(data, project, template):
    drafts.create(data, project, "f", template)
    draft = project / "functions/f/draft"
    read_settings(draft)
    compile((draft / "handler.py").read_text(), "handler.py", "exec")
    assert drafts.list_functions(project) == [
        {"name": "f", "latest": None, "tags": (), "scheduled": False, "public": False}
    ]  # fmt: skip
    with pytest.raises(EngineError) as e:
        drafts.create(data, project, "f", template)
    assert e.value.code == 409


@pytest.mark.parametrize("name, template", [("A b", "json"), ("", "json"), ("../x", "json"), ("f", "../json"), ("f", "missing")])  # fmt: skip
def test_create_rejects(data, project, name, template):
    with pytest.raises(EngineError) as e:
        drafts.create(data, project, name, template)
    assert e.value.code == 422
    assert drafts.list_functions(project) == []


def test_a_saved_template_makes_independent_functions(data, project, make):
    draft = make("report", "x = 1\n", "public: true\n", "requests==2.32.5\n")
    (project / "functions/report/tests").mkdir()
    (project / "functions/report/tests/a.json").write_text("{}")
    (project / "functions/report/versions/1").mkdir(parents=True)
    drafts.save_template(data, project, "report", "mio", "  Report del mattino ")
    assert drafts.list_templates(data)[-1] == {"name": "mio", "title": "mio", "description": "Report del mattino", "builtin": False}
    (draft / "handler.py").write_text("x = 2\n")
    drafts.create(data, project, "copy", "mio")
    drafts.delete_template(data, "mio")
    copy = project / "functions/copy"
    assert sorted(p.name for p in copy.iterdir()) == ["draft", "tests"]
    assert (copy / "draft/handler.py").read_text() == "x = 1\n" and read_settings(copy / "draft").public
    assert [t for t in drafts.list_templates(data) if not t["builtin"]] == [] and list((data / "templates").iterdir()) == []


@pytest.mark.parametrize("name, code", [("json", 409), ("mio", 409), ("A b", 422), ("../x", 422)])
def test_save_template_rejects(data, project, make, name, code):
    make("f")
    drafts.save_template(data, project, "f", "mio", "")
    with pytest.raises(EngineError) as e:
        drafts.save_template(data, project, "f", name, "")
    assert e.value.code == code and [p.name for p in (data / "templates").iterdir()] == ["mio"]


@pytest.mark.parametrize("name, code", [("json", 409), ("missing", 404), ("../projects", 404)])
def test_delete_template_rejects(data, project, name, code):
    with pytest.raises(EngineError) as e:
        drafts.delete_template(data, name)
    assert e.value.code == code and project.is_dir()


@pytest.mark.parametrize("info, shown", [
    (None, ""), (b"{", ""), (b"[]", ""), (b'{"description": 1}', ""), (b"\xff", ""), (b'{"description": "a\\ud800"}', "a?"),
])  # fmt: skip
def test_a_damaged_description_does_not_hide_the_templates(data, project, make, info, shown):
    make("f")
    drafts.save_template(data, project, "f", "mio", "x")
    file = data / "templates/mio/info.json"
    file.unlink() if info is None else file.write_bytes(info)
    assert drafts.list_templates(data)[-1] == {"name": "mio", "title": "mio", "description": shown, "builtin": False}


def test_a_saved_template_wins_over_a_new_built_in(data, project, make, monkeypatch):
    make("f", "mine = 1\n")
    drafts.save_template(data, project, "f", "mio", "")
    monkeypatch.setitem(drafts.BUILT_IN, "mio", drafts.BUILT_IN["json"])
    assert [t["builtin"] for t in drafts.list_templates(data) if t["name"] == "mio"] == [False]
    drafts.create(data, project, "g", "mio")
    assert (project / "functions/g/draft/handler.py").read_text() == "mine = 1\n"


def test_list_functions(make, project):
    make("b", yaml="timeout: ["), make("a", yaml="tags: [email]")  # an unreadable file must not hide the others
    publish(project, "a")
    (project / "functions/Non Valida/draft").mkdir(parents=True)
    (project / "functions/senza-draft").mkdir()
    assert drafts.list_functions(project) == [
        {"name": "a", "latest": "1", "tags": ("email",), "scheduled": False, "public": False},
        {"name": "b", "latest": None, "tags": (), "scheduled": False, "public": False},
    ]  # fmt: skip


def test_read_and_write(make):
    draft = make("f")
    new = drafts.write(draft, "rules/a.txt", "è\r\nb", None)
    assert drafts.read(draft, "rules/a.txt") == new
    assert new["text"] == "è\r\nb" and (draft / "rules/a.txt").read_bytes() == "è\r\nb".encode()
    after = drafts.write(draft, "rules/a.txt", "c", new["fingerprint"])
    assert after["text"] == "c" and after["fingerprint"] != new["fingerprint"]
    assert {"path": "rules/a.txt", "fingerprint": after["fingerprint"], "size": 1, "is_text": True} in drafts.list_files(draft)


def test_list_files_skips_technical_folders(make):
    draft = make("f")
    for folder in ("__pycache__", ".venv", ".git", "a"):
        (draft / folder).mkdir()
        (draft / folder / "x").write_text("x")
    assert [f["path"] for f in drafts.list_files(draft)] == ["a/x", "function.yaml", "handler.py", "requirements.txt"]


def test_outside_change_is_not_lost(make):
    draft = make("f")
    old = drafts.read(draft, "handler.py")["fingerprint"]
    (draft / "handler.py").write_text("from outside")
    with pytest.raises(Conflict) as e:
        drafts.write(draft, "handler.py", "mine", old)
    assert e.value.current["text"] == "from outside" == (draft / "handler.py").read_text()
    with pytest.raises(Conflict):
        drafts.delete(draft, "handler.py", old)
    with pytest.raises(Conflict):  # «new file» with a name already in use
        drafts.write(draft, "handler.py", "", None)
    drafts.write(draft, "handler.py", "mine", e.value.current["fingerprint"])
    assert (draft / "handler.py").read_text() == "mine"


def test_file_deleted_outside(make):
    draft = make("f")
    fingerprint = drafts.read(draft, "handler.py")["fingerprint"]
    (draft / "handler.py").unlink()
    with pytest.raises(Conflict) as e:
        drafts.write(draft, "handler.py", "mine", fingerprint)
    assert e.value.current is None


def test_delete(make):
    draft = make("f")
    drafts.delete(draft, "requirements.txt", drafts.read(draft, "requirements.txt")["fingerprint"])
    assert not (draft / "requirements.txt").exists()


def tree(folder):
    """Files with their content, and the folders: also the empty ones must be as they were."""
    return {str(p.relative_to(folder)): p.read_bytes() if p.is_file() else None for p in folder.rglob("*")}


def item(draft, path, to=None):
    """What the console sends to move a file, or to delete it."""
    fingerprint = drafts.read(draft, path)["fingerprint"]
    return {"path": path, "fingerprint": fingerprint} if to is None else {"from": path, "to": to, "fingerprint": fingerprint}


@pytest.fixture
def full(make):
    """A draft with some files, also in folders."""
    draft = make("f")
    for path in ("rules/a.txt", "rules/sub/b.txt", "img/logo.txt", "config.py"):
        (draft / path).parent.mkdir(parents=True, exist_ok=True)
        (draft / path).write_text(path)
    return draft


@pytest.fixture
def received(project):
    """Writes a file as it has just arrived, beside the draft."""

    def _received(content=b"new"):
        file = project / "functions/f/.tmp-received"
        file.write_bytes(content)
        file.chmod(0o600)  # as tempfile makes them
        return file

    return _received


def test_list_files_says_size_and_kind(make):
    draft = make("f")
    (draft / "a.bin").write_bytes(b"\xff\xfe")
    (draft / "b.txt").write_text("è", encoding="utf-8")
    (draft / "c.txt").write_bytes(b"x" * (drafts.MAX_TEXT + 1))
    found = {f["path"]: (f["size"], f["is_text"]) for f in drafts.list_files(draft)}
    assert (found["a.bin"], found["b.txt"], found["c.txt"]) == ((2, False), (2, True), (drafts.MAX_TEXT + 1, False))


def test_list_files_skips_what_disappears(full, monkeypatch):
    read = Path.read_bytes

    def taken_away(file):
        if file.name == "config.py":
            file.unlink()
        return read(file)

    monkeypatch.setattr(Path, "read_bytes", taken_away)
    paths = [f["path"] for f in drafts.list_files(full)]
    assert "config.py" not in paths and "handler.py" in paths


def test_upload(make, received):
    draft = make("f")
    content, source = bytes(range(256)), received(bytes(range(256)))
    saved = drafts.upload(draft, "a/b/x.bin", source, None)
    assert (draft / "a/b/x.bin").read_bytes() == content and not source.exists()
    assert (draft / "a/b/x.bin").stat().st_mode & 0o777 == 0o644
    assert saved in drafts.list_files(draft) and saved["size"] == 256

    (draft / "a/b/x.bin").chmod(0o755)
    with pytest.raises(Conflict):
        drafts.upload(draft, "a/b/x.bin", received(), None)
    assert (draft / "a/b/x.bin").read_bytes() == content
    drafts.upload(draft, "a/b/x.bin", received(), saved["fingerprint"])
    assert (draft / "a/b/x.bin").read_bytes() == b"new" and (draft / "a/b/x.bin").stat().st_mode & 0o777 == 0o755


def test_upload_limits(make, received, monkeypatch):
    draft = make("f")
    monkeypatch.setattr(drafts, "MAX_DRAFT_MB", 1)
    big = drafts.upload(draft, "big.bin", received(b"x" * 900_000), None)
    before = tree(draft)
    with pytest.raises(EngineError) as e:
        drafts.upload(draft, "new/other.bin", received(b"x" * 200_000), None)
    assert e.value.code == 413 and tree(draft) == before

    (draft / "beyond.bin").write_bytes(b"x" * 500_000)  # copied by hand: the draft is already over
    with pytest.raises(EngineError) as e:
        drafts.upload(draft, "big.bin", received(b"x" * 900_001), big["fingerprint"])
    assert e.value.code == 413 and (draft / "big.bin").stat().st_size == 900_000
    drafts.upload(draft, "big.bin", received(b"x" * 899_999), big["fingerprint"])
    assert (draft / "big.bin").stat().st_size == 899_999


def test_upload_too_many(make, received, monkeypatch):
    draft = make("f")
    monkeypatch.setattr(drafts, "MAX_DRAFT_FILES", 4)
    first = drafts.upload(draft, "one.txt", received(), None)
    with pytest.raises(EngineError) as e:
        drafts.upload(draft, "two.txt", received(), None)
    assert e.value.code == 413 and not (draft / "two.txt").exists()
    drafts.upload(draft, "one.txt", received(b"again"), first["fingerprint"])  # it takes the place of another


@pytest.mark.parametrize("path", ["rules", "config.py/x", "config.py/deep/x"])
def test_file_and_folder_with_the_same_name(full, received, path):
    before = tree(full)
    for action in (
        lambda: drafts.upload(full, path, received(), None),
        lambda: drafts.write(full, path, "x", None),
        lambda: drafts.move_files(full, [item(full, "img/logo.txt", path)]),
    ):
        with pytest.raises(EngineError) as e:
            action()
        assert e.value.code == 422 and tree(full) == before


def test_move_files(full):
    drafts.move_files(full, [item(full, "rules/a.txt", "img/rules/a.txt"), item(full, "rules/sub/b.txt", "img/rules/sub/b.txt")])
    assert (full / "img/rules/a.txt").read_text() == "rules/a.txt" and (full / "img/rules/sub/b.txt").read_text() == "rules/sub/b.txt"
    assert not (full / "rules").exists() and (full / "img/logo.txt").exists()


@pytest.mark.parametrize("moves", [
    [("config.py", "new.py"), ("rules/a.txt", "img/logo.txt")],  # the destination is taken
    [("config.py", "x"), ("rules/a.txt", "x")],
    [("config.py", "x"), ("rules/a.txt", "x/y")],  # x would be both a file and a folder
    [("config.py", "rules/a.txt"), ("rules/a.txt", "config.py")],  # an exchange
    [("config.py", "x"), ("config.py", "y")],
    [("config.py", "x"), ("handler.py", "y")],
    [("config.py", "x"), ("requirements.txt", "rules/requirements.txt")],
    [("config.py", "x"), ("rules/a.txt", "../x")],
])  # fmt: skip
def test_move_all_or_nothing(full, moves):
    before = tree(full)
    with pytest.raises(EngineError) as e:
        drafts.move_files(full, [item(full, old, new) for old, new in moves])
    assert e.value.code == 422 and tree(full) == before


def test_move_a_file_changed_meanwhile(full):
    items = [item(full, "config.py", "x"), item(full, "rules/a.txt", "y")]
    (full / "rules/a.txt").write_text("from outside")
    before = tree(full)
    with pytest.raises(Conflict) as e:
        drafts.move_files(full, items)
    assert e.value.current["text"] == "from outside" and tree(full) == before


def test_move_undone_after_a_disk_error(full, monkeypatch):
    before, rename, calls = tree(full), os.rename, []

    def failing(old, new):
        calls.append(new)
        if len(calls) == 3:
            raise OSError(28, "No space left on device")
        rename(old, new)

    monkeypatch.setattr(os, "rename", failing)
    with pytest.raises(OSError, match="No space"):
        drafts.move_files(full, [item(full, path, f"new/{path}") for path in ("config.py", "rules/a.txt", "rules/sub/b.txt")])
    assert len(calls) == 5 and tree(full) == before


def test_change_of_case(make):
    draft = make("f")
    (draft / "Listino.csv").write_text("a")
    drafts.move_files(draft, [item(draft, "Listino.csv", "listino.csv")])
    assert [p.name for p in draft.glob("*.csv")] == ["listino.csv"]


def test_delete_files(full):
    drafts.delete_files(full, [item(full, "rules/a.txt"), item(full, "rules/sub/b.txt")])
    assert not (full / "rules").exists() and (full / "img/logo.txt").exists()

    items = [item(full, "config.py"), item(full, "img/logo.txt")]
    (full / "img/logo.txt").write_text("from outside")
    before = tree(full)
    with pytest.raises(Conflict):
        drafts.delete_files(full, items)
    with pytest.raises(EngineError) as e:
        drafts.delete_files(full, [item(full, "config.py"), item(full, "handler.py")])
    assert e.value.code == 422 and tree(full) == before
    drafts.delete_files(full, [item(full, "requirements.txt")])
    assert not (full / "requirements.txt").exists()


def test_delete_leaves_no_empty_folder(full):
    drafts.delete(full, "rules/sub/b.txt", item(full, "rules/sub/b.txt")["fingerprint"])
    assert not (full / "rules/sub").exists() and (full / "rules/a.txt").exists()
    drafts.delete(full, "rules/a.txt", item(full, "rules/a.txt")["fingerprint"])
    assert not (full / "rules").exists() and full.is_dir()
    drafts.write(full, "rules", "now a file", None)


@pytest.mark.parametrize("path", ["../x", "/etc/passwd", "a/../../x", "", ".", "a//b", "a\0b", "outside/x", "outside.txt", "__pycache__/x", ".git/config"])  # fmt: skip
def test_rejected_paths(make, tmp_path, path):
    draft = make("f")
    (tmp_path / "x").write_text("secret")
    for name in ("handler.txt", "notes.txt"):
        (draft / name).write_text("x")
    (draft / "outside").symlink_to(tmp_path)
    (draft / "outside.txt").symlink_to(tmp_path / "x")
    for action in (
        lambda: drafts.read(draft, path),
        lambda: drafts.write(draft, path, "x", None),
        lambda: drafts.delete(draft, path, None),
        lambda: drafts.upload(draft, path, tmp_path / "x", None),
        lambda: drafts.move_files(draft, [{"from": path, "to": "y", "fingerprint": None}]),
        lambda: drafts.move_files(draft, [item(draft, "handler.txt", "y"), item(draft, "notes.txt", path)]),
        lambda: drafts.delete_files(draft, [{"path": path, "fingerprint": None}]),
    ):
        with pytest.raises(EngineError) as e:
            action()
        assert e.value.code == 422
    assert not any(f["path"].startswith("outside") for f in drafts.list_files(draft))
    assert (tmp_path / "x").read_text() == "secret" and (draft / "handler.txt").exists()


def test_read_missing_file(make):
    with pytest.raises(EngineError) as e:
        drafts.read(make("f"), "missing.txt")
    assert e.value.code == 404


def test_files_not_editable_in_the_console(make):
    draft = make("f")
    (draft / "photo.bin").write_bytes(b"\xff\x00")
    (draft / "big.txt").write_bytes(b"x" * (2 * 1024 * 1024 + 1))
    assert drafts.read(draft, "photo.bin")["text"] is None
    assert drafts.read(draft, "big.txt")["text"] is None


def test_write_keeps_permissions(make):
    draft = make("f")
    (draft / "handler.py").chmod(0o755)
    drafts.write(draft, "handler.py", "x", drafts.read(draft, "handler.py")["fingerprint"])
    assert (draft / "handler.py").stat().st_mode & 0o777 == 0o755


def yaml_fingerprint(draft):
    return drafts.read(draft, "function.yaml")["fingerprint"]


def test_update_settings_keeps_comments(make):
    draft = make("f", yaml="# important\ntimeout: 10  # seconds\nmemory: 64 # low\n")
    drafts.update_settings(draft, {"timeout": 5, "memory": 64, "methods": ["get"]}, yaml_fingerprint(draft))
    text = (draft / "function.yaml").read_text()
    assert text == "# important\ntimeout: 5  # seconds\nmemory: 64 # low\nmethods: [GET]\n"


def test_update_tags_keeps_comments(make):
    draft = make("f", yaml="timeout: 10  # seconds\n")
    drafts.update_settings(draft, {"tags": ["2026", "Caffè"]}, yaml_fingerprint(draft))  # 2026 alone would be a number
    assert (draft / "function.yaml").read_text(encoding="utf-8") == 'timeout: 10  # seconds\ntags: ["2026", "caffè"]\n'
    drafts.update_settings(draft, {"tags": []}, yaml_fingerprint(draft))
    assert read_settings(draft).tags == ()


def test_update_settings_list_on_several_lines(make):
    draft = make("f", yaml="timeout: 10\nmethods:\n  - GET\n  - POST")
    drafts.update_settings(draft, {"methods": ["PUT"]}, yaml_fingerprint(draft))
    assert read_settings(draft) == Settings(timeout=10, methods=("PUT",))


def test_update_schedule_keeps_the_rest(make):
    draft = make("f", yaml="timeout: 5 # secondi\ntags: [x] # fine\n")
    schedule = {"timezone": "Europe/Rome", "times": [{"cron": "*/5 * * * *", "params": {"code": "042", "note": "a # b: c", "many": ["1", "2"]}}]}
    drafts.update_settings(draft, {"schedule": schedule}, yaml_fingerprint(draft))
    assert (draft / "function.yaml").read_text().startswith("timeout: 5 # secondi\ntags: [x] # fine\nschedule:\n")
    assert asdict(read_settings(draft).schedule) == schedule | {"times": tuple(schedule["times"])}
    drafts.update_settings(draft, {"schedule": None, "retry": {"attempts": 2}}, yaml_fingerprint(draft))
    assert read_settings(draft).schedule is None and read_settings(draft).retry == Retry(2)
    drafts.update_settings(draft, {"retry": None}, yaml_fingerprint(draft))
    assert (draft / "function.yaml").read_text() == "timeout: 5 # secondi\ntags: [x] # fine\n"


def test_update_required_variables_keeps_the_rest(make):
    draft = make("f", yaml="timeout: 5 # secondi\n")
    drafts.update_settings(draft, {"variables": {"names": ["NO", "A"], "strict": True}}, yaml_fingerprint(draft))
    assert (draft / "function.yaml").read_text().startswith("timeout: 5 # secondi\nvariables:\n")
    assert read_settings(draft).variables == Required(("NO", "A"), True)
    drafts.update_settings(draft, {"timeout": 6}, yaml_fingerprint(draft))
    assert read_settings(draft) == Settings(timeout=6, variables=Required(("NO", "A"), True))
    drafts.update_settings(draft, {"variables": None}, yaml_fingerprint(draft))
    assert (draft / "function.yaml").read_text() == "timeout: 6 # secondi\n"


def test_update_another_setting_of_a_scheduled_function(make):
    schedule = "schedule:\n  timezone: Europe/Rome\n  times:\n  - cron: 0 7 * * *\n    params: {}\n"
    draft = make("f", yaml="timeout: 5\n" + schedule)
    before = read_settings(draft).schedule
    drafts.update_settings(draft, {"timeout": 6}, yaml_fingerprint(draft))
    assert (draft / "function.yaml").read_text() == "timeout: 6\n" + schedule
    drafts.update_settings(draft, {"retry": {"attempts": 2}, "tags": ["x"]}, yaml_fingerprint(draft))
    settings = read_settings(draft)
    assert (settings.retry, settings.tags, settings.schedule) == (Retry(2), ("x",), before)


@pytest.mark.parametrize("wanted", [None, {"timezone": "UTC", "times": [{"cron": "0 1 * * *", "params": {}}]}])
@pytest.mark.parametrize("inside", ["", "# il secondo", "  # il secondo", "\n# il\n\n  # secondo\n"])
def test_update_schedule_written_by_hand(make, wanted, inside):
    """Empty lines and comments between the times: nothing of the block is left behind, and nothing else changes."""
    before, after = "# con Anna: mai più di 60\ntimeout: 5 # secondi\n", "\n# per la lista\ntags: [x]   # fine\n"
    draft = make("f", yaml=f"{before}schedule: # orari\n  timezone: Europe/Rome\n  times:\n  - cron: 0 7 * * *\n{inside}\n  - cron: 0 8 * * *\n{after}")
    assert len(read_settings(draft).schedule.times) == 2
    drafts.update_settings(draft, {"schedule": wanted}, yaml_fingerprint(draft))
    settings = read_settings(draft)
    assert (settings.timeout, settings.tags) == (5, ("x",))
    assert (asdict(settings.schedule)["times"] if settings.schedule else None) == (wanted and tuple(wanted["times"]))
    text = (draft / "function.yaml").read_text()
    assert text.startswith(before) and text.endswith(after) and "Rome" not in text and "secondo" not in text


@pytest.mark.parametrize("values", [{"timeout": 0}, {"schedule": {"timezone": "UTC", "times": [{"cron": "0 7 * * *", "params": {"a": 1}}]}}, {"methods": []}, {"timout": 1}])
def test_update_settings_invalid_values(make, values):
    draft = make("f", yaml="timeout: 10\n")
    with pytest.raises(ValueError):
        drafts.update_settings(draft, values, yaml_fingerprint(draft))
    assert (draft / "function.yaml").read_text() == "timeout: 10\n"


def test_update_settings_repairs_broken_or_missing_file(make):
    draft = make("f", yaml="timeout: [")
    drafts.update_settings(draft, {"timeout": 5}, yaml_fingerprint(draft))
    assert read_settings(draft) == Settings(timeout=5)
    (draft / "function.yaml").unlink()
    drafts.update_settings(draft, {"timeout": 6}, None)
    assert read_settings(draft) == Settings(timeout=6)


def test_compare(make, project):
    draft = make("f", "one")
    publish(project, "f")
    version = drafts.version_folder(project, "f", "1")
    assert drafts.compare(version, draft) == []
    (draft / "handler.py").write_text("two")
    (draft / "new.txt").write_text("n")
    (draft / "requirements.txt").unlink()
    assert drafts.compare(version, draft) == [
        {"path": "handler.py", "state": "changed", "before": "one", "after": "two", "hunks": [[("replace", 0, 1, 0, 1)]]},
        {"path": "new.txt", "state": "added", "before": "", "after": "n", "hunks": [[("insert", 0, 0, 0, 1)]]},
        {"path": "requirements.txt", "state": "removed", "before": "", "after": "", "hunks": []},
    ]


@pytest.mark.parametrize("before, after, hunks", [
    (b"a\nb\n", b"a\r\nb", []),  # only the line endings
    (b"a\n", b"\xff", None),
    (b"".join(b"%d\n" % i for i in range(30)), b"".join(b"%d\n" % i for i in range(30) if i not in (5, 25)),
     [[("equal", 2, 5, 2, 5), ("delete", 5, 6, 5, 5), ("equal", 6, 9, 5, 8)],
      [("equal", 22, 25, 21, 24), ("delete", 25, 26, 24, 24), ("equal", 26, 29, 24, 27)]]),
])  # fmt: skip
def test_compare_lines(tmp_path, before, after, hunks):
    for name, content in (("a", before), ("b", after)):
        (tmp_path / name).mkdir()
        (tmp_path / name / "x").write_bytes(content)
    [difference] = drafts.compare(tmp_path / "a", tmp_path / "b")
    assert difference["hunks"] == hunks


def test_version_into_draft_and_back(make, project):
    draft = make("f", "one")
    (draft / "old").mkdir()
    (draft / "old/a.txt").write_text("a")
    publish(project, "f")
    shutil.rmtree(draft / "old")
    (draft / "old").write_text("now a file")
    (draft / "outside").symlink_to("/etc/hosts")
    (draft / "handler.py").write_text("two")
    (draft / ".git").mkdir()
    (draft / ".git/config").write_text("mine")
    publish_date = drafts.list_versions(project, "f")

    assert drafts.load_draft(project, "f", "1") == {"changed": True, "stashed": True}
    assert (draft / "handler.py").read_text() == "one" and (draft / "old/a.txt").read_text() == "a"
    assert not (draft / "outside").is_symlink() and (draft / ".git/config").read_text() == "mine"
    (draft / "handler.py").write_text("one")  # not read-only like the version
    assert drafts.list_versions(project, "f") == publish_date  # the version in use has not changed
    [kept] = drafts.list_stash(project, "f")
    assert (kept["name"], kept["version"]) == ("", "1")
    assert drafts.load_draft(project, "f", "1") == {"changed": False, "stashed": False}

    # taken back: it leaves the list, and the draft equal to a version is not kept
    assert drafts.load_draft(project, "f", kept["id"]) == {"changed": True, "stashed": False}
    assert (draft / "handler.py").read_text() == "two" and (draft / "old").read_text() == "now a file"
    assert (draft / "outside").readlink() == Path("/etc/hosts") and (draft / ".git/config").read_text() == "mine"
    assert drafts.list_stash(project, "f") == []


def test_stash(make, project):
    draft = make("f", "one")
    first = drafts.stash_draft(project, "f", " prova\ud800 ")
    (draft / "handler.py").write_text("two")
    second = drafts.stash_draft(project, "f")
    assert [(s["id"], s["name"]) for s in drafts.list_stash(project, "f")] == [(second, ""), (first, "prova?")]
    assert (draft / "handler.py").read_text() == "two"
    assert drafts.load_draft(project, "f", first) == {"changed": True, "stashed": False}  # the second one is already a copy
    drafts.delete_stash(project, "f", second)
    assert drafts.list_stash(project, "f") == []
    for id in (second, "stash-", "stash-/../../draft", "../draft", "1"):
        with pytest.raises(EngineError) as e:
            drafts.load_draft(project, "f", id)
        assert e.value.code == 404


def test_versions(make, project):
    make("f")
    assert drafts.list_versions(project, "f") == []
    for _ in range(3):
        publish(project, "f")
    assert [v["version"] for v in drafts.list_versions(project, "f")] == ["3", "2", "1"]
    assert set(drafts.list_versions(project, "f")[0]) == {"version", "date"} and drafts.list_functions(project)[0]["latest"] == "3"
    for invalid in ("9", "../draft", "", "0001", "draft"):
        with pytest.raises(EngineError) as e:
            drafts.version_folder(project, "f", invalid)
        assert e.value.code == 404


def test_versions_follow_their_number(make, project):
    """Not their text, where 10 comes before 9. Those of the releases up to 0.20.0 have four digits, and the next one goes on from there."""
    (make("f").parent / "versions/0009").mkdir(parents=True)
    assert [publish(project, "f"), publish(project, "f")] == ["10", "11"]
    assert [v["version"] for v in drafts.list_versions(project, "f")] == ["11", "10", "0009"]


def test_version_date(make, project):
    os.utime(make("f"), (1, 1))
    publish(project, "f")
    assert abs(drafts.list_versions(project, "f")[0]["date"] - time.time()) < 60


def test_delete_function(make, project):
    make("f"), make("other")
    publish(project, "f")  # the files of a version are read-only
    drafts.delete_function(project, "f")
    assert [p.name for p in (project / "functions").iterdir()] == ["other"]
    for name in ("f", "../functions/other"):
        with pytest.raises(EngineError) as e:
            drafts.delete_function(project, name)
        assert e.value.code == 404


def test_duplicate_function(make, project):
    draft = make("f", requirements="six\n")
    publish(project, "f")
    (draft / "rules").mkdir()
    (draft / "rules/a.yaml").write_text("a: 1")
    (draft / "handler.py").write_text("# not published yet")
    (draft / "__pycache__").mkdir()
    (draft.parent / "tests").mkdir()
    (draft.parent / "tests/uno.json").write_text("{}")
    drafts.stash_draft(project, "f")

    drafts.duplicate_function(project, "f", "g")
    copy = project / "functions/g"
    assert sorted(p.name for p in copy.iterdir()) == ["draft", "tests"]
    assert drafts.compare(draft, copy / "draft") == [] and not (copy / "draft/__pycache__").exists()
    assert (copy / "tests/uno.json").read_text() == "{}"
    assert [(f["name"], f["latest"], f["tags"]) for f in drafts.list_functions(project)] == [("f", "1", ()), ("g", None, ())]


def test_duplicate_function_rejects(make, project):
    make("f"), make("g", "# mine")
    for source, name, code in (("f", "g", 409), ("f", "f", 409), ("f", "A", 422), ("f", "../x", 422), ("missing", "h", 404)):
        with pytest.raises(EngineError) as e:
            drafts.duplicate_function(project, source, name)
        assert e.value.code == code
    assert sorted(p.name for p in (project / "functions").iterdir()) == ["f", "g"]
    assert (project / "functions/g/draft/handler.py").read_text() == "# mine"


def test_saving_public_keeps_the_rest(make):
    before = "# who calls it\ntimeout: 5  # seconds\nmethods: [GET]\n"
    draft = make("f", yaml=before)
    saved = drafts.update_settings(draft, {"public": True}, drafts.read(draft, "function.yaml")["fingerprint"])
    assert saved["text"] == before + "public: true\n"
    saved = drafts.update_settings(draft, {"public": False}, saved["fingerprint"])
    assert saved["text"] == before + "public: false\n"


def test_the_list_says_which_functions_are_public(make, project):
    make("open", yaml="public: true")
    make("timed", yaml='public: true\nschedule: {timezone: UTC, times: [{cron: "0 8 * * *"}]}')  # it has no address
    make("wrong", yaml="public: true\ntimeout: [")
    listed = lambda: {f["name"]: (f["public"], f["scheduled"], *f["tags"]) for f in drafts.list_functions(project)}
    assert listed() == {"open": (False, False), "timed": (False, False), "wrong": (False, False)}  # nothing is published
    for name in ("open", "timed"):
        publish(project, name)
    assert listed() == {"open": (True, False), "timed": (False, True), "wrong": (False, False)}
    make("open", yaml="tags: [now]")  # the draft counts only for the tags
    make("timed", yaml="timeout: [")
    assert listed() == {"open": (True, False, "now"), "timed": (False, True), "wrong": (False, False)}
