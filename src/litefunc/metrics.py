"""
The state of the service in one answer, for a monitoring system. Only numbers, names, dates and yes or no. When in
doubt it warns: what cannot be read is never a zero, nor a sign that all is well.
"""

import sqlite3
import time
import traceback
from datetime import UTC, datetime
from pathlib import Path

from litefunc.call_log import CallLog
from litefunc.deployments import active_release, active_version, deployment_names, deployment_project, paused, problems, scheduled
from litefunc.functions import EngineError, is_valid_name
from litefunc.i18n import t
from litefunc.projects import project_folder

WINDOW = 300  # seconds: what the counts are about
STALE = 60  # seconds: an older sample of CPU and memory says nothing about now


def read(engine, expires: str | None) -> dict:
    """`expires` is that of the token used to ask. It runs in a thread while the service goes on: what changes is copied."""
    now = time.time()
    if engine.call_log.waiting or engine.call_log.refused_at > now - WINDOW:  # an outcome, or the counts, would be wrong
        raise EngineError(500, t("metrics.no_log"))
    try:
        deployments, functions, schedules = _in_service(engine.data, engine.history, engine.history.finished(now - WINDOW))
    except sqlite3.Error as e:
        traceback.print_exc()
        raise EngineError(500, t("metrics.no_log")) from e
    if engine.history.behind:
        raise EngineError(500, t("metrics.no_log"))
    if engine.options.schedules_stopped is not None:
        for schedule in schedules:
            schedule["paused"] = True
    if engine.options_error:  # nobody has stopped them: who has some must be warned
        silent = {schedule["deployment"] for schedule in schedules}
        for deployment in deployments:
            deployment["ready"] = deployment["ready"] and deployment["name"] not in silent
    monitor, executor = engine.monitor, engine.executor
    sample = monitor.samples[-1] if monitor.samples else None
    if not sample or sample["time"] < now - STALE:  # the sampling has stopped
        sample = {"cpu": None, "memory": None}
    return {
        "token_expires": expires,
        "cpu": sample["cpu"],
        "memory": sample["memory"],
        "memory_limit": monitor.memory_limit() if monitor.available else None,
        "queue": {
            "running": executor.running,
            "waiting": executor.waiting,
            "refused": sum(moment >= now - WINDOW for moment in engine.refused.copy()),
        },
        "disks": monitor.free(),
        "deployments": deployments,
        "functions": functions,
        "schedules_checked": _date(engine.schedules_checked),
        "schedules": schedules,
    }


def _date(moment: float) -> str:
    return datetime.fromtimestamp(moment, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _in_service(data: Path, log: CallLog, calls: dict) -> tuple[list, list, list]:
    """The deployments with an active version, their functions and chains, and their schedules."""
    deployments, functions, schedules = [], [], []
    for name in deployment_names(data):
        try:
            version = active_version(data, name)
        except EngineError as e:
            if e.code == 404:  # not a deployment
                continue
            version = ""  # it cannot be read
        if version is None:
            continue
        project, ready, names, times = None, False, [], []
        try:
            release = active_release(data, name)
            project, version = release.project, release.version
            listed = [(n, "function") for n in release.functions] + [(n, "chain") for n in release.chains]
            if all(is_valid_name(n) for n, _ in listed):  # otherwise the file is damaged, and its keys can be any text
                found = problems(data, release)
                stopped = paused(data, release)
                try:
                    project_folder(data, project)
                    own = found["names"]
                except EngineError:  # it stops everything: one warning for the deployment, not one for each function
                    own = {}
                times = [
                    (function, number, function in stopped)
                    for function, schedule in scheduled(data, release).items()
                    for number in range(1, len(schedule.times) + 1)
                ]
                names = [(n, kind, n not in own) for n, kind in listed]
                ready = not found["variables"] and "" not in stopped.values()  # no date: the file of the pauses cannot be read
        except EngineError:  # the console says why
            pass
        except Exception:  # one damaged deployment must not hide the others
            traceback.print_exc()
        if not ready and not (data / "deployments" / name).is_dir():  # deleted while it was being read
            continue
        if project is None:
            try:
                project = deployment_project(data, name)
            except Exception:
                pass  # no version can be read
        deployments.append({
            "name": name,
            # a damaged file can contain anything: only what looks like a name or a number comes out
            "project": project if project and is_valid_name(project) else None,
            "version": version if version.isascii() and version.isdigit() else None,
            "ready": ready,
        })  # fmt: skip
        for function, kind, fine in sorted(names):
            counts = calls.get((name, f"chains/{function}" if kind == "chain" else function))
            functions.append(
                {"deployment": name, "name": function, "kind": kind, "ready": fine}
                | (counts or {"calls": 0, "failed": 0, "rejected": 0, "slow_ms": None})
            )
        for function, number, stopped_by_user in sorted(times):
            last = log.last_start(project, name, function, number)
            schedules.append({
                "deployment": name, "name": function, "number": number, "paused": stopped_by_user,
                "last": _date(last[0]) if last else None, "status": last[1] if last else None,
            })  # fmt: skip
    return deployments, functions, schedules
