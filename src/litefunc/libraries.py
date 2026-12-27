"""Removes the libraries that nobody uses any more, and what was left by something interrupted."""

import asyncio
import os
import re
import shutil
import time
import uuid
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path

from litefunc.environments import _uv, environment_name
from litefunc.monitor import _size

ENVIRONMENT = re.compile("[0-9a-f]{16}")
LEFTOVER = re.compile(r"\.tmp-[0-9a-f]{32}(\.lock)?")  # what LiteFunc prepares aside, or moves aside to delete
YOUNG = 3600  # seconds: publishing installs the libraries before the version that uses them exists
IN_PROGRESS = 86400  # seconds: something prepared aside can still be at work


def unused(data: Path, environments: Path) -> int:
    """The bytes that `clean` gives back. OSError if a function cannot be read. Slow with many libraries."""
    removed = {*_unused_environments(data, environments), *_leftovers(environments, deep=False)}
    cache = _own_cache(environments)
    found = [item for item in _items(environments) if item != cache]
    # the libraries are links to the files of the cache: what an environment that stays has is not given back
    everything = [*found, *(_items(cache) if cache else [])]  # not the two folders themselves, which stay
    return _size(*everything) - _size(*(item for item in found if item not in removed)) + _size(*_leftovers_of_data(data))


async def clean(data: Path, environments: Path) -> None:
    """OSError, before anything is deleted, if a function cannot be read: its libraries would look unused."""
    await asyncio.to_thread(_remove, data, environments)
    if _own_cache(environments):  # without it, deleting an environment gives nothing back
        await _uv("cache", "clean", "--quiet")


def _remove(data: Path, environments: Path) -> None:
    # shortcut: a trial of a draft changed in the meantime may still run here and fail; count who uses each one if it happens
    leftovers = [*_leftovers(environments, deep=False), *_leftovers_of_data(data)]
    for environment in _unused_environments(data, environments):
        aside = environment.with_name(f".tmp-{uuid.uuid4().hex}")  # a visible environment is always complete
        with suppress(FileNotFoundError):  # two cleanings together
            environment.rename(aside)
        leftovers.append(aside)
    for item in leftovers:
        if item.is_dir():
            shutil.rmtree(item, ignore_errors=True)
        else:
            item.unlink(missing_ok=True)


def _own_cache(environments: Path) -> Path | None:
    """The cache of uv, if it is among the libraries of this service as in Docker. Elsewhere it belongs to the user."""
    chosen = os.environ.get("UV_CACHE_DIR")
    cache = Path(chosen).resolve() if chosen else None
    return cache if cache and environments.resolve() in cache.parents else None


def _unused_environments(data: Path, environments: Path) -> list[Path]:
    used = {environment_name(folder) for folder in _drafts_and_versions(data)}
    return [
        item for item in _items(environments)
        if ENVIRONMENT.fullmatch(item.name) and item.name not in used and not item.is_symlink() and _older(item, YOUNG)
    ]  # fmt: skip


def _drafts_and_versions(data: Path) -> Iterator[Path]:
    """All the folders with some code of a function. Unlike `glob`, an error is not the same as nothing."""
    for project in _items(data / "projects"):
        for function in _items(project / "functions"):
            yield function / "draft"
            yield from _items(function / "versions")
            yield from (item / "draft" for item in _items(function / "stash"))


def _leftovers_of_data(data: Path) -> list[Path]:
    return [item for part in ("projects", "deployments", "templates") for item in _leftovers(data / part, deep=True)]


def _leftovers(folder: Path, deep: bool) -> Iterator[Path]:
    for path, folders, files in os.walk(folder.resolve()):
        found = [name for name in (*folders, *files) if LEFTOVER.fullmatch(name)]
        yield from (item for name in found if not (item := Path(path, name)).is_symlink() and _older(item, IN_PROGRESS, "st_ctime"))
        folders[:] = [name for name in folders if name not in found] if deep else []


def _items(folder: Path) -> list[Path]:
    try:
        return [folder.resolve() / name for name in os.listdir(folder)]
    except (FileNotFoundError, NotADirectoryError):
        return []


def _older(item: Path, seconds: float, moment: str = "st_mtime") -> bool:
    """`st_ctime` for what may be a copy still being made: it takes the date of the original, but not that of its last change."""
    try:
        return getattr(item.lstat(), moment) < time.time() - seconds
    except FileNotFoundError:  # deleted in the meantime
        return False
