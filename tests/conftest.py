import textwrap

import pytest


@pytest.fixture
def dati(tmp_path):
    return tmp_path / "dati"


@pytest.fixture
def crea(dati):
    """Scrive la bozza di una funzione e restituisce la sua cartella."""

    def _crea(nome, codice="def handler(event, context):\n    return 1\n", yaml="", requisiti=""):
        bozza = dati / "funzioni" / nome / "bozza"
        bozza.mkdir(parents=True, exist_ok=True)
        (bozza / "handler.py").write_text(textwrap.dedent(codice), encoding="utf-8")
        (bozza / "funzione.yaml").write_text(yaml, encoding="utf-8")
        (bozza / "requisiti.txt").write_text(requisiti, encoding="utf-8")
        return bozza

    return _crea


@pytest.fixture(scope="session")
def ambienti(tmp_path_factory):
    """Condivisi tra i test: installare le librerie è la parte lenta."""
    return tmp_path_factory.mktemp("ambienti")
