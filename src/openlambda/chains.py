"""Chains: YAML files that list the functions to run one after the other."""

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from openlambda import drafts
from openlambda.functions import EngineError, function_folder, is_valid_name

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
    except yaml.YAMLError as e:
        raise ValueError(f"la catena non è YAML valido: {e}") from e
    if not isinstance(data, dict) or not isinstance(data.get("steps"), list) or not data["steps"]:
        raise ValueError("la catena deve contenere «steps» con almeno un passo, per esempio - { function: nome }")
    if unknown := set(data) - {"steps"}:
        raise ValueError(f"chiavi sconosciute nella catena: {', '.join(sorted(unknown))}")
    return [_parse_step(number, step) for number, step in enumerate(data["steps"], 1)]


def _parse_step(number: int, step) -> Step:
    if not isinstance(step, dict) or not isinstance(step.get("function"), str):
        raise ValueError(f"passo {number}: serve la forma {{ function: nome, params: {{ chiave: valore }} }}")
    if unknown := set(step) - {"function", "params"}:
        raise ValueError(f"passo {number}: chiavi sconosciute: {', '.join(sorted(unknown))}")
    params = step.get("params") or {}
    if not isinstance(params, dict) or not all(
        isinstance(value, str) or (isinstance(value, list) and all(isinstance(v, str) for v in value))
        for value in params.values()
    ):
        raise ValueError(f"passo {number}: in «params» ogni valore deve essere un testo o un elenco di testi")
    return Step(step["function"], params)


def check_chain(data: Path, text: str) -> None:
    """ValueError if the chain is wrong or names a function that does not exist."""
    for number, step in enumerate(parse_chain(text), 1):
        try:
            function_folder(data, step.function)
        except EngineError as e:
            raise ValueError(f"passo {number}: {e.message}") from e


def chain_file(data: Path, name: str) -> Path:
    file = data / "chains" / f"{name}.yaml"
    if not is_valid_name(name) or not file.is_file():
        raise EngineError(404, f"la catena «{name}» non esiste")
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
        raise EngineError(422, "il nome può contenere lettere minuscole, cifre e trattini, e non deve essere riservato")
    functions = drafts.list_functions(data)
    if not functions:
        raise EngineError(422, "prima crea almeno una funzione: una catena le esegue in fila")
    first = next((f for f in functions if f["active"]), functions[0])
    try:
        drafts.write(data / "chains", f"{name}.yaml", TEMPLATE.format(function=first["name"]), None)
    except drafts.Conflict:
        raise EngineError(409, f"la catena «{name}» esiste già") from None
