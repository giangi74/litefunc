import pytest

from litefunc.functions import (
    EngineError,
    Settings,
    function_folder,
    parse_variables,
    read_settings,
    publish,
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


@pytest.mark.parametrize("name", ["../x", "A b", "", "a\n", "missing"])
def test_rejected_names(project, name):
    with pytest.raises(EngineError) as e:
        function_folder(project, name)
    assert e.value.code == 404


def test_publish_numbers_versions(make, project):
    make("f")
    assert [publish(project, "f"), publish(project, "f")] == ["0001", "0002"]
    assert sorted(p.name for p in (project / "functions/f").iterdir()) == ["draft", "versions"]  # nothing says which one is in use


def test_version_does_not_follow_the_draft(make, project):
    draft = make("f", "ORIGINAL = 1")
    (draft / "rules").mkdir()
    (draft / "rules/a.txt").write_text("a")
    (draft / "__pycache__").mkdir()
    publish(project, "f")
    (draft / "handler.py").write_text("edited")
    version = project / "functions/f/versions/0001"
    assert (version / "handler.py").read_text() == "ORIGINAL = 1"
    assert (version / "handler.py").stat().st_mode & 0o777 == 0o444
    assert (version / "rules/a.txt").read_text() == "a"
    assert not (version / "__pycache__").exists()


def test_broken_draft_leaves_the_version_alone(make, project):
    draft = make("f")
    publish(project, "f")
    (draft / "handler.py").unlink()
    with pytest.raises(ValueError, match="handler.py"):
        publish(project, "f")
    assert [c.name for c in (project / "functions/f/versions").iterdir()] == ["0001"]


def test_variables():
    assert parse_variables("") == {}
    assert parse_variables('A=1\n# note\n\nB="two words"\nC=x=y\n D = \'è\' \n') == {"A": "1", "B": "two words", "C": "x=y", "D": "è"}


@pytest.mark.parametrize(("text", "value"), [
    ("1 # note", "1"), ("1\t# note", "1"), ("1 #", "1"), ("a b  # note # more", "a b"), (" # to fill in", ""), ("abc#def", "abc#def"), ("#no", "#no"),
    ('"1 # note"', "1 # note"), ('"1" # note', "1"), ("'1' # it's", "1"), ('"a"b" # note', 'a"b'), ('"a" # "b"', "a"), ('"open # note', '"open'),
])  # fmt: skip
def test_comment_after_a_value(text, value):
    assert parse_variables(f"A={text}\nB=2") == {"A": value, "B": "2"}


def test_variables_invalid_line():
    with pytest.raises(ValueError, match="riga 2") as e:
        parse_variables("A=1\nsecret\n")
    assert "secret" not in str(e.value)
