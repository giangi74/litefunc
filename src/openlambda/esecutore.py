"""Esegue una funzione in un processo separato, con tempo e memoria limitati.

Motore e funzione si parlano con file in una cartella di scambio, in un formato
che non dipende dal linguaggio: un nuovo linguaggio richiede solo un adattatore.
"""

import asyncio
import json
import os
import shutil
import signal
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from openlambda.ambienti import prepara
from openlambda.funzioni import Impostazioni

ADATTATORE = Path(__file__).parent / "adattatori/python/avvia.py"
LOG_MAX = 256 * 1024


@dataclass
class Richiesta:
    metodo: str
    percorso: str
    parametri: dict[str, str | list[str]]
    intestazioni: dict[str, str]
    file: dict[str, dict | list[dict]]


@dataclass
class Esito:
    stato: int
    tipo: str | None
    intestazioni: dict[str, str]
    corpo: bytes
    errore: str | None
    log: str
    durata_ms: int


class Esecutore:
    def __init__(self, ambienti: Path, contemporanee: int = 4):
        self.ambienti = ambienti
        self.posti = asyncio.Semaphore(contemporanee)

    async def esegui(
        self, cartella: Path, imp: Impostazioni, env: dict[str, str], richiesta: Richiesta, scambio: Path
    ) -> Esito:
        cartella, scambio = cartella.resolve(), scambio.resolve()
        python = await prepara(self.ambienti, cartella)
        (scambio / "richiesta.json").write_text(json.dumps(asdict(richiesta) | {"env": env}), encoding="utf-8")
        async with self.posti:
            inizio = time.monotonic()
            uscita = await self._avvia(python, cartella, imp, env, scambio)
            durata = round((time.monotonic() - inizio) * 1000)

        with (scambio / "log.txt").open("rb") as f:
            log = f.read(LOG_MAX).decode(errors="replace")
        if uscita is None:
            return Esito(504, None, {}, b"", f"tempo massimo superato ({imp.timeout:g} s)", log, durata)
        if (scambio / "errore.json").exists():
            errore = json.loads((scambio / "errore.json").read_bytes())
            # JSON può contenere mezzi caratteri (surrogati) che né SQLite né HTTP accettano
            messaggio = errore["messaggio"].encode(errors="replace").decode()
            return Esito(errore["stato"], None, {}, b"", messaggio, log, durata)
        if (scambio / "risultato.json").exists():
            risultato = json.loads((scambio / "risultato.json").read_bytes())
            corpo = (scambio / "risultato").read_bytes()
            return Esito(**risultato, corpo=corpo, errore=None, log=log, durata_ms=durata)
        errore = f"il processo è terminato senza un risultato (codice {uscita})"
        return Esito(500, None, {}, b"", errore, log, durata)

    async def _avvia(
        self, python: Path, cartella: Path, imp: Impostazioni, env: dict[str, str], scambio: Path
    ) -> int | None:
        """Restituisce il codice di uscita, o None se è scaduto il tempo."""
        comando = [str(python), str(ADATTATORE), str(scambio), str(cartella)]
        if shutil.which("prlimit"):  # solo Linux
            # --data e non --as: Saxon riserva molto più spazio di quanto ne usa e con --as non parte
            # shortcut: vale per ogni processo, non per la somma dei figli; per quella servono i cgroup
            comando = ["prlimit", f"--data={imp.memoria * 1024 * 1024}", *comando]
        temporanea = scambio / "tmp"  # a parte, così i file della funzione non toccano quelli di scambio
        temporanea.mkdir()
        ambiente = {
            "PATH": f"{python.parent}:{os.environ.get('PATH', os.defpath)}",
            "LANG": "C.UTF-8",
            "HOME": str(temporanea),
            "TMPDIR": str(temporanea),
            "PYTHONUNBUFFERED": "1",  # il log scritto prima di uno stop non va perso
            "PYTHONDONTWRITEBYTECODE": "1",
            # numpy riserva memoria per ogni thread e con molti processori supera il limite
            "OPENBLAS_NUM_THREADS": "1",
            "OMP_NUM_THREADS": "1",
        } | env
        # un file e non una pipe: un processo figlio rimasto attivo la terrebbe aperta
        with (scambio / "log.txt").open("wb") as log:
            processo = await asyncio.create_subprocess_exec(
                *comando,
                cwd=cartella,
                env=ambiente,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                start_new_session=True,
            )
        try:
            return await asyncio.wait_for(processo.wait(), imp.timeout)
        except TimeoutError:
            return None
        finally:
            try:
                os.killpg(processo.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):  # macOS: PermissionError se restano solo zombie
                pass
            await processo.wait()
