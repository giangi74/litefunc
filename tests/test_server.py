import asyncio
import sqlite3
import tempfile
import time

import httpx2
import pytest
from starlette.testclient import TestClient

from openlambda.esecutore import Esito
from openlambda.funzioni import pubblica
from openlambda.registro import Registro
from openlambda.server import crea_app

BASE = "http://localhost:8080"
SOMMA = "def handler(event, context):\n    d = event.json()\n    return d['a'] + d['b']\n"
ECO = """
def handler(event, context):
    return {"metodo": event.metodo, "percorso": event.percorso, "parametri": event.parametri,
            "file": {k: [f.nome, f.percorso, open(f.percorso).read()] for k, f in event.file.items()}}
"""


@pytest.fixture
def servi(crea, dati):
    """Crea e pubblica una funzione."""

    def _servi(nome, codice, yaml=""):
        crea(nome, codice, yaml)
        pubblica(dati, nome)

    return _servi


@pytest.fixture
def client(dati, ambienti, tmp_path, monkeypatch):
    scambi = tmp_path / "scambi"
    scambi.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scambi))
    with TestClient(crea_app(dati, ambienti), base_url=BASE) as c:
        c.scambi = scambi
        yield c


def errore(risposta, codice):
    """Controlla la forma dell'errore e ne restituisce il contenuto."""
    assert risposta.status_code == codice, risposta.text
    contenuto = risposta.json()["errore"]
    assert contenuto["codice"] == codice and contenuto["messaggio"]
    assert contenuto["chiamata"] == risposta.headers["x-chiamata"]
    assert set(contenuto) == {"codice", "messaggio", "funzione", "chiamata"}
    return contenuto


def test_salute(client):
    r = client.get("/salute")
    assert (r.status_code, r.json()) == (200, {"ok": True})


def test_somma_e_registro(client, servi, dati):
    servi("somma", SOMMA)
    r = client.post("/somma", json={"a": 2, "b": 3})
    assert (r.status_code, r.text, r.headers["x-versione"]) == (200, "5", "0001")
    riga = Registro(dati / "registro.db").ultime()[0]
    assert (riga["id"], riga["funzione"], riga["versione"], riga["stato"], riga["errore"]) == (
        r.headers["x-chiamata"], "somma", "0001", 200, None,
    )  # fmt: skip


def test_nuova_versione_vale_subito(client, servi):
    servi("f", "def handler(event, context): return 1")
    assert client.get("/f").text == "1"
    servi("f", "def handler(event, context): return 2")
    r = client.get("/f")
    assert (r.text, r.headers["x-versione"]) == ("2", "0002")


@pytest.mark.parametrize("url, percorso", [("/f", ""), ("/f/", "/"), ("/f/a/b", "/a/b"), ("/f/citt%C3%A0", "/città")])
def test_percorso(client, servi, url, percorso):
    servi("f", ECO)
    assert client.get(url).json()["percorso"] == percorso


def test_parametri(client, servi):
    servi("f", ECO)
    assert client.get("/f?nome=Nicol%C3%B2&vuoto=").json()["parametri"] == {"nome": "Nicolò", "vuoto": ""}
    assert client.get("/f?a=1&a=2&a=3").json()["parametri"] == {"a": ["1", "2", "3"]}
    assert client.post("/f?a=1", data={"a": "2", "b": "è"}).json()["parametri"] == {"a": ["1", "2"], "b": "è"}


def test_json_inviato_da_curl_senza_tipo(client, servi):
    servi("somma", SOMMA)
    r = client.post("/somma", content=b'{"a": 2, "b": 3}', headers={"content-type": "application/x-www-form-urlencoded"})
    assert r.text == "5"


def test_modulo_con_file(client, servi):
    servi("f", ECO)
    r = client.post("/f", data={"campo": "x" * 2_000_000}, files={"doc": ("../../x", b"contenuto")}).json()
    nome, percorso, contenuto = r["file"]["doc"]
    assert (nome, contenuto, len(r["parametri"]["campo"])) == ("../../x", "contenuto", 2_000_000)
    assert percorso.startswith(str(client.scambi.resolve())) and ".." not in percorso


def test_modulo_malformato(client, servi):
    servi("f", ECO)
    errore(client.post("/f", content=b"x", headers={"content-type": "multipart/form-data"}), 400)
    errore(client.post("/f", content=b"x", headers={"content-type": "multipart/form-data; boundary=a"}), 400)


def test_inesistenti(client, crea):
    crea("mai-pubblicata")
    for url in ("/", "/manca", "/mai-pubblicata", "/api", "/catene/x", "/console", "/..%2Fx"):
        errore(client.get(url), 404)


def test_metodo_non_ammesso(client, servi):
    servi("f", ECO)
    r = client.delete("/f")
    assert errore(r, 405)["funzione"] == "f"
    assert (r.headers["allow"], r.headers["x-versione"]) == ("GET, POST", "0001")


def test_metodi_scelti_dalla_funzione(client, servi):
    servi("f", ECO, "metodi: [PATCH]")
    assert client.patch("/f").json()["metodo"] == "PATCH"
    errore(client.get("/f"), 405)


def test_richiesta_troppo_grande(client, servi):
    servi("f", ECO, "richiesta_max: 1")
    errore(client.post("/f", content=b"x" * (2 << 20)), 413)
    # un generatore parte senza Content-Length
    errore(client.post("/f", content=(b"x" * 10_240 for _ in range(200))), 413)
    assert client.post("/f", content=b"x" * (1 << 20)).status_code == 200


def test_errori_della_funzione(client, servi, dati):
    servi("f", "def handler(event, context):\n    print('indizio')\n    return 1 / 0\n")
    e = errore(client.get("/f"), 500)
    assert e["messaggio"] == "ZeroDivisionError: division by zero (handler.py, riga 3)" and e["funzione"] == "f"
    riga = Registro(dati / "registro.db").ultime("f")[0]
    assert (riga["id"], riga["stato"], riga["errore"]) == (e["chiamata"], 500, e["messaggio"])
    assert "indizio" in riga["log"]
    servi("g", SOMMA)
    errore(client.post("/g", content=b"{"), 422)


def test_ambiente_env(client, servi, dati):
    servi("f", "def handler(event, context): return context.env['CHIAVE']")
    file = dati / "funzioni/f/ambiente.env"
    file.write_text("CHIAVE=valore")
    assert client.get("/f").text == "valore"
    file.write_text("rotto")
    assert "ambiente.env, riga 1" in errore(client.get("/f"), 500)["messaggio"]


def test_risposta_e_intestazioni(client, servi):
    servi("f", """
        from openlambda import Risposta
        def handler(event, context):
            return Risposta("<a/>", "application/xml", 201, {"X-Prova": "1", "Content-Length": "99"})
    """)
    r = client.get("/f")
    assert (r.status_code, r.text, r.headers["content-type"], r.headers["x-prova"]) == (201, "<a/>", "application/xml", "1")
    assert r.headers["content-length"] == "4"


def test_content_type_nelle_intestazioni_non_si_duplica(client, servi):
    servi("f", """
        from openlambda import Risposta
        def handler(event, context): return Risposta("a", intestazioni={"Content-Type": "text/csv"})
    """)
    assert client.get("/f").headers.get_list("content-type") == ["text/csv"]


@pytest.mark.parametrize("valore", ["a\\r\\nX-Altro: b", "€"])
def test_intestazione_non_valida(client, servi, valore):
    servi("f", f"""
        from openlambda import Risposta
        def handler(event, context): return Risposta("a", intestazioni={{"X-A": "{valore}"}})
    """)
    assert "X-A".lower() in errore(client.get("/f"), 500)["messaggio"].lower()


def test_spazi_attorno_a_una_intestazione(client, servi):
    # un server vero chiuderebbe la connessione senza rispondere
    servi("f", """
        from openlambda import Risposta
        def handler(event, context): return Risposta("a", intestazioni={"X-A": " b "})
    """)
    assert client.get("/f").headers.raw.count((b"x-a", b"b")) == 1


def test_204_senza_corpo(client, servi):
    servi("f", "from openlambda import Risposta\ndef handler(event, context): return Risposta('x', stato=204)")
    r = client.get("/f")
    assert (r.status_code, r.content) == (204, b"")


@pytest.mark.parametrize(
    "intestazioni, stato",
    [
        ({}, 200),
        ({"origin": BASE}, 200),
        ({"sec-fetch-site": "same-origin"}, 200),
        ({"sec-fetch-site": "none"}, 200),
        ({"host": "127.0.0.1:8080"}, 200),
        ({"host": "[::1]:8080"}, 200),
        ({"origin": "http://altro.it"}, 403),
        ({"origin": "null"}, 403),
        ({"origin": "http://localhost:3000"}, 403),
        ({"sec-fetch-site": "cross-site"}, 403),
        ({"sec-fetch-site": "same-site"}, 403),
        ({"host": "altro.it"}, 403),
        ({"host": "localhost.altro.it:8080"}, 403),
        ({"host": "["}, 403),
    ],
)
def test_siti_esterni(client, servi, intestazioni, stato):
    servi("f", "def handler(event, context): return 1")
    r = client.get("/f", headers=intestazioni)
    assert r.status_code == stato
    if stato == 403:
        errore(r, 403)


def test_contenuti_fuori_dal_registro_e_cartelle_cancellate(client, servi, dati):
    servi("ok", "def handler(event, context): return event.testo")
    servi("rotta", "def handler(event, context): raise ValueError('no')")
    servi("lenta", "import time\ndef handler(event, context): time.sleep(60)", "timeout: 1")
    stati = [client.post(f"/{f}?q=segretissimo", content="segretissimo").status_code for f in ("ok", "rotta", "lenta")]
    assert stati == [200, 500, 504]
    assert list(client.scambi.iterdir()) == []
    assert len(Registro(dati / "registro.db").ultime()) == 3
    assert b"segretissimo" not in (dati / "registro.db").read_bytes()


def insieme(app, *percorsi):
    """Chiamate contemporanee: restituisce stati e ordine di arrivo."""

    async def tutte():
        arrivi = []
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url=BASE) as c:

            async def una(p):
                r = await c.get(p)
                arrivi.append((p, r.status_code))

            await asyncio.gather(*(una(p) for p in percorsi))
        return arrivi

    return asyncio.run(tutte())


def test_troppe_chiamate(servi, dati, ambienti):
    servi("f", "import time\ndef handler(event, context): time.sleep(0.5)", "")
    app = crea_app(dati, ambienti, contemporanee=1, attesa=1)
    assert sorted(s for _, s in insieme(app, "/f", "/f", "/f")) == [204, 204, 503]
    assert insieme(app, "/f") == [("/f", 204)]  # i posti tornano liberi


def test_una_bloccata_non_ferma_le_altre(servi, dati, ambienti):
    servi("bloccata", "def handler(event, context):\n    while True: pass", "timeout: 1")
    servi("f", "def handler(event, context): return 1")
    assert insieme(crea_app(dati, ambienti), "/bloccata", "/f") == [("/f", 200), ("/bloccata", 504)]


def test_registro_conserva_trenta_giorni(tmp_path):
    registro = Registro(tmp_path / "r.db")
    esito = Esito(200, None, {}, b"", None, "log", 5)
    registro.aggiungi("vecchia", "f", "0001", time.time() - 31 * 86400, esito)
    registro.aggiungi("nuova", "f", "0001", time.time(), esito)
    registro.aggiungi("altra", "g", "0001", time.time() + 1, esito)
    assert [r["id"] for r in registro.ultime()] == ["altra", "nuova"]
    assert [r["id"] for r in registro.ultime("f")] == ["nuova"]
    assert len(registro.ultime(quante=1)) == 1


def test_registro_guasto_non_cambia_la_risposta(client, servi, dati, capsys):
    servi("f", "def handler(event, context): return 1")
    with sqlite3.connect(dati / "registro.db") as db:
        db.execute("DROP TABLE chiamate")
    assert client.get("/f").text == "1"
    assert "registro" in capsys.readouterr().err
