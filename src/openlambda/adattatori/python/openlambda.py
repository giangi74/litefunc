"""Ciò che una funzione può importare: from openlambda import Risposta, DatiNonValidi.

Gira nell'ambiente della funzione: usa solo la libreria standard.
"""

import json
from dataclasses import dataclass
from email.message import Message
from pathlib import Path


class DatiNonValidi(Exception):
    """La funzione rifiuta i dati ricevuti: chi chiama riceve un 422."""


@dataclass
class Risposta:
    corpo: object = None
    tipo: str | None = None
    stato: int = 200
    intestazioni: dict[str, str] | None = None


@dataclass
class File:
    percorso: str
    nome: str
    tipo: str | None


class Event:
    def __init__(self, richiesta: dict, corpo: Path):
        self.metodo = richiesta["metodo"]
        self.percorso = richiesta["percorso"]
        self.parametri = richiesta["parametri"]
        self.intestazioni = richiesta["intestazioni"]
        self.file = {
            campo: [File(**f) for f in valore] if isinstance(valore, list) else File(**valore)
            for campo, valore in richiesta["file"].items()
        }
        self._corpo = corpo

    @property
    def corpo(self) -> bytes:
        return self._corpo.read_bytes()

    @property
    def testo(self) -> str:
        tipo = Message()
        tipo["content-type"] = self.intestazioni.get("content-type", "")
        codifica = tipo.get_content_charset("utf-8")
        try:
            return self.corpo.decode(codifica)
        except (UnicodeDecodeError, LookupError) as e:
            raise DatiNonValidi(f"il corpo non è testo {codifica}: {e}") from e

    def json(self):
        try:
            return json.loads(self.corpo)
        except ValueError as e:  # comprende JSONDecodeError e UnicodeDecodeError
            raise DatiNonValidi(f"il corpo non è JSON valido: {e}") from e


@dataclass
class Context:
    cartella: Path
    env: dict[str, str]
    log: object
