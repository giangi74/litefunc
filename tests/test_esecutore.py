import asyncio
import os
import shutil
import time

import pytest

from openlambda.ambienti import prepara
from openlambda.esecutore import Esecutore, Richiesta
from openlambda.funzioni import ErroreMotore, leggi_impostazioni


@pytest.fixture
def esegui(crea, ambienti, tmp_path):
    def _esegui(codice, corpo=b"", yaml="", requisiti="", env=None, **campi):
        cartella = crea("f", codice, yaml, requisiti)
        scambio = tmp_path / "scambio"
        shutil.rmtree(scambio, ignore_errors=True)
        scambio.mkdir()
        (scambio / "corpo").write_bytes(corpo)
        richiesta = Richiesta(**{"metodo": "POST", "percorso": "", "parametri": {}, "intestazioni": {}, "file": {}} | campi)
        return asyncio.run(
            Esecutore(ambienti).esegui(cartella, leggi_impostazioni(cartella), env or {}, richiesta, scambio)
        )

    return _esegui


def test_dizionario_diventa_json(esegui):
    e = esegui("def handler(event, context): return {'città': 'Forlì'}")
    assert (e.stato, e.tipo, e.corpo) == (200, "application/json", '{"città": "Forlì"}'.encode())
    assert e.errore is None and e.durata_ms >= 0


@pytest.mark.parametrize(
    "valore, stato, tipo, corpo",
    [
        ("'ciao è'", 200, "text/plain; charset=utf-8", "ciao è".encode()),
        ("b'\\x00\\xff'", 200, "application/octet-stream", b"\x00\xff"),
        ("5", 200, "application/json", b"5"),
        ("[]", 200, "application/json", b"[]"),
        ("None", 204, None, b""),
    ],
)
def test_risultati(esegui, valore, stato, tipo, corpo):
    e = esegui(f"def handler(event, context): return {valore}")
    assert (e.stato, e.tipo, e.corpo) == (stato, tipo, corpo)


def test_risposta_decide_ogni_dettaglio(esegui):
    e = esegui("""
        from openlambda import Risposta
        def handler(event, context):
            return Risposta("<a/>", "application/xml", 201, {"X-Prova": "1"})
    """)
    assert (e.stato, e.tipo, e.intestazioni, e.corpo) == (201, "application/xml", {"X-Prova": "1"}, b"<a/>")


def test_risposta_con_valori_predefiniti(esegui):
    e = esegui("""
        from openlambda import Risposta
        def handler(event, context): return Risposta({"a": 1}, stato=404)
    """)
    assert (e.stato, e.tipo, e.corpo) == (404, "application/json", b'{"a": 1}')


def test_testo_con_tipo_dichiara_la_codifica(esegui):
    e = esegui("""
        from openlambda import Risposta
        def handler(event, context): return Risposta("è", "text/html")
    """)
    assert e.tipo == "text/html; charset=utf-8"


def test_byte_con_tipo_restano_come_dichiarati(esegui):
    e = esegui("""
        from openlambda import Risposta
        def handler(event, context): return Risposta(b"x", "text/html")
    """)
    assert e.tipo == "text/html"


@pytest.mark.parametrize("stato", ["'200'", "99", "1000", "True"])
def test_risposta_con_stato_errato(esegui, stato):
    e = esegui(f"""
        from openlambda import Risposta
        def handler(event, context): return Risposta("x", stato={stato})
    """)
    assert e.stato == 500 and "stato" in e.errore


def test_event(esegui, tmp_path):
    allegato = tmp_path / "allegato"
    allegato.write_bytes(b"dati")
    corpo = '{"a": "è"}'.encode() + b"\r\n"
    e = esegui(
        """
        def handler(event, context):
            f = event.file["doc"]
            return [event.metodo, event.percorso, event.parametri, event.intestazioni["x-a"],
                    list(event.corpo), event.testo, event.json(),
                    f.nome, f.tipo, open(f.percorso, "rb").read().decode(), [x.nome for x in event.file["due"]]]
        """,
        corpo,
        metodo="PUT",
        percorso="/a/b",
        parametri={"p": ["1", "2"]},
        intestazioni={"x-a": "v"},
        file={
            "doc": {"percorso": str(allegato), "nome": "d.txt", "tipo": "text/plain"},
            "due": [{"percorso": str(allegato), "nome": n, "tipo": None} for n in "xy"],
        },
    )
    import json

    assert e.errore is None, e.log
    assert json.loads(e.corpo) == [
        "PUT", "/a/b", {"p": ["1", "2"]}, "v", list(corpo), corpo.decode(), {"a": "è"},
        "d.txt", "text/plain", "dati", ["x", "y"],
    ]  # fmt: skip


def test_testo_usa_la_codifica_dichiarata(esegui):
    e = esegui(
        "def handler(event, context): return event.testo",
        "è".encode("latin-1"),
        intestazioni={"content-type": "text/plain; charset=ISO-8859-1"},
    )
    assert e.corpo.decode() == "è"


def test_context(esegui):
    e = esegui(
        """
        import os
        def handler(event, context):
            context.log.info("nota è")
            print("stampa")
            return [str(context.cartella) == os.getcwd(), context.env["A"], os.environ["A"], context.env.get("PATH")]
        """,
        env={"A": "1"},
    )
    assert e.corpo == b'[true, "1", "1", null]'
    assert "nota è" in e.log and "stampa" in e.log


def test_moduli_accanto_a_handler(esegui, crea):
    (crea("f") / "aiuto.py").write_text("V = 7")
    assert esegui("import aiuto\ndef handler(event, context): return aiuto.V").corpo == b"7"


def test_ambiente_del_motore_non_visibile(esegui, monkeypatch):
    monkeypatch.setenv("SEGRETO_MOTORE", "x")
    e = esegui("import os\ndef handler(event, context): return 'SEGRETO_MOTORE' in os.environ")
    assert e.corpo == b"false"


def test_librerie_del_motore_non_visibili(esegui):
    e = esegui("import starlette\ndef handler(event, context): return 1")
    assert e.stato == 500 and "ModuleNotFoundError" in e.errore


def test_errore_con_riga(esegui):
    e = esegui("def handler(event, context):\n    raise ValueError('no')\n")
    assert (e.stato, e.errore) == (500, "ValueError: no (handler.py, riga 2)")
    assert "Traceback" in e.log


def test_errore_dentro_una_libreria_cita_la_riga_della_funzione(esegui):
    e = esegui("import json\ndef handler(event, context):\n    return json.loads('{')\n")
    assert e.errore.endswith("(handler.py, riga 3)")


def test_errore_di_sintassi(esegui):
    e = esegui("def handler(event, context):\n    return (\n")
    assert e.stato == 500 and "SyntaxError" in e.errore and "handler.py, riga 2" in e.errore


def test_senza_handler(esegui):
    e = esegui("x = 1")
    assert e.stato == 500 and "handler" in e.errore


def test_sys_exit_e_un_errore(esegui):
    e = esegui("import sys\ndef handler(event, context): sys.exit(0)")
    assert e.stato == 500 and "SystemExit" in e.errore


def test_dati_non_validi(esegui):
    e = esegui("""
        from openlambda import DatiNonValidi
        def handler(event, context): raise DatiNonValidi("manca a")
    """)
    assert (e.stato, e.errore) == (422, "manca a")


@pytest.mark.parametrize("lettura, corpo", [("json()", b"{"), ("json()", b"\xff"), ("testo", b"\xff")])
def test_corpo_illeggibile(esegui, lettura, corpo):
    assert esegui(f"def handler(event, context): return event.{lettura}", corpo).stato == 422


@pytest.mark.parametrize("valore", ["object()", "float('nan')", "{1, 2}"])
def test_risultato_non_json(esegui, valore):
    e = esegui(f"def handler(event, context): return {valore}")
    assert e.stato == 500 and "JSON" in e.errore


def test_timeout(esegui):
    inizio = time.monotonic()
    e = esegui(
        "import time\ndef handler(event, context):\n    print('prima')\n    time.sleep(60)", yaml="timeout: 1"
    )
    assert time.monotonic() - inizio < 5
    assert e.stato == 504 and "1 s" in e.errore and "prima" in e.log


def test_uscita_senza_risultato(esegui):
    e = esegui("import os\ndef handler(event, context): os._exit(3)")
    assert e.stato == 500 and "3" in e.errore


def test_figlio_rimasto_attivo(esegui):
    inizio = time.monotonic()
    e = esegui("""
        import subprocess
        def handler(event, context): return subprocess.Popen(["sleep", "60"]).pid
    """)
    assert e.stato == 200 and time.monotonic() - inizio < 5
    pid = int(e.corpo)
    for _ in range(50):  # l'eliminazione è asincrona
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    pytest.fail("il processo figlio è ancora attivo")


@pytest.mark.parametrize(
    "avvio",
    [
        "threading.Thread(target=time.sleep, args=(60,)).start()",
        "multiprocessing.get_context('fork').Process(target=time.sleep, args=(60,)).start()",
        "multiprocessing.get_context('spawn').Process(target=time.sleep, args=(60,)).start()",
    ],
)
def test_lavoro_rimasto_in_sospeso_non_trattiene_la_risposta(esegui, avvio):
    e = esegui(
        f"""
        import multiprocessing, threading, time
        def handler(event, context):
            {avvio}
            print("ultima riga", end="")
            return 1
        """,
        yaml="timeout: 5",
    )
    assert (e.stato, e.corpo) == (200, b"1"), e.errore
    assert e.durata_ms < 4000 and "ultima riga" in e.log


def test_multiprocessing_spawn_non_riesegue_la_funzione(esegui):
    e = esegui("""
        import multiprocessing
        from concurrent.futures import ProcessPoolExecutor
        def handler(event, context):
            print("eseguita")
            with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as p:
                return p.submit(abs, -7).result()
    """)
    assert e.corpo == b"7", e.log
    assert e.log.count("eseguita") == 1


def test_file_temporanei_non_si_confondono_con_lo_scambio(esegui):
    e = esegui("""
        import os, tempfile
        def handler(event, context):
            for cartella in (tempfile.gettempdir(), os.path.expanduser("~")):
                for nome in ("errore.json", "risultato", "corpo", "log.txt"):
                    with open(os.path.join(cartella, nome), "w") as f:
                        f.write("mio")
            return event.testo
    """, b"originale")
    assert (e.stato, e.corpo) == (200, b"originale"), e.errore


def test_messaggio_con_caratteri_non_codificabili(esegui):
    e = esegui("""
        from openlambda import DatiNonValidi
        def handler(event, context): raise DatiNonValidi("nome " + event.json())
    """, b'"\\ud83d"')
    assert (e.stato, e.errore) == (422, "nome ?")


def test_risposta_con_tipo_errato(esegui):
    e = esegui("""
        from openlambda import Risposta
        def handler(event, context): return Risposta(b"x", 200)
    """)
    assert e.stato == 500 and "tipo" in e.errore


def test_log_enorme_viene_tagliato(esegui):
    e = esegui("def handler(event, context): print('x' * 2_000_000); return 1")
    assert e.corpo == b"1" and len(e.log) < 300_000


def test_librerie_separate(crea, ambienti):
    async def versioni():
        uno = crea("uno", requisiti="six==1.16.0")
        due = crea("due", requisiti="six==1.17.0")
        return await asyncio.gather(prepara(ambienti, uno), prepara(ambienti, due), prepara(ambienti, uno))

    uno, due, ancora = asyncio.run(versioni())
    assert uno == ancora != due
    assert list(uno.parent.parent.glob("lib/python*/site-packages/six-1.16.0*"))
    assert list(due.parent.parent.glob("lib/python*/site-packages/six-1.17.0*"))


def test_requisito_inesistente(crea, ambienti):
    bozza = crea("f", requisiti="six==0.0.0.1")
    for _ in range(2):  # il secondo tentativo non deve trovare un ambiente a metà
        with pytest.raises(ErroreMotore, match="six") as e:
            asyncio.run(prepara(ambienti, bozza))
        assert e.value.codice == 500


@pytest.mark.skipif(not shutil.which("prlimit"), reason="il limite di memoria esiste solo su Linux")
def test_memoria(esegui):
    e = esegui("def handler(event, context): return len(bytearray(300 << 20))", yaml="memoria: 128")
    assert e.stato == 500 and "MemoryError" in e.errore
