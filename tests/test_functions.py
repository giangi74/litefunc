import pytest

from litefunc.functions import (
    EngineError,
    Required,
    Settings,
    function_folder,
    parse_settings,
    parse_variables,
    project_of,
    read_settings,
    publish,
    wrong_line,
)
from litefunc.schedules import Retry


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


def test_required_variables(make):
    """The names are text, also those that YAML would read as something else."""
    settings = read_settings(make("f", yaml="variables:\n  names: [SMTP_HOST, NO, 123, città]\n  strict: true\n"))
    assert settings.variables == Required(("SMTP_HOST", "NO", "123", "città"), True)
    assert settings.missing({"SMTP_HOST": "", "NO": "x", "other": "y"}) == ["SMTP_HOST", "123", "città"]  # an empty one is missing
    assert read_settings(make("g", yaml="variables: { names: [A] }")).variables == Required(("A",), False)
    assert Settings().missing({}) == [] and read_settings(make("h", yaml="variables:\n")) == Settings()


@pytest.mark.parametrize("value", [
    "[A]", "A", "{}", "{ strict: true }", "{ names: [] }", "{ names: A }", "{ names: [A, A] }", "{ names: [[A]] }", "{ names: [A], other: 1 }",
    "{ names: [A], strict: 1 }", "{ names: [A], strict: 'true' }",
    "{ names: [''] }", "{ names: ['A=B'] }", "{ names: ['#A'] }", "{ names: [' A'] }", '{ names: ["A\\nB"] }',  # there can be no such variables
])  # fmt: skip
def test_wrong_required_variables(make, value):
    with pytest.raises(ValueError, match="variables"):
        read_settings(make("f", yaml=f"variables: {value}"))


SCHEDULE = """timeout: 5 # secondi
schedule:
  timezone: Europe/Rome
  times:
    - cron: "0 7 * * 1-5"
      params: { code: 042, on: yes, day: 2026-12-28, many: [1, b] }
    - { cron: "30 6 1 * *" }
retry: { attempts: 3, wait: 0.5, policy: doubling }
"""


def test_schedule_and_retry(make):
    settings = read_settings(make("f", yaml=SCHEDULE))
    first, second = settings.schedule.times
    assert (settings.timeout, settings.schedule.timezone, first.cron) == (5, "Europe/Rome", "0 7 * * 1-5")
    assert first.params == {"code": "042", "on": "yes", "day": "2026-12-28", "many": ["1", "b"]} and second.params == {}
    assert settings.retry == Retry(3, 0.5, "doubling")
    assert read_settings(make("g", yaml="schedule:\nretry: null\n")) == Settings()


@pytest.mark.parametrize("value", ["2026-02-30", "2026-12-28 25:00:00", "="])
def test_unquoted_parameters_are_text(make, value):
    """YAML gives them a type of their own, and cannot always read them."""
    yaml = f"timeout: 5\nschedule: {{ timezone: UTC, times: [{{ cron: '0 7 * * *', params: {{ a: {value} }} }}] }}"
    settings = read_settings(make("f", yaml=yaml))
    assert (settings.timeout, settings.schedule.times[0].params) == (5, {"a": value})


ONE = "{ cron: '0 7 * * *' }"


@pytest.mark.parametrize("yaml", [
    f"schedule: {{ times: [{ONE}] }}",
    f"schedule: {{ timezone: Europe/Roma, times: [{ONE}] }}",
    f"schedule: {{ timezone: ../x, times: [{ONE}] }}",
    f"schedule: {{ timezone: '', times: [{ONE}] }}",
    f"schedule: {{ timezone: Europe, times: [{ONE}] }}",
    "schedule: { timezone: UTC }",
    "schedule: { timezone: UTC, times: [] }",
    f"schedule: {{ timezone: UTC, times: {ONE} }}",
    f"schedule: {{ timezone: UTC, times: [{ONE}, {ONE}] }}",
    "schedule: { timezone: UTC, times: ['0 7 * * *'] }",
    "schedule: { timezone: UTC, times: [{ cron: 5 }] }",
    "schedule: { timezone: UTC, times: [{ cron: [0] }] }",
    "schedule: { timezone: UTC, times: [{ params: { a: 1 } }] }",
    "schedule: { timezone: UTC, times: [{ cron: '0 7 * * *', params: [a] }] }",
    "schedule: { timezone: UTC, times: [{ cron: '0 7 * * *', params: { a: { b: 1 } } }] }",
    "schedule: { timezone: UTC, times: [{ cron: '0 7 * * *', param: { a: 1 } }] }",
    f"schedule: {{ timezone: UTC, zone: UTC, times: [{ONE}] }}",
    "schedule: 0 7 * * *",
    "retry: 3",
    "retry: { wait: 1 }",
    "retry: { attempts: 0 }",
    "retry: { attempts: 11 }",
    "retry: { attempts: 1.5 }",
    "retry: { attempts: true }",
    "retry: { attempts: 1, wait: -1 }",
    "retry: { attempts: 1, wait: 3601 }",
    "retry: { attempts: 1, wait: .nan }",
    "retry: { attempts: 1, wait: true }",
    "retry: { attempts: 1, policy: random }",
    "retry: { attempts: 1, policy: [fixed] }",
    "retry: { attempts: 1, times: 2 }",
])
def test_invalid_schedule_and_retry(make, yaml):
    with pytest.raises(ValueError):
        read_settings(make("f", yaml=yaml))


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


@pytest.mark.parametrize("yaml", ["timeout: !!bool maybe", "timeout: !!timestamp x", "<<: {schedule: {timezone: UTC, times: []}}"])
def test_values_that_break_the_yaml_library(make, yaml):
    """It raises KeyError or AttributeError, not one of its own errors."""
    with pytest.raises(ValueError, match="function.yaml non è YAML valido"):
        read_settings(make("f", yaml=yaml))


@pytest.mark.parametrize("name", ["../x", "A b", "", "a\n", "missing"])
def test_rejected_names(project, name):
    with pytest.raises(EngineError) as e:
        function_folder(project, name)
    assert e.value.code == 404


def test_publish_numbers_versions(make, project):
    make("f")
    assert [publish(project, "f"), publish(project, "f")] == ["1", "2"]
    assert sorted(p.name for p in (project / "functions/f").iterdir()) == ["draft", "versions"]  # nothing says which one is in use


def test_version_does_not_follow_the_draft(make, project):
    draft = make("f", "ORIGINAL = 1")
    (draft / "rules").mkdir()
    (draft / "rules/a.txt").write_text("a")
    (draft / "__pycache__").mkdir()
    publish(project, "f")
    (draft / "handler.py").write_text("edited")
    version = project / "functions/f/versions/1"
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
    assert [c.name for c in (project / "functions/f/versions").iterdir()] == ["1"]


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


def test_public_setting(make):
    assert read_settings(make("f")).public is False
    assert read_settings(make("f", yaml="public: true")).public is True
    for wrong in ('"true"', "1", "null", "[true]"):
        with pytest.raises(ValueError, match="public"):
            read_settings(make("f", yaml=f"public: {wrong}"))


NAMES = [("p", "f"), ("functions", "functions"), ("draft", "draft"), ("stash", "stash"), ("versions", "versions"), ("functions", "versions"), ("p", "stash")]


@pytest.mark.parametrize("project, function", NAMES)
def test_project_of(project, function, data):
    folder = data / "projects" / project / "functions" / function
    for part in ("draft", "versions/1", "stash/stash-0123456789ab/draft"):
        assert project_of(folder / part) == project, part


@pytest.mark.parametrize("folder", ["", "p", "p/functions/f", "p/chains/f/draft", "p/functions/f/tests/1", "p/functions/f/stash/stash-01", "f/draft"])
def test_project_of_another_folder(folder, data):
    with pytest.raises(ValueError):
        project_of(data / "projects" / folder)


@pytest.mark.parametrize("text, line", [
    ("timeout: 5\npps:\n", 2), ("# first\n\nmemory: 512\ntimeout: zero\nmethods: [GET]", 4), ("timeout: 5\nschedule:\n  - 99 * * * *\n", 2),
    ("tags: [a]\ntimeout: [5\n", 3), ("- timeout", None), ("timeout: 5", None),
])  # fmt: skip
def test_the_line_of_a_wrong_setting(text, line):
    if text != "timeout: 5":
        with pytest.raises(ValueError):
            parse_settings(text)
    assert wrong_line(text) == line
