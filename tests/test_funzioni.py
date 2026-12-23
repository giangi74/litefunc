import pytest

from openlambda.funzioni import (
    ErroreMotore,
    Impostazioni,
    cartella_funzione,
    leggi_ambiente,
    leggi_impostazioni,
    pubblica,
    versione_attiva,
)


def test_valori_iniziali(crea):
    assert leggi_impostazioni(crea("f")) == Impostazioni("python", 30, 512, 20, ("GET", "POST"))


def test_impostazioni_senza_file(crea):
    bozza = crea("f")
    (bozza / "funzione.yaml").unlink()
    assert leggi_impostazioni(bozza) == Impostazioni()


def test_impostazioni_lette(crea):
    bozza = crea("f", yaml="timeout: 1.5\nmemoria: 64\nrichiesta_max: 1\nmetodi: [put]\n")
    assert leggi_impostazioni(bozza) == Impostazioni("python", 1.5, 64, 1, ("PUT",))


def test_chiave_sconosciuta(crea):
    with pytest.raises(ValueError, match="timout"):
        leggi_impostazioni(crea("f", yaml="timout: 5"))


@pytest.mark.parametrize(
    "yaml",
    [
        "timeout: 0",
        "timeout: true",
        "timeout: .nan",
        "timeout: .inf",
        "memoria: x",
        "memoria: 1.5",
        "richiesta_max: -1",
        "linguaggio: cobol",
        "linguaggio: [python]",
        "metodi: []",
        "metodi: GET",
        "metodi: [1]",
        "- a",
        "a: [",
    ],
)
def test_valori_errati(crea, yaml):
    with pytest.raises(ValueError):
        leggi_impostazioni(crea("f", yaml=yaml))


@pytest.mark.parametrize("nome", ["../x", "A b", "", "a\n", "api", "catene", "console", "salute", "manca"])
def test_nomi_rifiutati(dati, nome):
    with pytest.raises(ErroreMotore) as e:
        cartella_funzione(dati, nome)
    assert e.value.codice == 404


def test_mai_pubblicata(crea, dati):
    crea("f")
    with pytest.raises(ErroreMotore) as e:
        versione_attiva(dati, "f")
    assert e.value.codice == 404


def test_pubblica_numera(crea, dati):
    crea("f")
    assert [pubblica(dati, "f"), pubblica(dati, "f")] == ["0001", "0002"]
    assert versione_attiva(dati, "f") == ("0002", dati / "funzioni/f/versioni/0002")


def test_numera_dopo_la_piu_alta_anche_se_non_attiva(crea, dati):
    crea("f")
    pubblica(dati, "f"), pubblica(dati, "f")
    (dati / "funzioni/f/attiva").write_text("0001")
    assert pubblica(dati, "f") == "0003"


def test_versione_non_segue_la_bozza(crea, dati):
    bozza = crea("f", "ORIGINALE = 1")
    (bozza / "regole").mkdir()
    (bozza / "regole/a.txt").write_text("a")
    (bozza / "__pycache__").mkdir()
    pubblica(dati, "f")
    (bozza / "handler.py").write_text("cambiato")
    versione = dati / "funzioni/f/versioni/0001"
    assert (versione / "handler.py").read_text() == "ORIGINALE = 1"
    assert (versione / "handler.py").stat().st_mode & 0o777 == 0o444
    assert (versione / "regole/a.txt").read_text() == "a"
    assert not (versione / "__pycache__").exists()


def test_bozza_rotta_non_tocca_la_versione(crea, dati):
    bozza = crea("f")
    pubblica(dati, "f")
    (bozza / "handler.py").unlink()
    with pytest.raises(ValueError, match="handler.py"):
        pubblica(dati, "f")
    assert versione_attiva(dati, "f")[0] == "0001"
    assert [c.name for c in (dati / "funzioni/f/versioni").iterdir()] == ["0001"]


def test_ambiente_env(tmp_path):
    file = tmp_path / "ambiente.env"
    assert leggi_ambiente(file) == {}
    file.write_text('A=1\n# nota\n\nB="due parole"\nC=x=y\n D = \'è\' \n', encoding="utf-8")
    assert leggi_ambiente(file) == {"A": "1", "B": "due parole", "C": "x=y", "D": "è"}


def test_ambiente_env_riga_errata(tmp_path):
    file = tmp_path / "ambiente.env"
    file.write_text("A=1\nsegreto\n")
    with pytest.raises(ValueError, match="riga 2") as e:
        leggi_ambiente(file)
    assert "segreto" not in str(e.value)
