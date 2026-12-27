"""Chains: YAML files that list the functions to run one after the other."""

import shutil
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from litefunc import drafts
from litefunc.functions import EngineError, check_free_name, function_folder, is_valid_name
from litefunc.i18n import t
from litefunc.schedules import is_params

TEMPLATE = """\
steps:
  - {{ function: {function} }}
  # - {{ function: another-function, params: {{ name: value }} }}
"""


@dataclass(frozen=True)
class Step:
    function: str
    params: dict[str, str | list[str]] = field(default_factory=dict)


def parse_chain(text: str) -> list[Step]:
    """ValueError explains what is wrong, and in which step."""
    return _read_text(text)[0]


def is_public(text: str) -> bool:
    """Whether the chain answers without a token. ValueError like `parse_chain`."""
    return _read_text(text)[1]


def _read_text(text: str) -> tuple[list[Step], bool]:
    try:
        # BaseLoader keeps every value as text, like the parameters of an address
        data = yaml.load(text, Loader=yaml.BaseLoader)
    except (yaml.YAMLError, RecursionError) as e:
        raise ValueError(t("chain.yaml", reason=e)) from e
    if not isinstance(data, dict) or not isinstance(data.get("steps"), list) or not data["steps"]:
        raise ValueError(t("chain.empty"))
    if unknown := set(data) - {"steps", "public"}:
        raise ValueError(t("chain.unknown", names=", ".join(sorted(unknown))))
    public = data.get("public", "false")
    if public not in ("true", "false"):
        raise ValueError(t("chain.public"))
    return [_parse_step(number, step) for number, step in enumerate(data["steps"], 1)], public == "true"


def _parse_step(number: int, step) -> Step:
    if not isinstance(step, dict) or not isinstance(step.get("function"), str):
        raise ValueError(t("chain.step", number=number, message=t("chain.step_shape")))
    if unknown := set(step) - {"function", "params"}:
        raise ValueError(t("chain.step", number=number, message=t("chain.step_unknown", names=", ".join(sorted(unknown)))))
    params = step.get("params") or {}
    if not is_params(params):
        raise ValueError(t("chain.step", number=number, message=t("chain.step_params")))
    return Step(step["function"], params)


def check_chain(project: Path, text: str) -> None:
    """ValueError if the chain is wrong or names a function that does not exist."""
    for number, step in enumerate(parse_chain(text), 1):
        try:
            function_folder(project, step.function)
        except EngineError as e:
            raise ValueError(t("chain.step", number=number, message=e.message)) from e


def chain_file(project: Path, name: str) -> Path:
    file = project / "chains" / f"{name}.yaml"
    if not is_valid_name(name) or not file.is_file():
        raise EngineError(404, t("chain.not_found", name=name))
    return file


def read_chain(project: Path, name: str) -> list[Step]:
    file = chain_file(project, name)
    try:
        return parse_chain(file.read_text(encoding="utf-8"))
    except ValueError as e:  # includes UnicodeDecodeError
        raise EngineError(500, str(e)) from e


def chain_text(project: Path, name: str) -> str:
    """The exact text, as the console shows it."""
    try:
        text = drafts.read(project / "chains", f"{name}.yaml")["text"]
    except OSError as e:
        raise EngineError(500, t("service.disk", reason=e.strerror)) from e
    if text is None:
        raise EngineError(422, t("diff.not_text"))
    return text


def list_chains(project: Path) -> list[dict]:
    return [{"name": f.stem} for f in sorted((project / "chains").glob("*.yaml")) if is_valid_name(f.stem)]


def create_chain(project: Path, name: str) -> None:
    check_free_name(project, name)
    functions = drafts.list_functions(project)
    if not functions:
        raise EngineError(422, t("chain.no_functions"))
    first = next((f for f in functions if f["latest"]), functions[0])
    drafts.write(project / "chains", f"{name}.yaml", TEMPLATE.format(function=first["name"]), None)


def chains_using(project: Path, function: str) -> list[str]:
    found = []
    for chain in list_chains(project):
        try:
            steps = read_chain(project, chain["name"])
        except EngineError:  # unreadable: it does not work anyway
            continue
        if any(step.function == function for step in steps):
            found.append(chain["name"])
    return found


def delete_chain(project: Path, name: str) -> None:
    file = chain_file(project, name)
    tests = file.parent / "tests" / name
    if tests.exists():
        shutil.rmtree(tests)
    file.unlink()


def duplicate_chain(project: Path, name: str, new: str) -> None:
    """Copies the file and the tests."""
    file = chain_file(project, name)
    check_free_name(project, new)
    tests = file.parent / "tests"
    if (tests / name).is_dir():
        shutil.copytree(tests / name, tests / new, dirs_exist_ok=True)  # left by a chain deleted by hand
    shutil.copy2(file, file.with_name(f"{new}.yaml"))
