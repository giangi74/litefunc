"""Projects: folders that hold functions, chains and groups of environment variables."""

import shutil
import uuid
from pathlib import Path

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


def create_group(project: Path, group: str) -> None:
    if not is_valid_name(group):
        raise EngineError(422, t("name.invalid"))
    folder = project / "variables"
    folder.mkdir(exist_ok=True)
    try:
        (folder / f"{group}.env").touch(exist_ok=False)
    except FileExistsError:
        raise EngineError(409, t("group.exists", name=group)) from None


def read_group(project: Path, group: str | None) -> dict[str, str]:
    """No group, no variables."""
    if group is None:
        return {}
    file = group_file(project, group)
    try:
        return parse_variables(file.read_text(encoding="utf-8"))
    except UnicodeDecodeError as e:  # its message would show some of the content
        raise EngineError(500, t("group.unreadable", name=group, reason=e.reason)) from None
    except ValueError as e:
        raise EngineError(500, t("group.unreadable", name=group, reason=e)) from e
    except OSError as e:  # its message would show the path on the disk
        raise EngineError(500, t("group.unreadable", name=group, reason=e.strerror)) from e


def changed_variables(before: str, after: str) -> dict[str, list[str]]:
    """What a new content changes in a group: only the names, never the values."""
    new = parse_variables(after)
    try:
        old = parse_variables(before)
    except ValueError:  # written by hand, and wrong
        old = {}
    return {
        "added": sorted(new.keys() - old.keys()),
        "changed": sorted(name for name in new.keys() & old.keys() if new[name] != old[name]),
        "removed": sorted(old.keys() - new.keys()),
    }
