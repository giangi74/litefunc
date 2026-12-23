import argparse
import asyncio
import os
from pathlib import Path


def main(argomenti: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="openlambda", description="Piattaforma locale di funzioni")
    comandi = parser.add_subparsers(dest="comando", required=True, metavar="{avvia,pubblica}")
    comandi.add_parser("avvia", help="avvia il servizio sulla porta 8080")
    comandi.add_parser("pubblica", help="pubblica la bozza di una funzione").add_argument("nome")
    scelta = parser.parse_args(argomenti)

    dati = Path(os.environ.get("OPENLAMBDA_DATI", "dati"))
    ambienti = Path(os.environ.get("OPENLAMBDA_AMBIENTI", dati / ".ambienti"))

    if scelta.comando == "avvia":
        import uvicorn

        from openlambda.server import crea_app

        host = os.environ.get("OPENLAMBDA_HOST", "127.0.0.1")
        # access_log scriverebbe i parametri delle chiamate; esiti e durate sono già nel registro
        uvicorn.run(crea_app(dati, ambienti), host=host, port=8080, access_log=False)
        return

    from openlambda.ambienti import prepara
    from openlambda.funzioni import ErroreMotore, cartella_funzione, pubblica

    try:
        asyncio.run(prepara(ambienti, cartella_funzione(dati, scelta.nome) / "bozza"))
        print(scelta.nome, pubblica(dati, scelta.nome))
    except (ErroreMotore, ValueError) as e:
        raise SystemExit(f"{scelta.nome} non pubblicata: {e}") from None
