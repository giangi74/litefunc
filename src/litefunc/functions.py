"""Functions on disk: names, settings and versions."""

import math
import os
import re
import shutil
import uuid
from dataclasses import dataclass, fields
from pathlib import Path

import yaml

from litefunc.i18n import t
from litefunc.schedules import Retry, Schedule, parse_retry, parse_schedule

LANGUAGES = {"python"}


class EngineError(Exception):
    def __init__(self, code: int, message: str, private: bool | None = None, **details):
        super().__init__(message)
        self.code = code
        self.message = message
        self.private = code >= 500 if private is None else private  # not to be read by a caller without a token
        self.details = details  # for example the step of a chain


def explained(e: Exception) -> str:
    """For a message of the service: the one of an OSError would show the path on the disk."""
    return getattr(e, "strerror", None) or f"{type(e).__name__}: {e}"


@dataclass(frozen=True)
class Required:
    """The variables that a function needs. It is a check, not a limit: the function receives all the others too."""

    names: tuple[str, ...]
    strict: bool = False  # it cannot be in service without them

    def __post_init__(self):
        if not self.names or len({*self.names}) != len(self.names) or not all(map(_can_exist, self.names)) or not isinstance(self.strict, bool):
            raise ValueError(t("settings.variables"))


def _can_exist(name: str) -> bool:
    """Whether there can be a variable with this name."""
    try:
        return parse_variables(f"{name}=x") == {name: "x"}
    except ValueError:
        return False


def parse_required(data: object) -> Required:
    names = data.get("names") if isinstance(data, dict) and not data.keys() - {"names", "strict"} else None
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        raise ValueError(t("settings.variables"))
    return Required(**data | {"names": tuple(names)})


@dataclass(frozen=True)
class Settings:
    language: str = "python"
    timeout: float = 30  # seconds
    memory: int = 512  # MB
    max_request: int = 20  # MB
    methods: tuple[str, ...] = ("GET", "POST")
    tags: tuple[str, ...] = ()  # only for the list in the console
    schedule: Schedule | None = None  # without it, the function answers to HTTP calls
    retry: Retry | None = None
    public: bool = False  # it answers without a token
    variables: Required | None = None

    def __post_init__(self):
        if not isinstance(self.language, str) or self.language not in LANGUAGES:
            raise ValueError(t("settings.language", language=self.language))
        for name, types in (("timeout", (int, float)), ("memory", int), ("max_request", int)):
            value = getattr(self, name)
            # bool is an int in Python: "timeout: true" would mean 1 second
            valid = isinstance(value, types) and not isinstance(value, bool)
            if not (valid and math.isfinite(value) and value > 0):
                raise ValueError(t("settings.number", name=name, value=repr(value)))
        if not self.methods or not all(isinstance(m, str) and re.fullmatch("[A-Z]+", m) for m in self.methods):
            raise ValueError(t("settings.methods"))
        if not isinstance(self.tags, tuple) or not all(isinstance(g, str) and re.fullmatch(r"\w[\w -]{0,29}", g) for g in self.tags):
            raise ValueError(t("settings.tags"))
        if not isinstance(self.public, bool):
            raise ValueError(t("settings.public", value=repr(self.public)))

    def missing(self, env: dict[str, str]) -> list[str]:
        """The required variables that are not there, or are empty."""
        return [name for name in self.variables.names if not env.get(name)] if self.variables else []


def read_settings(folder: Path) -> Settings:
    file = folder / "function.yaml"
    return parse_settings(file.read_text(encoding="utf-8") if file.exists() else "")


class _Loader(yaml.SafeLoader):
    """Leaves dates and "=" as text: no setting needs them, and a parameter like 2026-02-30 would stop the whole file."""

    yaml_implicit_resolvers = {
        first: [(tag, pattern) for tag, pattern in resolvers if tag not in ("tag:yaml.org,2002:timestamp", "tag:yaml.org,2002:value")]
        for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
    }


def parse_settings(text: str) -> Settings:
    """Parses the content of function.yaml; ValueError explains what is wrong."""
    try:
        data = yaml.load(text, Loader=_Loader)
        if isinstance(data, dict) and data.get("schedule") is not None:  # as text: the function must receive 042 and not 34
            data["schedule"] = yaml.load(text, Loader=yaml.BaseLoader)["schedule"]
        if isinstance(data, dict) and isinstance(data.get("variables"), dict):  # as text: a variable can be called NO
            data["variables"]["names"] = yaml.load(text, Loader=yaml.BaseLoader)["variables"].get("names")
    except Exception as e:  # PyYAML raises more than its own errors
        raise ValueError(t("settings.yaml", reason=e)) from e
    data = {} if data is None else data
    if not isinstance(data, dict):
        raise ValueError(t("settings.shape"))
    return settings_from(data)


def wrong_line(text: str) -> int | None:
    """Where the error that `parse_settings` finds in function.yaml is, if it is about one setting."""
    try:
        root = yaml.compose(text, Loader=_Loader)
    except yaml.MarkedYAMLError as e:
        return e.problem_mark.line + 1 if e.problem_mark else None
    except Exception:  # PyYAML raises more than its own errors
        return None
    for key, value in root.value if isinstance(root, yaml.MappingNode) else ():
        try:
            parse_settings(text[key.start_mark.index : value.end_mark.index])  # each one by itself
        except ValueError:
            return key.start_mark.line + 1
    return None


def settings_from(data: dict) -> Settings:
    unknown = [str(k) for k in data if k not in {f.name for f in fields(Settings)}]
    if unknown:
        raise ValueError(t("settings.unknown", names=", ".join(unknown)))
    if "methods" in data:
        methods = data["methods"] if isinstance(data["methods"], list) else []
        data = data | {"methods": tuple(m.upper() if isinstance(m, str) else m for m in methods)}
    if isinstance(data.get("tags"), list):
        tags = [g.strip().lower() if isinstance(g, str) else g for g in data["tags"]]
        data = data | {"tags": tuple(g for i, g in enumerate(tags) if g not in tags[:i])}
    for key, parse in (("schedule", parse_schedule), ("retry", parse_retry), ("variables", parse_required)):
        if data.get(key) is not None:
            data = data | {key: parse(data[key])}
    return Settings(**data)


_QUOTED = re.compile(r"""(["'])(.*?)\1(?:\s+#.*)?""")  # up to the first quote that ends the line, or comes before a comment
_COMMENT = re.compile(r"\s#")


def _parse_value(text: str) -> str:
    """What follows "=". A space and "#" start a comment, except inside quotes. The console has the same rule in variables.js."""
    if quoted := _QUOTED.fullmatch(text.strip()):
        return quoted[2]
    return _COMMENT.split(text, maxsplit=1)[0].strip()


def parse_variables(text: str) -> dict[str, str]:
    variables = {}
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, equals, value = line.partition("=")
        key = key.strip()
        if not equals or not key:
            # the line may contain a secret: report only its number
            raise ValueError(t("variables.line", line=number))
        variables[key] = _parse_value(value)
    return variables


def is_valid_name(name: str) -> bool:
    return bool(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", name))


def check_free_name(project: Path, name: str) -> None:
    """Functions and chains are called in the same way, so they share the names."""
    if not is_valid_name(name):
        raise EngineError(422, t("name.invalid"))
    for file, key in ((project / "functions" / name, "function.exists"), (project / "chains" / f"{name}.yaml", "chain.exists")):
        if file.exists():
            raise EngineError(409, t(key, name=name))


def function_folder(project: Path, name: str) -> Path:
    folder = project / "functions" / name
    if not is_valid_name(name) or not folder.is_dir():
        raise EngineError(404, t("function.not_found", name=name))
    return folder


def draft_folder(project: Path, name: str) -> Path:
    folder = function_folder(project, name) / "draft"
    if not folder.is_dir():
        raise EngineError(404, t("function.no_draft", name=name))
    return folder


def project_of(folder: Path) -> str:
    """The project of a draft, of a version or of a draft kept aside. ValueError if the folder is none of them."""
    match folder.parts:  # by position: a project and a function can have the names of these folders
        case (
            [*_, project, "functions", _, "draft"]
            | [*_, project, "functions", _, "stash", _, "draft"]
            | [*_, project, "functions", _, "versions", _]
        ):
            return project
    raise ValueError(folder)


def publish(project: Path, name: str, lock: str | None = None) -> str:
    """`lock` is the list of the libraries to install for this version, dependencies included."""
    folder = function_folder(project, name)
    draft, versions = folder / "draft", folder / "versions"
    read_settings(draft)
    if not (draft / "handler.py").is_file():
        raise ValueError(t("function.no_handler", name=name))

    versions.mkdir(exist_ok=True)
    copy = versions / f".tmp-{uuid.uuid4().hex}"
    try:
        shutil.copytree(draft, copy, ignore=shutil.ignore_patterns("__pycache__", ".venv"))
        for file in copy.rglob("*"):
            if file.is_file():
                file.chmod(file.stat().st_mode & ~0o222)
        latest = max((int(v.name) for v in versions.iterdir() if v.name.isdigit()), default=0)
        number = str(latest + 1)
        if lock is not None:
            file = versions / f"{copy.name}.lock"
            file.write_text(lock, encoding="utf-8")
            file.chmod(0o444)
            file.rename(versions / f"{number}.lock")
        os.utime(copy)  # the folder date is the publication date
        copy.rename(versions / number)
    finally:
        shutil.rmtree(copy, ignore_errors=True)
    return number
