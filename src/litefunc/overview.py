"""What the console tells about the projects: what they contain, what is in service and what an activation changes."""

import json
import time
from contextlib import suppress
from datetime import datetime
from pathlib import Path

from litefunc.call_log import CallLog
from litefunc.chains import chain_text, is_public, list_chains, parse_chain
from litefunc.deployments import (
    Release,
    active_release,
    active_version,
    answers_anyone,
    deployment_names,
    deployments_by_project,
    describe,
    in_service,
    lacking,
    list_deployments,
    paused,
    problems,
    public_names,
    read_release,
    scheduled,
)
from litefunc.drafts import hunks, list_functions, read
from litefunc.functions import EngineError
from litefunc.projects import is_group, list_groups, list_projects, list_variables, members, project_folder, read_variables, users_of
from litefunc.recordings import debugging, recorded
from litefunc.schedules import next_run


def home(data: Path, call_log: CallLog) -> list[dict]:
    """A summary of each project. One that cannot be read has only its error, and the others stay."""
    deployments = deployments_by_project(data)
    return [_summary(data, name, deployments.get(name, []), call_log) for name in list_projects(data)]


def _summary(data: Path, name: str, deployments: list[dict], call_log: CallLog) -> dict:
    try:
        project = project_folder(data, name)
        totals = _last_day(call_log, name, [d["name"] for d in deployments])["totals"]
        return {
            "name": name,
            "functions": len(list_functions(project)),
            "chains": len(list_chains(project)),
            "variables": len(list_variables(project)) + len(list_groups(project)),
            "deployments": [
                {"name": s["name"], "version": s["version"], "problem": _problem(s), "paused": s["paused"], "debug": _debug(data, s["name"])}
                for s in in_service(data, name, deployments)
            ],
            "calls": totals["calls"],
            "errors": totals["errors"],
        }
    except EngineError as e:
        return {"name": name, "error": e.message}
    except OSError as e:  # its message would show the path on the disk
        return {"name": name, "error": e.strerror}


def overview(data: Path, project: Path, call_log: CallLog) -> dict:
    """Everything in the page of a project. What cannot be read has its error. Of the variables, only how many they are."""
    services = in_service(data, project.name)
    active = {s["name"]: s for s in services}
    names = [d["name"] for d in list_deployments(data, project.name)]
    counted = {name: {"calls": 0, "errors": 0} for name in names}
    for row in _last_day(call_log, project.name, names)["functions"]:
        for key in ("calls", "errors"):
            counted[row["deployment"]][key] += row[key]
    used = {version.get("variables") for name in names for version in describe(data, name)["versions"]}
    return {
        "deployments": [_deployment(name, active.get(name)) | counted[name] for name in names],
        "functions": [f | {"deployments": _uses(data, services, "functions", f["name"])} for f in list_functions(project)],
        "chains": [_chain(data, project, c["name"], services) for c in list_chains(project)],
        "groups": [_variables(data, project, name, services, used) for name in list_groups(project)],
        "variables": [_variables(data, project, name, services, used) for name in list_variables(project)],
    }


def deployments_with_pauses(data: Path, project: str) -> list[dict]:
    """The deployments of a project, with the functions stopped in each."""
    stopped = {s["name"]: s["paused"] for s in in_service(data, project)}
    return [d | {"paused": stopped.get(d["name"], {})} for d in list_deployments(data, project)]


def starting_by_themselves(data: Path) -> dict[str, int]:
    """How many functions with a schedule are in service, and in how many deployments. Those that cannot be read are left out."""
    counts = []
    for name in deployment_names(data):
        with suppress(EngineError):
            counts.append(len(scheduled(data, active_release(data, name))))
    return {"functions": sum(counts), "deployments": sum(1 for count in counts if count)}


def where_in_service(data: Path, project: str, kind: str, name: str, text: str | None = None) -> list[dict]:
    """Where a function or a chain is in service. `kind` is "functions" or "chains", `text` the one of the chain in the project."""
    return _uses(data, in_service(data, project), kind, name, text)


def tests_using(project: Path, name: str) -> list[dict]:
    """The saved tests of functions and chains that use some variables, also `through` a group. Those that cannot be read are left out."""
    names = users_of(project, name)
    folders = {f"functions/{f['name']}": project / "functions" / f["name"] / "tests" for f in list_functions(project)}
    folders |= {f"chains/{c['name']}": project / "chains/tests" / c["name"] for c in list_chains(project)}
    found = []
    for owner, folder in folders.items():
        for file in sorted(folder.rglob("*.json")):
            path = file.relative_to(folder).as_posix()
            try:
                test = json.loads(read(folder, path)["text"] or "null")  # no text if it is too long: the console cannot open it either
            except (EngineError, OSError, ValueError, RecursionError):
                continue
            if isinstance(test, dict) and (used := test.get("variables")) in names:
                found.append({"id": owner, "test": path.removesuffix(".json")} | ({"through": used} if used != name else {}))
    return found


def deployment_state(data: Path, name: str, call_log: CallLog) -> dict:
    """The versions, what the active one cannot run, and the calls of the last 24 hours."""
    found = describe(data, name)
    release = _active_release(data, name)
    day = _last_day(call_log, found["project"], [name])
    return found | {
        "problems": problems(data, release) if release else None,
        "schedules": _schedules(data, release),
        "paused": paused(data, release) if release else {},
        "debug": _debug(data, name),
        "public": public_names(data, release) if release else [],
        "calls": {row["name"]: {"calls": row["calls"], "errors": row["errors"]} for row in day["functions"] + day["chains"]},
    }


def activation(data: Path, name: str, version: str, call_log: CallLog) -> dict:
    """What to know before activating a version, besides what `describe` says of it and of the active one."""
    release, current = read_release(data, name, version), _active_release(data, name)
    created = next(v["created"] for v in describe(data, name)["versions"] if v["version"] == version)
    chains = {}
    for chain, after in release.chains.items():
        before = current.chains.get(chain, after) if current else after
        if before != after:  # the same shape as in `drafts.compare`
            chains[chain] = {"path": f"{chain}.yaml", "state": "changed", "before": before, "after": after, "hunks": hunks(before, after)}
    return {
        "problems": problems(data, release),
        "missing": _missing_variables(data, current, release),
        "required": _required_variables(data, release),
        "trials": call_log.trials(name, version, _timestamp(created)),
        "chains": chains,
        "steps": {"before": _steps(current), "after": _steps(release)},
        "schedules": {"before": _schedules(data, current), "after": _schedules(data, release)},
        "paused": paused(data, release),
        "public": {"before": public_names(data, current) if current else [], "after": public_names(data, release)},
    }


def _debug(data: Path, name: str) -> dict[str, dict]:
    """The functions whose calls are being recorded, and how far each one is from its limits. Nothing of the requests."""
    found = {}
    for function, debug in debugging(data, name).items():
        count = 0
        with suppress(OSError):  # it stays in sight, or nobody could turn it off
            count = recorded(data, name, function, debug)
        if count < debug.calls:
            found[function] = {"until": debug.until, "calls": debug.calls, "recorded": count}
    return found


def _schedules(data: Path, release: Release | None) -> dict[str, dict]:
    """The functions that start by themselves, and when. The parameters stay out: they may be private."""
    now = time.time()
    return {
        name: {"timezone": s.timezone, "times": [{"cron": item.cron, "next": next_run(item.cron, s.timezone, now)} for item in s.times]}
        for name, s in (scheduled(data, release) if release else {}).items()
    }


def _steps(release: Release | None) -> dict[str, list[str] | None]:
    """The functions that each chain runs, or None if it is not valid."""
    found = {}
    for name, text in release.chains.items() if release else ():
        try:
            found[name] = [step.function for step in parse_chain(text)]
        except ValueError:  # `problems` has the reason
            found[name] = None
    return found


def _last_day(call_log: CallLog, project: str, deployments: list[str]) -> dict:
    return call_log.stats({project: (set(deployments), set())}, [time.time() - 86400], tests=False)


def _active_release(data: Path, name: str) -> Release | None:
    """None also if it cannot be read: `describe` has its error."""
    version = active_version(data, name)
    try:
        return read_release(data, name, version) if version else None
    except EngineError:
        return None


def _deployment(name: str, service: dict | None) -> dict:
    """`service` is None without an active version."""
    release = service["release"] if service else None
    return {
        "name": name,
        "active": service["version"] if service else None,
        "functions": len(release.functions) if release else 0,
        "chains": len(release.chains) if release else 0,
        "variables": release.variables if release else None,
        "problem": _problem(service) if service else None,
        "paused": service["paused"] if service else {},
    }


def _problem(service: dict) -> str | None:
    if service["error"]:
        return service["error"]
    found = service["problems"]
    return found["variables"] or "; ".join(f"{name}: {reason}" for name, reason in found["names"].items()) or None


def _chain(data: Path, project: Path, name: str, services: list[dict]) -> dict:
    text = steps = error = None
    public = False
    try:
        text = chain_text(project, name)
        steps = [step.function for step in parse_chain(text)]
        public = is_public(text)
    except (EngineError, ValueError) as e:
        error = str(e)
    return {"name": name, "steps": steps, "error": error, "public": public, "deployments": _uses(data, services, "chains", name, text)}


def _variables(data: Path, project: Path, name: str, services: list[dict], used: set[str]) -> dict:
    count = error = None
    made_of = []
    try:
        made_of = members(project, name) if is_group(project, name) else []
        count = len(read_variables(project, name))
    except EngineError as e:
        error = str(e)
    names = users_of(project, name)
    return {"name": name, "count": count, "members": made_of, "error": error, "used": not used.isdisjoint(names),
            "deployments": _uses(data, services, "variables", name, names=names)}  # fmt: skip


def _uses(data: Path, services: list[dict], kind: str, name: str, text: str | None = None, names: list[str] = ()) -> list[dict]:
    """The deployments whose active version includes something, with the version of a function. `names` are those that lead to some variables."""
    found = []
    for service in services:
        release = service["release"]
        if release is None:
            continue
        if release.variables not in names if kind == "variables" else name not in getattr(release, kind):
            continue
        stopped = service["problems"]
        found.append({
            "deployment": service["name"],
            "version": release.functions[name] if kind == "functions" else None,
            "changed": kind == "chains" and release.chains[name] != text,
            "problem": stopped["variables"] or (stopped["names"].get(name) if kind != "variables" else None),
            "paused": service["paused"].get(name) if kind == "functions" else None,
            "public": kind != "variables" and answers_anyone(data, release, name),
        })  # fmt: skip
    return found


def _missing_variables(data: Path, current: Release | None, release: Release) -> list[str]:
    """The names that the active version has and the other one has not."""
    if current is None or current.variables == release.variables:
        return []
    project = project_folder(data, release.project)
    try:
        after = read_variables(project, release.variables)
        return [name for name in read_variables(project, current.variables) if name not in after]
    except EngineError:  # nothing to compare: `problems` has the reason
        return []


def _required_variables(data: Path, release: Release) -> dict[str, dict]:
    try:
        return lacking(data, release, read_variables(project_folder(data, release.project), release.variables))
    except EngineError:  # `problems` has the reason
        return {}


def _timestamp(created: object) -> float:
    try:
        return datetime.fromisoformat(created).timestamp()
    except (TypeError, ValueError):  # changed by hand
        return 0
