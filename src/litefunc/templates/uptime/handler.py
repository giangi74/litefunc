import time
import urllib.request

from litefunc import Failure, InvalidData

URL = "https://example.com"  # the site to check


def handler(event, context):
    url = event.param("url", default=URL)
    if not url.startswith(("http://", "https://")):  # urllib also opens files
        raise InvalidData("@@template.uptime.url@@")
    request = urllib.request.Request(url, headers={"User-Agent": "LiteFunc"})
    start = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            status = response.status
    except OSError as e:  # also when the site answers with an error, from 400 on
        raise Failure(f"@@template.site.offline@@ ({url}): {e}", 502) from e
    ms = round((time.monotonic() - start) * 1000)
    context.log.info("%s: %s, %s ms", url, status, ms)
    return {"url": url, "status": status, "ms": ms}
