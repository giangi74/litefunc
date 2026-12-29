"""Removes the libraries that nobody uses any more, and what was left by something interrupted."""

import asyncio
import os
import re
import time
import uuid
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path

from litefunc.environments import _delete, _unlock, _uv, environment_name
from litefunc.functions import EngineError
from litefunc.monitor import _size

ENVIRONMENT = re.compile("[0-9a-f]{16}")
LEFTOVER = re.compile(r"\.tmp-[0-9a-f]{32}(\.lock)?")  # what LiteFunc prepares aside, or moves aside to delete
YOUNG = 3600  # seconds: publishing installs the libraries before the version that uses them exists
IN_PROGRESS = 86400  # seconds: something prepared aside can still be at work


def unused(data: Path, environments: Path) -> int:
    """The bytes that `clean` gives back. OSError if a function cannot be read. Slow with many libraries."""
    homes, removed = _homes(data, environments)
    kept = []
    for home, used in homes.items():
        gone = {*_unused_environments(home, used), *_leftovers(home)}
        removed += [*gone, *_opened(home / "build/cache")]
        kept += [item for item in (*_items(home / "ready"), *_opened(home / "build")) if item not in gone and item.name != "cache"]
    # the libraries are links to the files of the cache: what an environment that stays has is not given back
    return _size(*removed, *kept) - _size(*kept) + _size(*_leftovers_of_data(data))


async def clean(data: Path, environments: Path) -> None:
    """OSError, before anything is deleted, if a function cannot be read: its libraries would look unused."""
    failure = None
    for home in await asyncio.to_thread(_remove, data, environments):
        cache = home / "build/cache"
        if _opened(cache):  # without it, deleting an environment gives nothing back
            await asyncio.to_thread(_unlock, cache)
            try:
                await _uv("cache", "clean", "--quiet", home=home)
            except EngineError as e:  # the code of a library may have caused it: the other projects are cleaned all the same
                failure = e
                continue
        if not (data / "projects" / home.name).exists() and not _items(home / "ready") and set(_opened(home / "build")) <= {cache}:
            await asyncio.to_thread(_delete, home)
    if failure:
        raise failure


def _remove(data: Path, environments: Path) -> list[Path]:
    """Returns the folders of the projects, where the cache remains."""
    # shortcut: a trial of a draft changed in the meantime may still run here and fail; count who uses each one if it happens
    homes, leftovers = _homes(data, environments)
    leftovers += _leftovers_of_data(data)
    for home, used in homes.items():
        leftovers += _leftovers(home)
        for environment in _unused_environments(home, used):
            aside = environment.with_name(f".tmp-{uuid.uuid4().hex}")  # a visible environment is always complete
            with suppress(FileNotFoundError):  # two cleanings together
                environment.rename(aside)
            leftovers.append(aside)
    for item in leftovers:
        _delete(item)
    return list(homes)


def _homes(data: Path, environments: Path) -> tuple[dict[Path, set[str]], list[Path]]:
    """The folder of each project with the environments it uses, none if it was deleted. Then what the previous layout left."""
    used = {project.name: {environment_name(folder) for folder in _drafts_and_versions(project)} for project in _items(data / "projects")}
    homes, old = {}, []
    for item in _items(environments):
        parts = {part.name for part in _items(item)} if not item.is_symlink() else set()
        if parts in ({"build"}, {"ready"}, {"build", "ready"}) or (item.name in used and parts):
            homes[item] = used.get(item.name, set())
        elif item.name not in used and (item.name == ".cache" or ENVIRONMENT.fullmatch(item.name)) and _older(item, YOUNG):
            old.append(item)
    return homes, old


def _unused_environments(home: Path, used: set[str]) -> list[Path]:
    return [
        item for item in _items(home / "ready")
        if ENVIRONMENT.fullmatch(item.name) and item.name not in used and _older(item, YOUNG)
    ]  # fmt: skip


def _leftovers(home: Path) -> list[Path]:
    """What was interrupted. In `build`, all that is not the cache: the code of a library can write there."""
    found = [item for item in _items(home / "ready") if LEFTOVER.fullmatch(item.name)]
    found += [item for item in _opened(home / "build") if item.name != "cache" or not item.is_dir(follow_symlinks=False)]
    return [item for item in found if _older(item, IN_PROGRESS, "st_ctime")]


def _opened(folder: Path) -> list[Path]:
    """What is in a folder where the code of a library can write, and that it can also close, or replace with a link."""
    if not folder.is_dir(follow_symlinks=False):
        return []
    if not os.access(folder, os.R_OK | os.W_OK | os.X_OK):
        with suppress(OSError, NotImplementedError):  # NotImplementedError: in the meantime it became a link
            os.chmod(folder, 0o700, follow_symlinks=False)
    return _items(folder)


def _drafts_and_versions(project: Path) -> Iterator[Path]:
    """All the folders with some code of a function. Unlike `glob`, an error is not the same as nothing."""
    for function in _items(project / "functions"):
        yield function / "draft"
        yield from _items(function / "versions")
        yield from (item / "draft" for item in _items(function / "stash"))


def _leftovers_of_data(data: Path) -> Iterator[Path]:
    for part in ("projects", "deployments", "templates"):
        for path, folders, files in os.walk((data / part).resolve()):
            found = [name for name in (*folders, *files) if LEFTOVER.fullmatch(name)]
            yield from (item for name in found if not (item := Path(path, name)).is_symlink() and _older(item, IN_PROGRESS, "st_ctime"))
            folders[:] = [name for name in folders if name not in found]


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
