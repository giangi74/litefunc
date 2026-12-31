"""Projects: folders that hold functions, chains and groups of environment variables."""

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


# ---------- groups of environment variables ----------


def list_groups(project: Path) -> list[str]:
    return sorted(f.stem for f in (project / "variables").glob("*.env") if is_valid_name(f.stem))


def group_file(project: Path, group: str) -> Path:
    file = project / "variables" / f"{group}.env"
    if not is_valid_name(group) or not file.is_file():
        raise EngineError(404, t("group.not_found", name=group))
    return file


def _check_new(project: Path, name: str) -> None:
    """Groups and metagroups are chosen in the same way, so they share the names."""
    if not is_valid_name(name):
        raise EngineError(422, t("name.invalid"))
    for suffix, key in ((".env", "group.exists"), (".yaml", "metagroup.exists")):
        if (project / "variables" / f"{name}{suffix}").exists():
            raise EngineError(409, t(key, name=name))


def _create(file: Path, text: str, key: str) -> None:
    file.parent.mkdir(exist_ok=True)
    try:
        with file.open("x", encoding="utf-8") as f:
            f.write(text)
    except FileExistsError:  # another one just now
        raise EngineError(409, t(key, name=file.stem)) from None


def create_group(project: Path, group: str) -> None:
    _check_new(project, group)
    _create(project / "variables" / f"{group}.env", "", "group.exists")


def _read_variables(project: Path, group: str) -> dict[str, str]:
    file = group_file(project, group)
    try:
        return parse_variables(file.read_text(encoding="utf-8"))
    except UnicodeDecodeError as e:  # its message would show some of the content
        raise EngineError(500, t("group.unreadable", name=group, reason=e.reason)) from None
    except ValueError as e:
        raise EngineError(500, t("group.unreadable", name=group, reason=e)) from e
    except OSError as e:  # its message would show the path on the disk
        raise EngineError(500, t("group.unreadable", name=group, reason=e.strerror)) from e


def read_group(project: Path, group: str | None, edited: dict | None = None) -> dict[str, str]:
    """
    The variables of a group, or of a metagroup: those of its groups one after the other, and the last one wins. No group,
    no variables. `edited` has what a group (its variables) or a metagroup (its groups) would hold after a change not yet saved.
    """
    edited = edited or {}
    if group is None:
        return {}
    if not is_metagroup(project, group):
        return edited[group] if group in edited else _read_variables(project, group)
    variables = {}
    for name in edited[group] if group in edited else members(project, group):
        try:
            variables |= edited[name] if name in edited else _read_variables(project, name)
        except EngineError as e:  # going on without it would give wrong values in silence
            raise EngineError(e.code, t("metagroup.member", name=group, reason=e.message)) from e
    return variables


# ---------- metagroups: groups one after the other ----------


def is_metagroup(project: Path, name: str) -> bool:
    """Not if there is a group with that name, and the other was written by hand: the group goes on as before."""
    file = project / "variables" / f"{name}.yaml"
    return is_valid_name(name) and not file.with_suffix(".env").exists() and file.is_file()


def list_metagroups(project: Path) -> list[str]:
    return sorted(f.stem for f in (project / "variables").glob("*.yaml") if is_metagroup(project, f.stem))


def metagroup_file(project: Path, name: str) -> Path:
    if not is_metagroup(project, name):
        raise EngineError(404, t("metagroup.not_found", name=name))
    return project / "variables" / f"{name}.yaml"


def members(project: Path, name: str) -> list[str]:
    """The groups of a metagroup, in order. A group has only itself."""
    if not is_metagroup(project, name):
        return [name]
    try:
        content = yaml.load(metagroup_file(project, name).read_text(encoding="utf-8"), Loader=yaml.BaseLoader)  # names are text, also 123
        if not isinstance(content, dict) or content.keys() != {"groups"} or not _are_members(content["groups"]):
            raise ValueError
    except (yaml.YAMLError, RecursionError, ValueError):  # the message would show some of the content, which can have values if it was written by hand
        raise EngineError(500, t("metagroup.unreadable", name=name, reason=t("metagroup.content"))) from None
    except OSError as e:
        raise EngineError(500, t("metagroup.unreadable", name=name, reason=e.strerror)) from e
    return content["groups"]


def _are_members(groups: object) -> bool:
    """At least one, and none twice."""
    return isinstance(groups, list) and all(isinstance(name, str) for name in groups) and 0 < len(groups) == len(set(groups))


def metagroup_text(project: Path, groups: list[str]) -> str:
    """The content of the file. EngineError 422 if it cannot hold these groups: not another metagroup, for example."""
    if not _are_members(groups):
        raise EngineError(422, t("metagroup.shape"))
    if unknown := [name for name in groups if name not in list_groups(project)]:
        raise EngineError(422, t("metagroup.unknown", names=", ".join(unknown)))
    return yaml.safe_dump({"groups": groups}, sort_keys=False)


def create_metagroup(project: Path, name: str, groups: list[str]) -> None:
    _check_new(project, name)
    _create(project / "variables" / f"{name}.yaml", metagroup_text(project, groups), "metagroup.exists")


def users_of(project: Path, group: str) -> list[str]:
    """The names that lead to a group: its own, and those of the metagroups that hold it. One that cannot be read is left out."""
    found = [group]
    for name in list_metagroups(project):
        with suppress(EngineError):
            if group in members(project, name):
                found.append(name)
    return found


def results(project: Path, names: list[str], edited: dict | None = None) -> dict[str, dict[str, str]]:
    """What each group or metagroup gives, as in `read_group`. One that cannot be read is left out: its calls are already stopped."""
    found = {}
    for name in names:
        with suppress(EngineError):
            found[name] = read_group(project, name, edited)
    return found


def covering(project: Path, name: str, group: str) -> dict[str, str]:
    """In a metagroup, the variables of the groups that come after one, each with the group that wins."""
    groups = members(project, name)
    return {variable: later for later in groups[groups.index(group) + 1 :] for variable in _read_variables(project, later)}


def changed_variables(before: str, after: str) -> dict[str, list[str]]:
    """What a new content changes in a group: only the names, never the values."""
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
