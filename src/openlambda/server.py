"""Servizio HTTP: controlla la richiesta, la passa alla funzione e restituisce il risultato."""

import re
import shutil
import tempfile
import time
import traceback
import uuid
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from starlette.applications import Starlette
from starlette.datastructures import Headers, UploadFile
from starlette.exceptions import HTTPException
from starlette.formparsers import MultiPartException
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from openlambda.esecutore import Esecutore, Esito, Richiesta
from openlambda.funzioni import ErroreMotore, leggi_ambiente, leggi_impostazioni, versione_attiva
from openlambda.registro import Registro

HOST_LOCALI = {"localhost", "127.0.0.1", "::1"}
# le gestisce il server: ripeterle produrrebbe una risposta HTTP non valida
IGNORATE = {"content-length", "transfer-encoding", "connection"}


def richiesta_esterna(intestazioni: Headers) -> bool:
    """Vero se la richiesta parte da un'altra pagina web o usa un nome diverso da quelli locali.

    Il controllo su Host ferma il DNS rebinding: un sito il cui nome viene fatto puntare a 127.0.0.1.
    """
    host = intestazioni.get("host", "")
    try:
        if urlsplit(f"//{host}").hostname not in HOST_LOCALI:
            return True
    except ValueError:
        return True
    if intestazioni.get("origin", f"http://{host}") != f"http://{host}":
        return True
    return intestazioni.get("sec-fetch-site", "none") not in ("none", "same-origin")


def aggiungi(valori: dict, chiave: str, valore) -> None:
    """Un solo valore resta semplice, più valori con la stessa chiave diventano una lista."""
    if chiave not in valori:
        valori[chiave] = valore
    elif isinstance(valori[chiave], list):
        valori[chiave].append(valore)
    else:
        valori[chiave] = [valori[chiave], valore]


async def salva_corpo(request: Request, file: Path, massimo_mb: int) -> None:
    massimo = massimo_mb * 1024 * 1024
    troppo = ErroreMotore(413, f"la richiesta supera {massimo_mb} MB")
    if int(request.headers.get("content-length", 0)) > massimo:
        raise troppo
    ricevuti = 0
    with file.open("wb") as f:
        async for blocco in request.stream():
            ricevuti += len(blocco)
            if ricevuti > massimo:
                raise troppo
            f.write(blocco)


async def leggi_modulo(request: Request, scambio: Path, parametri: dict, massimo_mb: int) -> dict:
    """Aggiunge i campi del modulo ai parametri e restituisce i file, salvati su disco."""
    tipo = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    file = {}
    if tipo == "application/x-www-form-urlencoded":
        testo = (scambio / "corpo").read_bytes().decode(errors="replace")
        for chiave, valore in parse_qsl(testo, keep_blank_values=True):
            aggiungi(parametri, chiave, valore)
    elif tipo == "multipart/form-data":
        with (scambio / "corpo").open("rb") as corpo:

            async def receive():
                blocco = corpo.read(64 * 1024)
                return {"type": "http.request", "body": blocco, "more_body": bool(blocco)}

            try:
                async with Request(request.scope, receive).form(max_part_size=massimo_mb * 1024 * 1024) as modulo:
                    (scambio / "file").mkdir()
                    for numero, (chiave, valore) in enumerate(modulo.multi_items()):
                        if not isinstance(valore, UploadFile):
                            aggiungi(parametri, chiave, valore)
                            continue
                        # il nome originale arriva da fuori: non deve mai diventare un percorso
                        percorso = scambio / "file" / str(numero)
                        with percorso.open("wb") as f:
                            shutil.copyfileobj(valore.file, f)
                        aggiungi(
                            file, chiave, {"percorso": str(percorso), "nome": valore.filename, "tipo": valore.content_type}
                        )
            except (HTTPException, MultiPartException) as e:
                raise ErroreMotore(400, f"modulo malformato: {getattr(e, 'detail', e)}") from e
    return file


def rispondi(esito: Esito) -> Response:
    """ValueError se la funzione ha indicato un'intestazione che HTTP non ammette."""
    intestazioni = {"content-type": esito.tipo} if esito.tipo else {}
    intestazioni |= {k.lower(): v.strip(" \t") for k, v in esito.intestazioni.items() if k.lower() not in IGNORATE}
    for nome, valore in intestazioni.items():
        if not re.fullmatch(r"[a-z0-9!#$%&'*+.^_`|~-]+", nome) or not re.fullmatch(r"[\t\x20-\x7e\xa0-\xff]*", valore):
            raise ValueError(f"intestazione della risposta non valida: {nome}")
    corpo = b"" if esito.stato in (204, 304) else esito.corpo
    return Response(corpo, esito.stato, intestazioni)


class Motore:
    def __init__(self, dati: Path, ambienti: Path, contemporanee: int, attesa: int):
        self.dati = dati.resolve()
        self.esecutore = Esecutore(ambienti, contemporanee)
        self.registro = Registro(dati / "registro.db")
        self.posti = contemporanee + attesa

    async def __call__(self, scope, receive, send):
        """Qualunque errore esce nello stesso formato JSON."""
        request = Request(scope, receive)
        id = uuid.uuid4().hex
        nome, barra, resto = scope["path"].removeprefix("/").partition("/")
        note = {"x-chiamata": id}  # intestazioni aggiunte a ogni risposta, anche di errore
        try:
            risposta = await self.chiama(request, id, nome, barra + resto, note)
        except ErroreMotore as e:
            risposta = self.errore(e.codice, e.messaggio, nome, id)
        except ClientDisconnect:
            return
        except Exception:
            traceback.print_exc()
            risposta = self.errore(500, "errore interno del motore: i dettagli sono nel suo log", nome, id)
        risposta.headers.update(note)
        await risposta(scope, receive, send)

    @staticmethod
    def errore(codice: int, messaggio: str, funzione: str, id: str) -> Response:
        contenuto = {"codice": codice, "messaggio": messaggio, "funzione": funzione, "chiamata": id}
        return JSONResponse({"errore": contenuto}, codice)

    async def chiama(self, request: Request, id: str, nome: str, percorso: str, note: dict) -> Response:
        if richiesta_esterna(request.headers):
            raise ErroreMotore(403, "richiesta rifiutata: parte da un'altra pagina web")
        versione, cartella = versione_attiva(self.dati, nome)
        note["x-versione"] = versione
        try:
            imp = leggi_impostazioni(cartella)
            env = leggi_ambiente(self.dati / "funzioni" / nome / "ambiente.env")
        except ValueError as e:
            raise ErroreMotore(500, str(e)) from e
        if request.method not in imp.metodi:
            note["allow"] = ", ".join(imp.metodi)
            raise ErroreMotore(405, f"metodo {request.method} non ammesso, usare {note['allow']}")
        if self.posti <= 0:
            raise ErroreMotore(503, "troppe chiamate in attesa, riprovare tra poco")

        self.posti -= 1
        try:
            with tempfile.TemporaryDirectory(prefix="openlambda-", ignore_cleanup_errors=True) as temporanea:
                scambio = Path(temporanea).resolve()
                await salva_corpo(request, scambio / "corpo", imp.richiesta_max)
                parametri = {}
                for chiave, valore in request.query_params.multi_items():
                    aggiungi(parametri, chiave, valore)
                file = await leggi_modulo(request, scambio, parametri, imp.richiesta_max)
                intestazioni = {k: ", ".join(request.headers.getlist(k)) for k in request.headers}
                richiesta = Richiesta(request.method, percorso, parametri, intestazioni, file)

                inizio = time.time()
                try:
                    esito = await self.esecutore.esegui(cartella, imp, env, richiesta, scambio)
                except ErroreMotore as e:  # per esempio una libreria che non si installa
                    esito = Esito(e.codice, None, {}, b"", e.messaggio, "", 0)
        finally:
            self.posti += 1

        if esito.errore is None:
            try:
                risposta = rispondi(esito)
            except ValueError as e:
                esito.stato, esito.errore = 500, str(e)
        self.registro.aggiungi(id, nome, versione, inizio, esito)
        if esito.errore is not None:
            raise ErroreMotore(esito.stato, esito.errore)
        return risposta


async def salute(request: Request) -> Response:
    return JSONResponse({"ok": True})


def crea_app(dati: Path, ambienti: Path, contemporanee: int = 4, attesa: int = 20) -> Starlette:
    motore = Motore(dati, ambienti, contemporanee, attesa)
    return Starlette(routes=[Route("/salute", salute), Route("/{percorso:path}", motore)])
