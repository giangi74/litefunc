import json
import urllib.request

from litefunc import Failure

URL = "https://pypi.org/pypi/pip/json"


def handler(event, context):
    try:
        with urllib.request.urlopen(URL, timeout=10) as response:
            data = json.load(response)
    except OSError as e:
        raise Failure(f"@@template.site.offline@@: {e}", 502) from e
    return {"version": data["info"]["version"]}
