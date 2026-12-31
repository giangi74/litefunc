"""Projects: folders that hold functions, chains and environment variables."""

import shutil
import uuid
from contextlib import suppress
from pathlib import Path

import yaml

from litefunc.functions import EngineError, is_valid_name, parse_variables
from litefunc.i18n import t


def list_projects(data: Path) -> list[str]:
    return sorted(p.name for p in (data / "projects").glob("*") if is_valid_name(p.name) and p.is_dir())


def project_folder(data: Path, name: str) -> Path:
    folder = data / "projects" / name
    if not is_valid_name(name) or not folder.is_dir():
        raise EngineError(404, t("project.not_found", name=name))
    return folder


def create_project(data: Path, name: str) -> None:
    if not is_valid_name(name):
        raise EngineError(422, t("name.invalid"))
    try:
        (data / "projects" / name).mkdir(parents=True)
    except FileExistsError:
        raise EngineError(409, t("project.exists", name=name)) from None


def delete_project(data: Path, name: str) -> None:
    folder = project_folder(data, name)
    # moved aside first: if deleting stops halfway, no broken project is left
    aside = folder.with_name(f".tmp-{uuid.uuid4().hex}")
    folder.rename(aside)
    shutil.rmtree(aside)


# ---------- environment variables ----------


def list_variables(project: Path) -> list[str]:
    return sorted(f.stem for f in (project / "variables").glob("*.env") if is_valid_name(f.stem))


def variables_file(project: Path, name: str) -> Path:
    file = project / "variables" / f"{name}.env"
    if not is_valid_name(name) or not file.is_file():
        raise EngineError(404, t("variables.not_found", name=name))
    return file


def _check_new(project: Path, name: str) -> None:
    """Variables and their groups are chosen in the same way, so they share the names."""
    if not is_valid_name(name):
        raise EngineError(422, t("name.invalid"))
    for suffix, key in ((".env", "variables.exists"), (".yaml", "group.exists")):
        if (project / "variables" / f"{name}{suffix}").exists():
            raise EngineError(409, t(key, name=name))


def _create(file: Path, text: str, key: str) -> None:
    file.parent.mkdir(exist_ok=True)
    try:
        with file.open("x", encoding="utf-8") as f:
            f.write(text)
    except FileExistsError:  # another one just now
        raise EngineError(409, t(key, name=file.stem)) from None


def create_variables(project: Path, name: str) -> None:
    _check_new(project, name)
    _create(project / "variables" / f"{name}.env", "", "variables.exists")


def _read_file(project: Path, name: str) -> dict[str, str]:
    file = variables_file(project, name)
    try:
        return parse_variables(file.read_text(encoding="utf-8"))
    except UnicodeDecodeError as e:  # its message would show some of the content
        raise EngineError(500, t("variables.unreadable", name=name, reason=e.reason)) from None
    except ValueError as e:
        raise EngineError(500, t("variables.unreadable", name=name, reason=e)) from e
    except OSError as e:  # its message would show the path on the disk
        raise EngineError(500, t("variables.unreadable", name=name, reason=e.strerror)) from e


def read_variables(project: Path, name: str | None, edited: dict | None = None) -> dict[str, str]:
    """
    The variables with a name, or those of a group: its members one after the other, and the last one wins. No name, no
    variables. `edited` has what some variables (their values) or a group (its members) would hold after a change not yet saved.
    """
    edited = edited or {}
    if name is None:
        return {}
    if not is_group(project, name):
        return edited[name] if name in edited else _read_file(project, name)
    variables = {}
    for member in edited[name] if name in edited else members(project, name):
        try:
            variables |= edited[member] if member in edited else _read_file(project, member)
        except EngineError as e:  # going on without it would give wrong values in silence
            raise EngineError(e.code, t("group.member", name=name, reason=e.message)) from e
    return variables


# ---------- groups: variables one after the other ----------


def is_group(project: Path, name: str) -> bool:
    """Not if there are variables with that name, and the group was written by hand: they go on as before."""
    file = project / "variables" / f"{name}.yaml"
    return is_valid_name(name) and not file.with_suffix(".env").exists() and file.is_file()


def list_groups(project: Path) -> list[str]:
    return sorted(f.stem for f in (project / "variables").glob("*.yaml") if is_group(project, f.stem))


def group_file(project: Path, name: str) -> Path:
    if not is_group(project, name):
        raise EngineError(404, t("group.not_found", name=name))
    return project / "variables" / f"{name}.yaml"


def members(project: Path, name: str) -> list[str]:
    """The names of the variables of a group, in order. Plain variables have only themselves."""
    if not is_group(project, name):
        return [name]
    try:
        content = yaml.load(group_file(project, name).read_text(encoding="utf-8"), Loader=yaml.BaseLoader)  # names are text, also 123
        [(key, names)] = content.items() if isinstance(content, dict) else ()
        if key not in ("variables", "groups") or not _are_members(names):  # "groups" is how the first ones were written
            raise ValueError
    except (yaml.YAMLError, RecursionError, ValueError):  # the message would show some of the content, which can have values if it was written by hand
        raise EngineError(500, t("group.unreadable", name=name, reason=t("group.content"))) from None
    except OSError as e:
        raise EngineError(500, t("group.unreadable", name=name, reason=e.strerror)) from e
    return names


def _are_members(names: object) -> bool:
    """At least one, and none twice."""
    return isinstance(names, list) and all(isinstance(name, str) for name in names) and 0 < len(names) == len(set(names))


def group_text(project: Path, names: list[str]) -> str:
    """The content of the file. EngineError 422 if it cannot hold these names: that of another group, for example."""
    if not _are_members(names):
        raise EngineError(422, t("group.shape"))
    if unknown := [name for name in names if name not in list_variables(project)]:
        raise EngineError(422, t("group.unknown", names=", ".join(unknown)))
    return yaml.safe_dump({"variables": names})


def create_group(project: Path, name: str, names: list[str]) -> None:
    _check_new(project, name)
    _create(project / "variables" / f"{name}.yaml", group_text(project, names), "group.exists")


def users_of(project: Path, name: str) -> list[str]:
    """The names that lead to some variables: their own, and those of the groups that hold them. One that cannot be read is left out."""
    found = [name]
    for group in list_groups(project):
        with suppress(EngineError):
            if name in members(project, group):
                found.append(group)
    return found


def results(project: Path, names: list[str], edited: dict | None = None) -> dict[str, dict[str, str]]:
    """What each name gives, as in `read_variables`. One that cannot be read is left out: its calls are already stopped."""
    found = {}
    for name in names:
        with suppress(EngineError):
            found[name] = read_variables(project, name, edited)
    return found


def covering(project: Path, group: str, name: str) -> dict[str, str]:
    """In a group, what the members after one of them set: each variable with the name of the member that wins."""
    names = members(project, group)
    return {variable: later for later in names[names.index(name) + 1 :] for variable in _read_file(project, later)}


def changed_variables(before: str, after: str) -> dict[str, list[str]]:
    """What a new content changes in some variables: only the names, never the values."""
    new = parse_variables(after)
    try:
        return compared(parse_variables(before), new)
    except ValueError:  # written by hand, and wrong
        return compared({}, new)


def compared(old: dict[str, str], new: dict[str, str]) -> dict[str, list[str]]:
    return {
        "added": sorted(new.keys() - old.keys()),
        "changed": sorted(name for name in new.keys() & old.keys() if new[name] != old[name]),
        "removed": sorted(old.keys() - new.keys()),
    }
