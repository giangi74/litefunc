"""What the engine leaves on the disk for the console, which reads it without asking the engine anything."""

import json
import time
from pathlib import Path

from litefunc.deployments import _replace

STALE = 30  # seconds: the engine writes its state every ten
FIELDS = {
    "time", "available", "samples", "cores", "memory_limit", "running", "waiting", "refused", "schedules_checked", "isolation",
    "unlogged", "settings_error", "schedules_stopped",
}  # fmt: skip


def engine_folder(data: Path) -> Path:
    """The only one where the engine writes. More engines would have one each."""
    return data / "engines/main"


def write_state(data: Path, values: dict) -> None:
    folder = engine_folder(data)
    folder.mkdir(parents=True, exist_ok=True)
    _replace(folder / "state.json", json.dumps(values))


def read_state(data: Path) -> dict | None:
    """None if it is missing or makes no sense: the engine has never started, or is of another release."""
    try:
        found = json.loads((engine_folder(data) / "state.json").read_bytes())
    except (OSError, ValueError, RecursionError):
        return None
    return found if isinstance(found, dict) and found.keys() >= FIELDS and isinstance(found["time"], int | float) else None


def silent_since(state: dict | None) -> float | None:
    """When the engine wrote its state for the last time, 0 if nobody knows. None if it is just now: the engine is running."""
    if state is None:
        return 0.0
    return state["time"] if state["time"] < time.time() - STALE else None


def in_force(engine) -> tuple[str | None, str | None]:
    """
    Since when the schedules are stopped, and why the options cannot be read. As the engine sees it, which is the one that
    starts them, unless it has not yet had the time to look at the last change.
    """
    state = read_state(engine.data)
    try:
        changed = (engine.data / "settings.json").stat().st_mtime
    except OSError:
        changed = 0
    if silent_since(state) is None and state["time"] > changed:
        return state["schedules_stopped"], state["settings_error"]
    return engine.options.schedules_stopped, engine.options_error
