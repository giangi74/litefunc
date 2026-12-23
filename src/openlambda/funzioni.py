"""Funzioni su disco: nomi, impostazioni, variabili d'ambiente e versioni."""

import math
import os
import re
import shutil
import uuid
from dataclasses import dataclass, fields
from pathlib import Path

import yaml

RISERVATI = {"api", "catene", "console", "salute"}
LINGUAGGI = {"python"}


class ErroreMotore(Exception):
    def __init__(self, codice: int, messaggio: str):
        super().__init__(messaggio)
        self.codice = codice
        self.messaggio = messaggio


@dataclass(frozen=True)
class Impostazioni:
    linguaggio: str = "python"
    timeout: float = 30  # secondi
    memoria: int = 512  # MB
    richiesta_max: int = 20  # MB
    metodi: tuple[str, ...] = ("GET", "POST")

    def __post_init__(self):
        if not isinstance(self.linguaggio, str) or self.linguaggio not in LINGUAGGI:
            raise ValueError(f"linguaggio non disponibile: {self.linguaggio}")
        for nome, tipi in (("timeout", (int, float)), ("memoria", int), ("richiesta_max", int)):
            valore = getattr(self, nome)
            # bool è un int per Python: "timeout: true" varrebbe 1 secondo
            valido = isinstance(valore, tipi) and not isinstance(valore, bool)
            if not (valido and math.isfinite(valore) and valore > 0):
                raise ValueError(f"{nome} deve essere un numero maggiore di zero, non {valore!r}")
        if not self.metodi or not all(isinstance(m, str) for m in self.metodi):
            raise ValueError("metodi deve essere un elenco, per esempio [GET, POST]")


def leggi_impostazioni(cartella: Path) -> Impostazioni:
    file = cartella / "funzione.yaml"
    try:
        dati = yaml.safe_load(file.read_text(encoding="utf-8")) if file.exists() else None
    except yaml.YAMLError as e:
        raise ValueError(f"funzione.yaml non è YAML valido: {e}") from e
    dati = {} if dati is None else dati
    if not isinstance(dati, dict):
        raise ValueError("funzione.yaml deve contenere righe del tipo «chiave: valore»")
    sconosciute = [str(k) for k in dati if k not in {c.name for c in fields(Impostazioni)}]
    if sconosciute:
        raise ValueError(f"impostazioni sconosciute in funzione.yaml: {', '.join(sconosciute)}")
    if "metodi" in dati:
        metodi = dati["metodi"] if isinstance(dati["metodi"], list) else []
        dati["metodi"] = tuple(m.upper() if isinstance(m, str) else m for m in metodi)
    return Impostazioni(**dati)


def leggi_ambiente(file: Path) -> dict[str, str]:
    if not file.exists():
        return {}
    env = {}
    for numero, riga in enumerate(file.read_text(encoding="utf-8").splitlines(), 1):
        riga = riga.strip()
        if not riga or riga.startswith("#"):
            continue
        chiave, uguale, valore = riga.partition("=")
        chiave, valore = chiave.strip(), valore.strip()
        if not uguale or not chiave:
            # il contenuto della riga può essere un segreto: si indica solo il numero
            raise ValueError(f"{file.name}, riga {numero}: serve la forma NOME=valore")
        if len(valore) >= 2 and valore[0] == valore[-1] and valore[0] in "\"'":
            valore = valore[1:-1]
        env[chiave] = valore
    return env


def cartella_funzione(dati: Path, nome: str) -> Path:
    cartella = dati / "funzioni" / nome
    valido = re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", nome) and nome not in RISERVATI
    if not valido or not cartella.is_dir():
        raise ErroreMotore(404, f"la funzione «{nome}» non esiste")
    return cartella


def versione_attiva(dati: Path, nome: str) -> tuple[str, Path]:
    cartella = cartella_funzione(dati, nome)
    try:
        versione = (cartella / "attiva").read_text().strip()
    except FileNotFoundError:
        raise ErroreMotore(404, f"la funzione «{nome}» non è mai stata pubblicata") from None
    return versione, cartella / "versioni" / versione


def pubblica(dati: Path, nome: str) -> str:
    cartella = cartella_funzione(dati, nome)
    bozza, versioni = cartella / "bozza", cartella / "versioni"
    leggi_impostazioni(bozza)
    if not (bozza / "handler.py").is_file():
        raise ValueError(f"manca {nome}/bozza/handler.py")

    versioni.mkdir(exist_ok=True)
    copia = versioni / f".tmp-{uuid.uuid4().hex}"
    try:
        shutil.copytree(bozza, copia, ignore=shutil.ignore_patterns("__pycache__", ".venv"))
        for file in copia.rglob("*"):
            if file.is_file():
                file.chmod(file.stat().st_mode & ~0o222)
        ultima = max((int(c.name) for c in versioni.iterdir() if c.name.isdigit()), default=0)
        numero = f"{ultima + 1:04d}"
        copia.rename(versioni / numero)
    finally:
        shutil.rmtree(copia, ignore_errors=True)

    provvisorio = cartella / f".attiva-{uuid.uuid4().hex}"
    provvisorio.write_text(numero)
    os.replace(provvisorio, cartella / "attiva")
    return numero
