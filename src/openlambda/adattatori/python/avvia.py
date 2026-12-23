"""Esegue handler(event, context) di una funzione: avvia.py <scambio> <cartella>.

Gira nell'ambiente della funzione: usa solo la libreria standard.
"""

import json
import logging
import os
import sys
import traceback
from pathlib import Path

from openlambda import Context, DatiNonValidi, Event, Risposta


def converti(valore) -> tuple[dict, bytes]:
    r = valore if isinstance(valore, Risposta) else Risposta(valore, stato=204 if valore is None else 200)
    if type(r.stato) is not int or not 200 <= r.stato <= 599:
        raise ValueError(f"stato della risposta non valido: {r.stato!r}")
    if not isinstance(r.tipo, str | None):
        raise TypeError(f"il tipo della risposta deve essere un testo, non {r.tipo!r}")
    if r.corpo is None:
        tipo, corpo = None, b""
    elif isinstance(r.corpo, str):
        tipo, corpo = "text/plain; charset=utf-8", r.corpo.encode()
    elif isinstance(r.corpo, (bytes, bytearray)):
        tipo, corpo = "application/octet-stream", bytes(r.corpo)
    else:
        try:
            tipo, corpo = "application/json", json.dumps(r.corpo, ensure_ascii=False, allow_nan=False).encode()
        except (TypeError, ValueError) as e:
            raise TypeError(f"il risultato non si può convertire in JSON: {e}") from e
    if isinstance(r.corpo, str) and r.tipo and r.tipo.startswith("text/") and "charset" not in r.tipo:
        r.tipo += "; charset=utf-8"
    intestazioni = {str(k): str(v) for k, v in (r.intestazioni or {}).items()}
    return {"stato": r.stato, "tipo": r.tipo or tipo, "intestazioni": intestazioni}, corpo


def descrivi(e: BaseException, cartella: Path) -> str:
    messaggio = f"{type(e).__name__}: {e}"
    if isinstance(e, SyntaxError) and e.filename:
        punti = [(e.filename, e.lineno)]
        messaggio = f"{type(e).__name__}: {e.msg}"
    else:
        punti = [(p.filename, p.lineno) for p in traceback.extract_tb(e.__traceback__)]
    for file, riga in reversed(punti):
        if Path(file).is_relative_to(cartella):
            return f"{messaggio} ({Path(file).relative_to(cartella)}, riga {riga})"
    return messaggio


def main() -> None:
    scambio, cartella = Path(sys.argv[1]), Path(sys.argv[2])
    logging.basicConfig(stream=sys.stderr, format="%(levelname)s %(message)s")
    log = logging.getLogger("funzione")
    log.setLevel(logging.INFO)
    sys.path.insert(0, str(cartella))
    try:
        richiesta = json.loads((scambio / "richiesta.json").read_bytes())
        import handler

        if not callable(getattr(handler, "handler", None)):
            raise AttributeError("handler.py non contiene la funzione handler(event, context)")
        context = Context(cartella, richiesta["env"], log)
        esito, corpo = converti(handler.handler(Event(richiesta, scambio / "corpo"), context))
        (scambio / "risultato").write_bytes(corpo)
        (scambio / "risultato.json").write_text(json.dumps(esito), encoding="utf-8")
    except BaseException as e:  # anche sys.exit() deve diventare un errore leggibile
        traceback.print_exc()
        rifiuto = isinstance(e, DatiNonValidi)
        errore = {"stato": 422 if rifiuto else 500, "messaggio": str(e) if rifiuto else descrivi(e, cartella)}
        (scambio / "errore.json").write_text(json.dumps(errore), encoding="utf-8")


if __name__ == "__main__":  # multiprocessing può importare di nuovo questo file nei processi figli
    try:
        main()
        logging.shutdown()
        sys.stdout.flush()
        sys.stderr.flush()
    finally:
        # l'uscita normale aspetterebbe thread e processi figli ancora attivi, a risposta già pronta
        os._exit(0)
