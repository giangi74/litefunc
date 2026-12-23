"""A separate Python environment for each set of libraries."""

import asyncio
import hashlib
import shutil
import sys
import uuid
from pathlib import Path

from openlambda.functions import EngineError


async def _uv(*arguments: str) -> None:
    try:
        process = await asyncio.create_subprocess_exec(
            "uv", *arguments, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
        )
    except FileNotFoundError:
        raise EngineError(500, "manca il programma uv, che installa le librerie delle funzioni") from None
    output, _ = await process.communicate()
    if process.returncode:
        raise EngineError(500, f"librerie non installate:\n{output.decode(errors='replace').strip()}")


async def prepare(environments: Path, folder: Path) -> Path:
    """Returns the Python that has the function's libraries, creating it if needed."""
    requirements = folder / "requirements.txt"
    content = requirements.read_bytes() if requirements.exists() else b""
    # shortcut: unpinned versions in requirements.txt can change if the environments folder
    # is deleted; if that becomes a problem, save the resolved versions when publishing
    digest = hashlib.sha256(sys.version.encode() + b"\0" + content).hexdigest()[:16]
    environment = environments.resolve() / digest
    if not environment.exists():
        # built aside and then renamed: a visible environment is always complete,
        # even if the service and the «publish» command prepare it at the same time
        copy = environment.with_name(f".tmp-{uuid.uuid4().hex}")
        try:
            await _uv("venv", "--quiet", "--relocatable", "--python", sys.executable, str(copy))
            if content.strip():
                await _uv(
                    "pip", "install", "--quiet", "--compile-bytecode",
                    "--python", str(copy / "bin/python"), "-r", str(requirements),
                )  # fmt: skip
            try:
                copy.rename(environment)
            except OSError:
                if not environment.exists():
                    raise
        finally:
            shutil.rmtree(copy, ignore_errors=True)
    return environment / "bin/python"
