import pytest

from openlambda.functions import (
    EngineError,
    Settings,
    function_folder,
    read_variables,
    read_settings,
    publish,
    active_version,
)


def test_default_settings(make):
    assert read_settings(make("f")) == Settings("python", 30, 512, 20, ("GET", "POST"))


def test_settings_without_file(make):
    draft = make("f")
    (draft / "function.yaml").unlink()
    assert read_settings(draft) == Settings()


def test_settings_are_read(make):
    draft = make("f", yaml="timeout: 1.5\nmemory: 64\nmax_request: 1\nmethods: [put]\n")
    assert read_settings(draft) == Settings("python", 1.5, 64, 1, ("PUT",))


def test_tags_are_lowercase_and_unique(make):
    assert read_settings(make("f", yaml="tags: [Email, ' caffè lungo ', email]")).tags == ("email", "caffè lungo")


def test_unknown_key(make):
    with pytest.raises(ValueError, match="timout"):
        read_settings(make("f", yaml="timout: 5"))


@pytest.mark.parametrize(
    "yaml",
    [
        "timeout: 0",
        "timeout: true",
        "timeout: .nan",
        "timeout: .inf",
        "memory: x",
        "memory: 1.5",
        "max_request: -1",
        "language: cobol",
        "language: [python]",
        "methods: []",
        "methods: GET",
        "methods: [1]",
        "tags: email",
        "tags: [2026]",
        "tags: ['']",
        "tags: ['a, b']",
        f"tags: [{'a' * 31}]",
        "- a",
        "a: [",
    ],
)
def test_invalid_values(make, yaml):
    with pytest.raises(ValueError):
        read_settings(make("f", yaml=yaml))


@pytest.mark.parametrize("name", ["../x", "A b", "", "a\n", "api", "chains", "console", "health", "missing"])
def test_rejected_names(data, name):
    with pytest.raises(EngineError) as e:
        function_folder(data, name)
    assert e.value.code == 404


def test_never_published(make, data):
    make("f")
    with pytest.raises(EngineError) as e:
        active_version(data, "f")
    assert e.value.code == 404


def test_publish_numbers_versions(make, data):
    make("f")
    assert [publish(data, "f"), publish(data, "f")] == ["0001", "0002"]
    assert active_version(data, "f") == ("0002", data / "functions/f/versions/0002")


def test_numbers_after_the_highest_even_if_not_active(make, data):
    make("f")
    publish(data, "f"), publish(data, "f")
    (data / "functions/f/active").write_text("0001")
    assert publish(data, "f") == "0003"


def test_version_does_not_follow_the_draft(make, data):
    draft = make("f", "ORIGINAL = 1")
    (draft / "rules").mkdir()
    (draft / "rules/a.txt").write_text("a")
    (draft / "__pycache__").mkdir()
    publish(data, "f")
    (draft / "handler.py").write_text("edited")
    version = data / "functions/f/versions/0001"
    assert (version / "handler.py").read_text() == "ORIGINAL = 1"
    assert (version / "handler.py").stat().st_mode & 0o777 == 0o444
    assert (version / "rules/a.txt").read_text() == "a"
    assert not (version / "__pycache__").exists()


def test_broken_draft_leaves_the_version_alone(make, data):
    draft = make("f")
    publish(data, "f")
    (draft / "handler.py").unlink()
    with pytest.raises(ValueError, match="handler.py"):
        publish(data, "f")
    assert active_version(data, "f")[0] == "0001"
    assert [c.name for c in (data / "functions/f/versions").iterdir()] == ["0001"]


def test_variables_env(tmp_path):
    file = tmp_path / "variables.env"
    assert read_variables(file) == {}
    file.write_text('A=1\n# note\n\nB="two words"\nC=x=y\n D = \'è\' \n', encoding="utf-8")
    assert read_variables(file) == {"A": "1", "B": "two words", "C": "x=y", "D": "è"}


def test_variables_env_invalid_line(tmp_path):
    file = tmp_path / "variables.env"
    file.write_text("A=1\nsecret\n")
    with pytest.raises(ValueError, match="riga 2") as e:
        read_variables(file)
    assert "secret" not in str(e.value)
