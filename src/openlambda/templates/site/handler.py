import json
import urllib.request

from openlambda import Response

URL = "https://pypi.org/pypi/pip/json"


def handler(event, context):
    try:
        with urllib.request.urlopen(URL, timeout=10) as response:
            data = json.load(response)
    except OSError as e:
        return Response({"error": f"@@template.site.offline@@: {e}"}, status=502)
    return {"version": data["info"]["version"]}
