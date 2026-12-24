"""Chains: YAML files that list the functions to run one after the other."""

import shutil
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from openlambda import drafts
from openlambda.functions import EngineError, function_folder, is_valid_name
from openlambda.i18n import t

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
    try:
        # BaseLoader keeps every value as text, like the parameters of an address
        data = yaml.load(text, Loader=yaml.BaseLoader)
    except (yaml.YAMLError, RecursionError) as e:
        raise ValueError(t("chain.yaml", reason=e)) from e
    if not isinstance(data, dict) or not isinstance(data.get("steps"), list) or not data["steps"]:
        raise ValueError(t("chain.empty"))
    if unknown := set(data) - {"steps"}:
        raise ValueError(t("chain.unknown", names=", ".join(sorted(unknown))))
    return [_parse_step(number, step) for number, step in enumerate(data["steps"], 1)]


def _parse_step(number: int, step) -> Step:
    if not isinstance(step, dict) or not isinstance(step.get("function"), str):
        raise ValueError(t("chain.step", number=number, message=t("chain.step_shape")))
    if unknown := set(step) - {"function", "params"}:
        raise ValueError(t("chain.step", number=number, message=t("chain.step_unknown", names=", ".join(sorted(unknown)))))
    params = step.get("params") or {}
    if not isinstance(params, dict) or not all(
        isinstance(value, str) or (isinstance(value, list) and all(isinstance(v, str) for v in value))
        for value in params.values()
    ):
        raise ValueError(t("chain.step", number=number, message=t("chain.step_params")))
    return Step(step["function"], params)


def check_chain(data: Path, text: str) -> None:
    """ValueError if the chain is wrong or names a function that does not exist."""
    for number, step in enumerate(parse_chain(text), 1):
        try:
            function_folder(data, step.function)
        except EngineError as e:
            raise ValueError(t("chain.step", number=number, message=e.message)) from e


def chain_file(data: Path, name: str) -> Path:
    file = data / "chains" / f"{name}.yaml"
    if not is_valid_name(name) or not file.is_file():
        raise EngineError(404, t("chain.not_found", name=name))
    return file


def read_chain(data: Path, name: str) -> list[Step]:
    file = chain_file(data, name)
    try:
        return parse_chain(file.read_text(encoding="utf-8"))
    except ValueError as e:  # includes UnicodeDecodeError
        raise EngineError(500, str(e)) from e


def list_chains(data: Path) -> list[dict]:
    return [{"name": f.stem} for f in sorted((data / "chains").glob("*.yaml")) if is_valid_name(f.stem)]


def create_chain(data: Path, name: str) -> None:
    if not is_valid_name(name):
        raise EngineError(422, t("name.invalid"))
    functions = drafts.list_functions(data)
    if not functions:
        raise EngineError(422, t("chain.no_functions"))
    first = next((f for f in functions if f["active"]), functions[0])
    try:
        drafts.write(data / "chains", f"{name}.yaml", TEMPLATE.format(function=first["name"]), None)
    except drafts.Conflict:
        raise EngineError(409, t("chain.exists", name=name)) from None


def chains_using(data: Path, function: str) -> list[str]:
    found = []
    for chain in list_chains(data):
        try:
            steps = read_chain(data, chain["name"])
        except EngineError:  # unreadable: it does not work anyway
            continue
        if any(step.function == function for step in steps):
            found.append(chain["name"])
    return found


def delete_chain(data: Path, name: str) -> None:
    file = chain_file(data, name)
    tests = file.parent / "tests" / name
    if tests.exists():
        shutil.rmtree(tests)
    file.unlink()


def duplicate_chain(data: Path, name: str, new: str) -> None:
    """Copies the file and the tests."""
    file = chain_file(data, name)
    if not is_valid_name(new):
        raise EngineError(422, t("name.invalid"))
    target = file.with_name(f"{new}.yaml")
    if target.exists():
        raise EngineError(409, t("chain.exists", name=new))
    tests = file.parent / "tests"
    if (tests / name).is_dir():
        shutil.copytree(tests / name, tests / new, dirs_exist_ok=True)  # left by a chain deleted by hand
    shutil.copy2(file, target)
