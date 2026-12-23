import urllib.request
from html.parser import HTMLParser
from http.client import HTTPException
from urllib.parse import quote, urlsplit

from openlambda import DatiNonValidi, Risposta


class Titolo(HTMLParser):
    dentro, testo = False, ""

    def handle_starttag(self, tag, attrs):
        self.dentro = tag == "title" and not self.testo

    def handle_endtag(self, tag):
        self.dentro = False

    def handle_data(self, data):
        if self.dentro:
            self.testo += data


def codifica(url):
    """Converte accenti e spazi, che un indirizzo HTTP non ammette, senza toccare il resto."""
    parti = urlsplit(url)
    parti.port  # ValueError se la porta non è un numero
    if not parti.hostname or " " in parti.netloc:
        raise ValueError("nome del sito mancante o errato")
    lecite = "%/:=&?~+!$,;'@()*[]"
    return parti._replace(
        netloc=parti.netloc.encode("idna").decode(),
        path=quote(parti.path, safe=lecite),
        query=quote(parti.query, safe=lecite),
        fragment="",
    ).geturl()


def handler(event, context):
    url = event.parametri.get("url")
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise DatiNonValidi("serve il parametro «url» con un indirizzo http o https")
    try:
        url = codifica(url)
    except ValueError as e:
        raise DatiNonValidi(f"indirizzo non valido: {e}") from e
    try:
        with urllib.request.urlopen(url, timeout=10) as pagina:
            html = pagina.read().decode(pagina.headers.get_content_charset("utf-8"), errors="replace")
    except (OSError, HTTPException) as e:
        return Risposta({"errore": f"il sito non risponde: {e}"}, stato=502)
    titolo = Titolo()
    titolo.feed(html)
    return {"titolo": titolo.testo.strip()}
