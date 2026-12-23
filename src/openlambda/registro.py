"""Registro delle chiamate: esito, durata e log, mai il contenuto di richieste e risposte."""

import sqlite3
import sys
import time
from pathlib import Path

from openlambda.esecutore import Esito


class Registro:
    def __init__(self, file: Path, giorni: int = 30):
        self.giorni = giorni
        file.parent.mkdir(parents=True, exist_ok=True)
        # journal predefinito: WAL non è affidabile sulle cartelle condivise di Docker
        self.db = sqlite3.connect(file, check_same_thread=False, autocommit=True)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS chiamate (
                id TEXT PRIMARY KEY, funzione TEXT, versione TEXT, inizio REAL,
                durata_ms INTEGER, stato INTEGER, errore TEXT, log TEXT
            );
            CREATE INDEX IF NOT EXISTS chiamate_inizio ON chiamate (inizio);
        """)

    def aggiungi(self, id: str, funzione: str, versione: str, inizio: float, esito: Esito) -> None:
        try:
            self.db.execute(
                "INSERT INTO chiamate VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (id, funzione, versione, inizio, esito.durata_ms, esito.stato, esito.errore, esito.log),
            )
            self.db.execute("DELETE FROM chiamate WHERE inizio < ?", (time.time() - self.giorni * 86400,))
        except sqlite3.Error as e:  # la funzione è già stata eseguita: chi chiama deve avere la risposta
            print(f"registro non aggiornato per la chiamata {id}: {e}", file=sys.stderr)

    def ultime(self, funzione: str | None = None, quante: int = 100) -> list[dict]:
        righe = self.db.execute(
            "SELECT * FROM chiamate WHERE ? IS NULL OR funzione = ? ORDER BY inizio DESC LIMIT ?",
            (funzione, funzione, quante),
        )
        return [dict(r) for r in righe]
