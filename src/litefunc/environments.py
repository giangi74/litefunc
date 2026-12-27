"""A separate Python environment for each set of libraries."""

import asyncio
import hashlib
import re
import shutil
import sys
import uuid
from contextlib import suppress
from pathlib import Path

from litefunc.functions import EngineError, draft_folder, publish
from litefunc.i18n import t

NAME = r"(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)\s*(?P<extra>\[[^\]]*\])?"
OPTION = re.compile(r"--(?!requirement\b|editable\b).*")  # those two install libraries, without saying which version
PINNED = re.compile(rf"{NAME}\s*={{2,3}}\s*[^\s;,*]+\s*(;.*)?")
LIBRARY = re.compile(rf"{NAME}[^;]*(?P<condition>;.*)?")


async def _uv(*arguments: str, text: bytes = b"", folder: Path | None = None) -> str:
    try:
        process = await asyncio.create_subprocess_exec(
            "uv", *arguments, cwd=folder,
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
    environment = environments.resolve() / _name(content)
    if not environment.exists():
        # built aside and then renamed: a visible environment is always complete,
        # even if the service and the «publish» command prepare it at the same time
        copy = environment.with_name(f".tmp-{uuid.uuid4().hex}")
        try:
            await _uv("venv", "--quiet", "--relocatable", "--python", sys.executable, str(copy))
            if content.strip():
                await _uv(
                    "pip", "install", "--quiet", "--compile-bytecode",
                    "--python", str(copy / "bin/python"), "-r", "-", text=content, folder=folder,
                )  # fmt: skip
            try:
                copy.rename(environment)
            except OSError:
                if not environment.exists():
                    raise
        finally:
            shutil.rmtree(copy, ignore_errors=True)
    return environment / "bin/python"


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


async def publish_draft(environments: Path, project: Path, name: str) -> str:
    """Publishes the draft with the libraries it has been tried with, and returns the number of the version."""
    draft = draft_folder(project, name)
    file = draft / "requirements.txt"

    def read() -> str:
        return file.read_text(encoding="utf-8") if file.exists() else ""

    requirements = read()
    installed = (await _uv("pip", "freeze", "--python", str(await prepare(environments, draft)))).splitlines()
    if wrong := unpinned(requirements):
        raise ValueError(t("libraries.unpinned", lines="\n".join(_suggest(line, installed) for line in wrong)))
    options = [line for line in _lines(requirements) if line.startswith("--")]
    lock = "".join(f"{line}\n" for line in [*options, *installed])
    await _install(environments, draft, lock.encode())  # first, because a version that cannot be installed would stay forever
    if read() != requirements:
        raise EngineError(409, t("libraries.changed"))
    return publish(project, name, lock)
