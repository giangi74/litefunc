"""Un ambiente Python separato per ogni insieme di librerie."""

import asyncio
import hashlib
import shutil
import sys
import uuid
from pathlib import Path

from openlambda.funzioni import ErroreMotore


async def _uv(*argomenti: str) -> None:
    try:
        processo = await asyncio.create_subprocess_exec(
            "uv", *argomenti, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
        )
    except FileNotFoundError:
        raise ErroreMotore(500, "manca il programma uv, che installa le librerie delle funzioni") from None
    uscita, _ = await processo.communicate()
    if processo.returncode:
        raise ErroreMotore(500, f"librerie non installate:\n{uscita.decode(errors='replace').strip()}")


async def prepara(ambienti: Path, cartella: Path) -> Path:
    """Restituisce il Python con le librerie della funzione, creandolo se serve."""
    requisiti = cartella / "requisiti.txt"
    contenuto = requisiti.read_bytes() if requisiti.exists() else b""
    # shortcut: le versioni non fissate in requisiti.txt possono cambiare se si cancella
    # la cartella degli ambienti; se diventa un problema, salvarle alla pubblicazione
    impronta = hashlib.sha256(sys.version.encode() + b"\0" + contenuto).hexdigest()[:16]
    ambiente = ambienti.resolve() / impronta
    if not ambiente.exists():
        # si costruisce a parte e si rinomina: un ambiente visibile è sempre completo,
        # anche se il servizio e il comando «pubblica» lo preparano insieme
        copia = ambiente.with_name(f".tmp-{uuid.uuid4().hex}")
        try:
            await _uv("venv", "--quiet", "--relocatable", "--python", sys.executable, str(copia))
            if contenuto.strip():
                await _uv(
                    "pip", "install", "--quiet", "--compile-bytecode",
                    "--python", str(copia / "bin/python"), "-r", str(requisiti),
                )  # fmt: skip
            try:
                copia.rename(ambiente)
            except OSError:
                if not ambiente.exists():
                    raise
        finally:
            shutil.rmtree(copia, ignore_errors=True)
    return ambiente / "bin/python"
