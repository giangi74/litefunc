"""Deployments: numbered versions that never change, each with the exact functions, chains and variables to use."""

import json
import os
import shutil
import uuid
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import yaml

from litefunc.chains import is_public, parse_chain
from litefunc.drafts import version_folder
from litefunc.functions import EngineError, is_valid_name, read_settings
from litefunc.i18n import t
from litefunc.projects import project_folder, read_variables, results, users_of
from litefunc.schedules import Schedule



@dataclass(frozen=True)
class Release:
    """What a call can run, and with which variables."""

    project: str
    functions: dict[str, str]  # name -> version number, or "draft"
    chains: dict[str, str] = field(default_factory=dict)  # name -> text of the file
    variables: str | None = None
    deployment: str | None = None
    version: str | None = None
    test: bool = False
    caller: tuple[str, str] | None = None  # id and name of the token, for the log


class _Dumper(yaml.SafeDumper):
    """Writes texts of several lines as such, so that a chain can be read in the file."""


_Dumper.add_representer(str, lambda dumper, text: dumper.represent_scalar("tag:yaml.org,2002:str", text, style="|" if "\n" in text else None))


def _folder(data: Path, name: str) -> Path:
    folder = data / "deployments" / name
    if not is_valid_name(name) or not folder.is_dir():
        raise EngineError(404, t("deployment.not_found", name=name))
    return folder


def _numbers(folder: Path) -> list[str]:
    """The latest first."""
    return sorted((f.stem for f in (folder / "versions").glob("*.yaml") if f.stem.isdigit()), key=int, reverse=True)


def _active(folder: Path) -> str | None:
    file = folder / "active"
    try:
        return file.read_text().strip() if file.exists() else None
    except (OSError, ValueError) as e:  # the message of an OSError would show the path on the disk
        raise EngineError(500, t("deployment.active_unreadable", name=folder.name, reason=getattr(e, "strerror", e))) from e


def _release(parts: dict, name: str, version: str | None = None) -> Release:
    """ValueError if something is missing or has the wrong type."""
    project, functions, chains, variables = (parts.get(key) for key in ("project", "functions", "chains", "variables"))
    for key, value in (("functions", functions), ("chains", chains)):
        if not isinstance(value, dict) or not all(isinstance(text, str) for pair in value.items() for text in pair):
            raise ValueError(t("request.field", name=key))
    for key, valid in (("project", isinstance(project, str)), ("variables", variables is None or isinstance(variables, str))):
        if not valid:
            raise ValueError(t("request.field", name=key))
    return Release(project, functions, chains, variables, name, version)


def _check(data: Path, release: Release) -> None:
    """EngineError 422 if the parts do not exist in the project, or do not fit together."""
    try:
        project = project_folder(data, release.project)
        if not release.functions:
            raise ValueError(t("deployment.empty"))
        for name, version in release.functions.items():
            read_settings(version_folder(project, name, version))
        variables = read_variables(project, release.variables)
        for name, text in release.chains.items():
            _check_chain(release, name, text)
        if stuck := {name: found["names"] for name, found in lacking(data, release, variables).items() if found["strict"]}:
            raise ValueError("; ".join(_refusal(name, names, release.variables) for name, names in stuck.items()))
    except (EngineError, ValueError) as e:
        raise EngineError(422, str(e)) from e
    except OSError as e:
        raise EngineError(422, t("service.disk", reason=e.strerror)) from e


def _refusal(function: str, names: list[str], where: str | None) -> str:
    return t("deployment.lacking" if where else "deployment.lacking_no_variables", name=function, names=", ".join(names), where=where)


def lacking(data: Path, release: Release, variables: dict[str, str]) -> dict[str, dict]:
    """
    The functions that would not receive all the variables they need: which ones, and whether they are strict about it.
    It never stops a call. A function whose settings cannot be read is left out: `problems` has the reason.
    """
    found = {}
    for name, version in release.functions.items():
        try:
            settings = read_settings(version_folder(project_folder(data, release.project), name, version))
        except (EngineError, ValueError, OSError):
            continue
        if names := settings.missing(variables):
            found[name] = {"names": names, "strict": settings.variables.strict}
    return found


def losses(data: Path, project: str, name: str, content: dict | list) -> list[dict]:
    """
    The functions in service that a new content of some variables, or of a group, would leave without some of those they need,
    also through a group. What was already missing does not count, or nothing else could be saved. If what was there cannot
    be read nobody knows: everything that is missing is named, but it does not block who is putting it right.
    """
    folder = project_folder(data, project)
    names = users_of(folder, name)
    before, after = results(folder, names), results(folder, names, {name: content})
    found = []
    for deployment in list_deployments(data, project):
        try:
            release = active_release(data, deployment["name"])
        except EngineError:  # not in service, or it cannot be read
            continue
        if release.variables not in after:
            continue
        already = lacking(data, release, before[release.variables]) if release.variables in before else {}
        for function, lack in lacking(data, release, after[release.variables]).items():
            if names := [name for name in lack["names"] if name not in already.get(function, {"names": []})["names"]]:
                found.append({"deployment": deployment["name"], "function": function, "names": names, "strict": lack["strict"] and release.variables in before})
    return found


def _check_chain(release: Release, name: str, text: str) -> None:
    if not is_valid_name(name):
        raise ValueError(t("name.invalid"))
    if name in release.functions:
        raise ValueError(t("deployment.same_name", name=name))
    try:
        for number, step in enumerate(parse_chain(text), 1):
            if step.function not in release.functions:
                raise ValueError(t("chain.step", number=number, message=t("deployment.not_included", name=step.function)))
    except ValueError as e:
        raise ValueError(t("deployment.chain", name=name, reason=e)) from e


def problems(data: Path, release: Release) -> dict:
    """
    Why calls to this release would stop before running anything: "variables" is the reason that stops all of them,
    or None; "names" has the reason of each function or chain that has one. The checks are those of a call.
    """

    def reason(check: Callable) -> str | None:
        try:
            check(project_folder(data, release.project))
        except (EngineError, ValueError) as e:
            return str(e)
        except OSError as e:
            return t("service.disk", reason=e.strerror)

    variables = reason(lambda project: read_variables(project, release.variables))
    found = {name: reason(lambda project: read_settings(version_folder(project, name, release.functions[name]))) for name in release.functions}
    for name, text in release.chains.items():
        found[name] = _chain_problem(text, found, release)
    return {"variables": variables, "names": {name: text for name, text in found.items() if text}}


def _chain_problem(text: str, found: dict[str, str | None], release: Release) -> str | None:
    """`found` has the problems of the functions."""
    try:
        steps = parse_chain(text)
    except ValueError as e:
        return str(e)
    for number, step in enumerate(steps, 1):
        included = step.function in release.functions
        if message := found[step.function] if included else t("deployment.not_included", name=step.function):
            return t("chain.step", number=number, message=message)


def _write(folder: Path, release: Release, number: str) -> None:
    content = {"project": release.project, "created": _now()}
    if release.variables is not None:
        content["variables"] = release.variables
    content |= {"functions": release.functions, "chains": release.chains}
    text = yaml.dump(content, Dumper=_Dumper, sort_keys=False, allow_unicode=True)
    _replace(folder / "versions" / f"{number}.yaml", text, read_only=True)
    _replace(folder / "last", number)


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _replace(file: Path, text: str, read_only: bool = False) -> None:
    temporary = file.with_name(f".tmp-{uuid.uuid4().hex}")
    try:
        with temporary.open("wb") as f:
            f.write(text.encode())
            f.flush()
            os.fsync(f.fileno())  # or after a power cut the file could be empty
        if read_only:
            temporary.chmod(0o444)
        os.replace(temporary, file)
    finally:
        temporary.unlink(missing_ok=True)


def create_deployment(data: Path, project: str, name: str, parts: dict) -> str:
    """`parts` holds "functions" (name: version), "chains" (name: text) and "variables" (a name, or None)."""
    if not is_valid_name(name):
        raise EngineError(422, t("name.invalid"))
    folder = data / "deployments" / name
    if folder.exists():
        raise EngineError(409, t("deployment.exists", name=name))
    release = _checked(data, parts | {"project": project}, name)
    copy = folder.with_name(f".tmp-{uuid.uuid4().hex}")
    try:
        (copy / "versions").mkdir(parents=True)
        _write(copy, release, "0001")
        copy.rename(folder)
    finally:
        shutil.rmtree(copy, ignore_errors=True)
    return "0001"


def create_version(data: Path, name: str, parts: dict) -> str:
    folder = _folder(data, name)
    release = _checked(data, parts | {"project": deployment_project(data, name)}, name)
    last = int((folder / "last").read_text()) if (folder / "last").exists() else 0
    number = f"{max([last, *map(int, _numbers(folder))]) + 1:04d}"
    _write(folder, release, number)
    return number


def _checked(data: Path, parts: dict, name: str) -> Release:
    try:
        release = _release(parts, name)
    except ValueError as e:
        raise EngineError(422, str(e)) from e
    _check(data, release)
    return release


def deployment_project(data: Path, name: str) -> str:
    """Every version belongs to the same project."""
    folder = _folder(data, name)
    problem = EngineError(500, t("deployment.not_active", name=name))
    for number in _numbers(folder):
        try:
            return read_release(data, name, number).project
        except EngineError as e:
            problem = e
    raise problem


def read_release(data: Path, name: str, version: str) -> Release:
    folder = _folder(data, name)
    file = folder / "versions" / f"{version}.yaml"
    if not str(version).isdigit() or not file.exists():
        raise EngineError(404, t("deployment.no_version", name=name, version=version))
    try:
        # BaseLoader keeps every value as text: a function can be called "yes" or "123"
        content = yaml.load(file.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        return _release(content if isinstance(content, dict) else {}, name, version)
    except (yaml.YAMLError, RecursionError, ValueError) as e:
        raise EngineError(500, t("deployment.unreadable", name=name, version=version, reason=e)) from e
    except OSError as e:  # its message would show the path on the disk
        raise EngineError(500, t("deployment.unreadable", name=name, version=version, reason=e.strerror)) from e


def active_release(data: Path, name: str) -> Release:
    version = _active(_folder(data, name))
    if version is None:
        raise EngineError(404, t("deployment.not_active", name=name))
    try:
        return read_release(data, name, version)
    except EngineError as e:  # deleted by hand: it is not the caller who asked for something wrong
        raise EngineError(500, e.message) from e


def active_version(data: Path, name: str) -> str | None:
    return _active(_folder(data, name))


def activate(data: Path, name: str, version: str) -> None:
    _check(data, read_release(data, name, version))
    _replace(_folder(data, name) / "active", version)


def deployment_names(data: Path) -> list[str]:
    """In every project. OSError if the disk does not answer: it is not the same as having none."""
    try:
        return sorted(os.listdir(data / "deployments"))
    except FileNotFoundError:
        return []


# ---------- who can call ----------


def answers_anyone(data: Path, release: Release, name: str) -> bool:
    """Whether a call to this name needs no token. A function with a schedule has no address."""
    try:
        if name in release.chains:  # as a call does, before the functions
            return is_public(release.chains[name])
        settings = read_settings(version_folder(project_folder(data, release.project), name, release.functions[name]))
        return settings.public and settings.schedule is None
    except Exception:  # whatever goes wrong, it stays closed: PyYAML raises more than its own errors
        return False


def public_names(data: Path, release: Release) -> list[str]:
    return sorted(name for name in release.functions.keys() | release.chains.keys() if answers_anyone(data, release, name))


# ---------- functions that start by themselves ----------


def scheduled(data: Path, release: Release, errors: list | None = None) -> dict[str, Schedule]:
    """The functions with a schedule. Those whose settings cannot be read are left out: `problems` has the reason. `errors` collects why."""
    found = {}
    for name, version in release.functions.items():
        try:
            schedule = read_settings(version_folder(project_folder(data, release.project), name, version)).schedule
        except (EngineError, ValueError, OSError) as e:
            if errors is not None:
                errors.append(e)
            continue
        if schedule:
            found[name] = schedule
    return found


def _pauses(folder: Path, errors: list | None = None) -> dict[str, str] | None:
    """The functions stopped by the user, each with the date. None if the file cannot be read."""
    try:
        found = json.loads((folder / "paused.json").read_bytes())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as e:
        if errors is not None:
            errors.append(e)
        return None
    return found if isinstance(found, dict) and all(isinstance(since, str) for since in found.values()) else None


def paused(data: Path, release: Release, errors: list | None = None) -> dict[str, str]:
    """
    The scheduled functions of a release that do not start, each with the date. If it is not known which ones they are, all
    of them and without a date: better still, and shown as such, than started by mistake.
    """
    found = _pauses(_folder(data, release.deployment), errors)
    if found == {}:  # nearly always: the settings need not be read
        return {}
    return {name: found[name] if found else "" for name in scheduled(data, release) if found is None or name in found}


def pause(data: Path, name: str, function: str) -> None:
    release = active_release(data, name)
    if function not in scheduled(data, release):
        raise EngineError(404, t("schedule.not_scheduled", name=function, deployment=name))
    _write_pauses(data, name, {function: _now()} | _known_pauses(data, name))


def resume(data: Path, name: str, function: str) -> bool:
    """Whether it was suspended."""
    found = _known_pauses(data, name)
    if function not in found:
        return False
    del found[function]
    _write_pauses(data, name, found)
    return True


def _known_pauses(data: Path, name: str) -> dict[str, str]:
    found = _pauses(_folder(data, name))
    return paused(data, active_release(data, name)) if found is None else found


def _write_pauses(data: Path, name: str, found: dict[str, str]) -> None:
    _replace(_folder(data, name) / "paused.json", json.dumps(found))


def deployments_by_project(data: Path) -> dict[str, list[dict]]:
    """The deployments of all the projects, each with its active version, or the error if it cannot be read. They are read once."""
    found = defaultdict(list)
    for folder in sorted((data / "deployments").glob("*")):
        if not is_valid_name(folder.name) or not folder.is_dir():
            continue
        try:
            owner = deployment_project(data, folder.name)
        except EngineError:  # nothing in it can be read
            continue
        try:
            found[owner].append({"name": folder.name, "active": _active(folder)})
        except EngineError as e:
            found[owner].append({"name": folder.name, "active": None, "error": e.message})
    return found


def count_active(data: Path) -> int:
    """How many are in service, also if what they hold cannot be read. OSError if the disk does not answer."""
    return sum((data / "deployments" / name / "active").exists() for name in deployment_names(data))


def list_deployments(data: Path, project: str) -> list[dict]:
    return deployments_by_project(data).get(project, [])


def in_service(data: Path, project: str, deployments: list[dict] | None = None) -> list[dict]:
    """
    The deployments with an active version: its release and its problems, or the error if it cannot be read.
    `deployments` are those of the project, if they have already been listed.
    """
    found = []
    for deployment in list_deployments(data, project) if deployments is None else deployments:
        name, version, error = deployment["name"], deployment["active"], deployment.get("error")
        if version is None and error is None:
            continue
        service = {"name": name, "version": version, "release": None, "problems": None, "paused": {}, "error": error}
        if version is not None:
            try:
                release = read_release(data, name, version)
                service |= {"release": release, "problems": problems(data, release), "paused": paused(data, release)}
            except EngineError as e:
                service["error"] = e.message
        found.append(service)
    return found


def describe(data: Path, name: str) -> dict:
    """The latest version first. One that cannot be read has only its error."""
    folder = _folder(data, name)
    active, versions = _active(folder), []
    for number in _numbers(folder):
        version = {"version": number, "active": number == active}
        try:
            release = read_release(data, name, number)
        except EngineError as e:
            versions.append(version | {"error": e.message})
            continue
        created = yaml.load((folder / "versions" / f"{number}.yaml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader).get("created")
        versions.append(version | {
            "created": created, "variables": release.variables, "functions": release.functions, "chains": release.chains,
        })  # fmt: skip
    return {"name": name, "project": deployment_project(data, name), "active": active, "versions": versions}


def deployments_using(data: Path, project: str, *, function: str | None = None, variables: str | None = None) -> list[dict]:
    """The versions of the deployments, active or not, that include the function or use the variables, also `through` a group."""
    names = users_of(project_folder(data, project), variables) if variables is not None else []
    found = []
    for deployment in list_deployments(data, project):
        for version in describe(data, deployment["name"])["versions"]:
            if "error" in version:
                continue
            if (function is not None and function in version["functions"]) or version["variables"] in names:
                through = {"through": version["variables"]} if names and version["variables"] != variables else {}
                found.append({"name": deployment["name"], "version": version["version"], "active": version["active"]} | through)
    return found


def delete_version(data: Path, name: str, version: str) -> None:
    folder = _folder(data, name)
    numbers = _numbers(folder)
    if version not in numbers:
        raise EngineError(404, t("deployment.no_version", name=name, version=version))
    if version == _active(folder):
        raise EngineError(409, t("deployment.version_active", version=version))
    if len(numbers) == 1:
        raise EngineError(409, t("deployment.last_version", version=version))
    (folder / "versions" / f"{version}.yaml").unlink()


def delete_deployment(data: Path, name: str) -> None:
    folder = _folder(data, name)
    # moved aside first: if deleting stops halfway, no broken deployment is left in use
    aside = folder.with_name(f".tmp-{uuid.uuid4().hex}")
    folder.rename(aside)
    shutil.rmtree(aside)
