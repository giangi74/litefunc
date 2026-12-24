import urllib.request
from html.parser import HTMLParser
from http.client import HTTPException
from urllib.parse import quote, urlsplit

from openlambda import InvalidData, Response


class TitleParser(HTMLParser):
    inside, text = False, ""

    def handle_starttag(self, tag, attrs):
        self.inside = tag == "title" and not self.text

    def handle_endtag(self, tag):
        self.inside = False

    def handle_data(self, data):
        if self.inside:
            self.text += data


def encode_url(url):
    """Encodes accents and spaces, which an HTTP address does not allow, leaving the rest alone."""
    parts = urlsplit(url)
    parts.port  # ValueError if the port is not a number
    if not parts.hostname or " " in parts.netloc:
        raise ValueError("missing or wrong site name")
    safe = "%/:=&?~+!$,;'@()*[]"
    return parts._replace(
        netloc=parts.netloc.encode("idna").decode(),
        path=quote(parts.path, safe=safe),
        query=quote(parts.query, safe=safe),
        fragment="",
    ).geturl()


def handler(event, context):
    url = event.params.get("url")
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise InvalidData("the parameter “url” is required, with an http or https address")
    try:
        url = encode_url(url)
    except ValueError as e:
        raise InvalidData(f"invalid address: {e}") from e
    try:
        with urllib.request.urlopen(url, timeout=10) as page:
            html = page.read().decode(page.headers.get_content_charset("utf-8"), errors="replace")
    except (OSError, HTTPException) as e:
        return Response({"error": f"the site does not answer: {e}"}, status=502)
    parser = TitleParser()
    parser.feed(html)
    return {"title": parser.text.strip()}
