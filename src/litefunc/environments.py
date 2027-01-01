"""A separate Python environment for each set of libraries of a project.

Each project has its own folder, or the libraries of one could reach the others. An installation, which runs
the code of the libraries, can write only in its part called `build`; the finished environments are in `ready`.
"""

import asyncio
import hashlib
import os
import re
import shutil
import sys
import tempfile
import uuid
from collections.abc import Iterable
from contextlib import suppress
from pathlib import Path

from litefunc import drafts
from litefunc.functions import EngineError, draft_folder, project_of, publish
from litefunc.i18n import t
from litefunc.sandbox import boxed

NAME = r"(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)\s*(?P<extra>\[[^\]]*\])?"
OPTION = re.compile(r"--(?!requirement\b|editable\b).*")  # those two install libraries, without saying which version
PINNED = re.compile(rf"{NAME}\s*={{2,3}}\s*[^\s;,*]+\s*(;.*)?")
LIBRARY = re.compile(rf"{NAME}[^;]*(?P<condition>;.*)?")
FOR_UV = re.compile(r"PATH|LANG|UV_.*|SSL_CERT_.*|.*_(proxy|PROXY)")  # the variables of the service that an installation can read


async def _uv(*arguments: str, home: Path, folder: Path | None = None, read: Iterable[Path] = (), text: bytes = b"") -> str:
    """`home` is the folder of the project among the libraries. uv starts in `folder`, if there is one."""
    build, shown = home / "build", [Path(sys.prefix), *read]
    if folder:
        folder = folder.resolve()
        shown.append(folder)
    env = {name: value for name, value in os.environ.items() if FOR_UV.fullmatch(name)} | {"UV_CACHE_DIR": str(build / "cache")}
    with (
        tempfile.TemporaryDirectory(prefix="litefunc-", ignore_cleanup_errors=True) as temporary,
        boxed(
            ["uv", *arguments], read=shown, write=[build], temporary=Path(temporary).resolve(), folder=folder or build, env=env
        ) as (command, options),
    ):
        try:
            process = await asyncio.create_subprocess_exec(
                *command, **options,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )  # fmt: skip
        except FileNotFoundError:
            raise EngineError(500, t("libraries.no_uv")) from None
        output, errors = await process.communicate(text)
    if process.returncode:
        raise EngineError(500, t("libraries.failed", output=(output + errors).decode(errors="replace").strip()))
    return output.decode()


async def prepare(environments: Path, folder: Path) -> Path:
    """Returns the Python that has the function's libraries, creating it if needed."""
    return await _install(environments, folder, _wanted(folder))


def _wanted(folder: Path) -> bytes:
    """What to install. For a version it is the list saved next to it when it was published, dependencies included."""
    for file in (folder.with_name(f"{folder.name}.lock"), folder / "requirements.txt"):
        with suppress(FileNotFoundError, NotADirectoryError):
            return file.read_bytes()
    return b""


def environment_name(folder: Path) -> str:
    """The folder of the environment that a draft or a version runs in."""
    return _name(_wanted(folder))


def _name(content: bytes) -> str:
    return hashlib.sha256(sys.version.encode() + b"\0" + content).hexdigest()[:16]


async def _install(environments: Path, folder: Path, content: bytes) -> Path:
    """The paths in the content, such as a folder of wheels, start from the folder of the function."""
    home = environments.resolve() / project_of(folder)
    environment = home / "ready" / _name(content)
    if not environment.exists():
        for part in ("build", "ready"):
            (home / part).mkdir(parents=True, exist_ok=True)
        # built aside and then renamed: a visible environment is always complete,
        # even if the service and the «publish» command prepare it at the same time
        copy = home / "build" / f".tmp-{uuid.uuid4().hex}"
        moved = home / "ready" / copy.name
        try:
            await _uv("venv", "--quiet", "--relocatable", "--python", sys.executable, str(copy), home=home)
            if content.strip():
                await _uv(
                    "pip", "install", "--quiet", "--compile-bytecode",
                    "--python", str(copy / "bin/python"), "-r", "-", home=home, folder=folder, text=content,
                )  # fmt: skip
            # the code of a library can put a link in its place, or delete it: checked only where that code does not reach
            with suppress(FileNotFoundError, PermissionError):
                copy.rename(moved)
            if moved.is_symlink() or not os.path.exists(moved / "bin/python"):  # Path.exists fails if the folder is closed
                raise EngineError(500, t("libraries.replaced"))
            try:
                moved.rename(environment)
            except OSError:
                if not environment.exists():
                    raise
        finally:
            _delete(copy)
            _delete(moved)
    return environment / "bin/python"


def _delete(item: Path) -> None:
    """Whatever it is, as far as possible: the code of a library may have left it. No link is followed."""
    with suppress(OSError):
        if item.is_dir(follow_symlinks=False):
            _unlock(item)
            shutil.rmtree(item, ignore_errors=True)
        else:
            item.unlink()


def _unlock(folder: Path) -> None:
    """Opens to the service the folders that the code of a library closed."""
    with suppress(OSError, NotImplementedError):  # NotImplementedError: it is a link
        os.chmod(folder, 0o700, follow_symlinks=False)
        for path, names, _, descriptor in os.fwalk(folder):
            if sys.platform == "linux":  # not by path: that code could still be running, and put a link in the middle of it
                path = f"/proc/self/fd/{descriptor}"
            for name in names:
                with suppress(OSError, NotImplementedError):
                    os.chmod(f"{path}/{name}", 0o700, follow_symlinks=False)


def _lines(requirements: str) -> list[str]:
    """Without comments and empty lines."""
    return [line for raw in requirements.splitlines() if (line := re.sub(r"(^|\s)#.*", "", raw).strip())]


def unpinned(requirements: str) -> list[str]:
    """The lines that do not say exactly which version of a library to install."""
    return [line for line in _lines(requirements) if not OPTION.fullmatch(line) and not PINNED.fullmatch(line)]


def _suggest(line: str, installed: list[str]) -> str:
    """The line with the version installed now, if there is one."""

    def plain(name: str) -> str:
        return re.sub(r"[-_.]+", "-", name).lower()

    versions = {plain(name): version for name, equals, version in (row.partition("==") for row in installed) if equals}
    library = LIBRARY.fullmatch(line)
    if not library or plain(library["name"]) not in versions:
        return line
    condition = f" {library['condition']}" if library["condition"] else ""
    return f"{line} → {library['name']}{library['extra'] or ''}=={versions[plain(library['name'])]}{condition}"


async def publish_draft(environments: Path, project: Path, name: str) -> tuple[str, bool]:
    """
    Publishes the draft with the libraries it has been tried with. Returns the number of the version, and whether it is a
    new one: if the latest has the same files and libraries, it is that one.
    """
    draft = draft_folder(project, name)
    file = draft / "requirements.txt"

    def read() -> str:
        return file.read_text(encoding="utf-8") if file.exists() else ""

    requirements = read()
    python = await prepare(environments, draft)
    # without the cache, which the code of a library can change
    frozen = await _uv("pip", "freeze", "--no-cache", "--python", str(python), home=python.parents[3], read=[python.parents[1]])
    installed = frozen.splitlines()
    if wrong := unpinned(requirements):
        raise ValueError(t("libraries.unpinned", lines="\n".join(_suggest(line, installed) for line in wrong)))
    options = [line for line in _lines(requirements) if line.startswith("--")]
    lock = "".join(f"{line}\n" for line in [*options, *installed])
    if latest := drafts.same_as_latest(project, name, lock):
        return latest, False
    await _install(environments, draft, lock.encode())  # first, because a version that cannot be installed would stay forever
    if read() != requirements:
        raise EngineError(409, t("libraries.changed"))
    return publish(project, name, lock), True
