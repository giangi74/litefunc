import time

import pytest

from openlambda import drafts
from openlambda.drafts import Conflict
from openlambda.functions import EngineError, Settings, read_settings, publish, active_version


@pytest.mark.parametrize("template", ["json", "file", "site"])
def test_create_from_template(data, template):
    drafts.create(data, "f", template)
    draft = data / "functions/f/draft"
    read_settings(draft)
    compile((draft / "handler.py").read_text(), "handler.py", "exec")
    assert drafts.list_functions(data) == [{"name": "f", "active": None, "tags": ()}]
    with pytest.raises(EngineError) as e:
        drafts.create(data, "f", template)
    assert e.value.code == 409


@pytest.mark.parametrize("name, template", [("api", "json"), ("A b", "json"), ("", "json"), ("../x", "json"), ("f", "../json"), ("f", "missing")])  # fmt: skip
def test_create_rejects(data, name, template):
    with pytest.raises(EngineError) as e:
        drafts.create(data, name, template)
    assert e.value.code == 422
    assert drafts.list_functions(data) == []


def test_list_functions(make, data):
    make("b", yaml="timeout: ["), make("a", yaml="tags: [email]")  # an unreadable file must not hide the others
    publish(data, "a")
    (data / "functions/Non Valida/draft").mkdir(parents=True)
    (data / "functions/senza-draft").mkdir()
    assert drafts.list_functions(data) == [{"name": "a", "active": "0001", "tags": ("email",)}, {"name": "b", "active": None, "tags": ()}]


def test_read_and_write(make):
    draft = make("f")
    new = drafts.write(draft, "rules/a.txt", "è\r\nb", None)
    assert drafts.read(draft, "rules/a.txt") == new
    assert new["text"] == "è\r\nb" and (draft / "rules/a.txt").read_bytes() == "è\r\nb".encode()
    after = drafts.write(draft, "rules/a.txt", "c", new["fingerprint"])
    assert after["text"] == "c" and after["fingerprint"] != new["fingerprint"]
    assert {"path": "rules/a.txt", "fingerprint": after["fingerprint"]} in drafts.list_files(draft)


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


@pytest.mark.parametrize("path", ["../x", "/etc/passwd", "a/../../x", "", ".", "a//b", "a\0b", "outside/x", "outside.txt", "__pycache__/x", ".git/config"])  # fmt: skip
def test_rejected_paths(make, tmp_path, path):
    draft = make("f")
    (tmp_path / "x").write_text("secret")
    (draft / "outside").symlink_to(tmp_path)
    (draft / "outside.txt").symlink_to(tmp_path / "x")
    for action in (
        lambda: drafts.read(draft, path),
        lambda: drafts.write(draft, path, "x", None),
        lambda: drafts.delete(draft, path, None),
    ):
        with pytest.raises(EngineError) as e:
            action()
        assert e.value.code == 422
    assert not any(f["path"].startswith("outside") for f in drafts.list_files(draft))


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


@pytest.mark.parametrize("values", [{"timeout": 0}, {"methods": []}, {"timout": 1}])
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


def test_compare(make, data):
    draft = make("f", "one")
    publish(data, "f")
    version = active_version(data, "f")[1]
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


def test_restore(make, data):
    make("f")
    for _ in range(3):
        publish(data, "f")
    drafts.restore(data, "f", "0001")
    assert active_version(data, "f")[0] == "0001"
    assert [(v["version"], v["active"]) for v in drafts.list_versions(data, "f")] == [("0003", False), ("0002", False), ("0001", True)]  # fmt: skip
    for invalid in ("0009", "../draft", "", "1"):
        with pytest.raises(EngineError) as e:
            drafts.restore(data, "f", invalid)
        assert e.value.code == 404
    assert publish(data, "f") == "0004"


def test_version_date(make, data):
    import os

    os.utime(make("f"), (1, 1))
    publish(data, "f")
    assert abs(drafts.list_versions(data, "f")[0]["date"] - time.time()) < 60


def test_delete_function(make, data):
    make("f"), make("other")
    publish(data, "f")  # the files of a version are read-only
    drafts.delete_function(data, "f")
    assert [p.name for p in (data / "functions").iterdir()] == ["other"]
    for name in ("f", "../functions/other"):
        with pytest.raises(EngineError) as e:
            drafts.delete_function(data, name)
        assert e.value.code == 404


def test_duplicate_function(make, data):
    draft = make("f", requirements="six\n")
    publish(data, "f")
    (draft / "rules").mkdir()
    (draft / "rules/a.yaml").write_text("a: 1")
    (draft / "handler.py").write_text("# not published yet")
    (draft / "__pycache__").mkdir()
    (draft.parent / "tests").mkdir()
    (draft.parent / "tests/uno.json").write_text("{}")
    (draft.parent / "variables.env").write_text("KEY=secret")
    (draft.parent / "variables.env").chmod(0o600)

    drafts.duplicate_function(data, "f", "g")
    copy = data / "functions/g"
    assert sorted(p.name for p in copy.iterdir()) == ["draft", "tests", "variables.env"]
    assert drafts.compare(draft, copy / "draft") == [] and not (copy / "draft/__pycache__").exists()
    assert (copy / "tests/uno.json").read_text() == "{}"
    assert (copy / "variables.env").read_text() == "KEY=secret" and (copy / "variables.env").stat().st_mode & 0o777 == 0o600
    assert drafts.list_functions(data) == [{"name": "f", "active": "0001", "tags": ()}, {"name": "g", "active": None, "tags": ()}]


def test_duplicate_function_rejects(make, data):
    make("f"), make("g", "# mine")
    for source, name, code in (("f", "g", 409), ("f", "f", 409), ("f", "api", 422), ("f", "../x", 422), ("missing", "h", 404)):
        with pytest.raises(EngineError) as e:
            drafts.duplicate_function(data, source, name)
        assert e.value.code == code
    assert sorted(p.name for p in (data / "functions").iterdir()) == ["f", "g"]
    assert (data / "functions/g/draft/handler.py").read_text() == "# mine"
