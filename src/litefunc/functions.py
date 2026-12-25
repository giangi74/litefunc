"""Functions on disk: names, settings, environment variables and versions."""

import math
import os
import re
import shutil
import uuid
from dataclasses import dataclass, fields
from pathlib import Path

import yaml

from litefunc.i18n import t

RESERVED = {"api", "chains", "console", "health"}
LANGUAGES = {"python"}


class EngineError(Exception):
    def __init__(self, code: int, message: str, **details):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details  # for example the step of a chain


@dataclass(frozen=True)
class Settings:
    language: str = "python"
    timeout: float = 30  # seconds
    memory: int = 512  # MB
    max_request: int = 20  # MB
    methods: tuple[str, ...] = ("GET", "POST")
    tags: tuple[str, ...] = ()  # only for the list in the console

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


def read_settings(folder: Path) -> Settings:
    file = folder / "function.yaml"
    return parse_settings(file.read_text(encoding="utf-8") if file.exists() else "")


def parse_settings(text: str) -> Settings:
    """Parses the content of function.yaml; ValueError explains what is wrong."""
    try:
        data = yaml.safe_load(text)
    except (yaml.YAMLError, RecursionError) as e:
        raise ValueError(t("settings.yaml", reason=e)) from e
    data = {} if data is None else data
    if not isinstance(data, dict):
        raise ValueError(t("settings.shape"))
    return settings_from(data)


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
    return Settings(**data)


def read_variables(file: Path) -> dict[str, str]:
    return parse_variables(file.read_text(encoding="utf-8")) if file.exists() else {}


def parse_variables(text: str) -> dict[str, str]:
    variables = {}
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, equals, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not equals or not key:
            # the line may contain a secret: report only its number
            raise ValueError(t("variables.line", line=number))
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        variables[key] = value
    return variables


def is_valid_name(name: str) -> bool:
    return bool(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", name)) and name not in RESERVED


def check_free_name(project: Path, name: str) -> None:
    """Functions and chains are called in the same way, so they share the names."""
    if not is_valid_name(name):
        raise EngineError(422, t("name.invalid"))
    for file, key in ((project / "functions" / name, "function.exists"), (project / "chains" / f"{name}.yaml", "chain.exists")):
        if file.exists():
            raise EngineError(409, t(key, name=name))


def function_folder(data: Path, name: str) -> Path:
    folder = data / "functions" / name
    if not is_valid_name(name) or not folder.is_dir():
        raise EngineError(404, t("function.not_found", name=name))
    return folder


def draft_folder(data: Path, name: str) -> Path:
    folder = function_folder(data, name) / "draft"
    if not folder.is_dir():
        raise EngineError(404, t("function.no_draft", name=name))
    return folder


def active_version(data: Path, name: str) -> tuple[str, Path]:
    folder = function_folder(data, name)
    try:
        version = (folder / "active").read_text().strip()
    except FileNotFoundError:
        raise EngineError(404, t("function.never_published", name=name)) from None
    if not (folder / "versions" / version).is_dir():
        raise EngineError(404, t("version.not_found", version=version, name=name))
    return version, folder / "versions" / version


def publish(data: Path, name: str, lock: str | None = None) -> str:
    """`lock` is the list of the libraries to install for this version, dependencies included."""
    folder = function_folder(data, name)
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
        number = f"{latest + 1:04d}"
        if lock is not None:
            file = versions / f"{copy.name}.lock"
            file.write_text(lock, encoding="utf-8")
            file.chmod(0o444)
            file.rename(versions / f"{number}.lock")
        os.utime(copy)  # the folder date is the publication date
        copy.rename(versions / number)
    finally:
        shutil.rmtree(copy, ignore_errors=True)
    activate(folder, number)
    return number


def activate(folder: Path, version: str) -> None:
    temporary = folder / f".active-{uuid.uuid4().hex}"
    temporary.write_text(version)
    os.replace(temporary, folder / "active")
