import urllib.request
from html.parser import HTMLParser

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


def handler(event, context):
    url = event.parametri.get("url")
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise DatiNonValidi("serve il parametro «url» con un indirizzo http o https")
    try:
        with urllib.request.urlopen(url, timeout=10) as pagina:
            html = pagina.read().decode(pagina.headers.get_content_charset("utf-8"), errors="replace")
    except OSError as e:
        return Risposta({"errore": f"il sito non risponde: {e}"}, stato=502)
    titolo = Titolo()
    titolo.feed(html)
    return {"titolo": titolo.testo.strip()}
