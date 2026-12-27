# Receives JSON, checks it and counts lines, words and characters.
# Try it, once it is in a deployment called "demo":
#   curl -H "X-LiteFunc-Token: $TOKEN" -d '{"text": "Light as a feather"}' localhost:8080/demo/text-stats
#   curl -H "X-LiteFunc-Token: $TOKEN" -d '{"text": "Light as a feather"}' "localhost:8080/demo/text-stats?format=csv"

from litefunc import InvalidData, Response


def handler(event, context):
    # If the body is not valid JSON, the caller already gets a 422 with the reason.
    data = event.json()

    # Never trust the input: InvalidData answers 422 with your message instead of a generic 500.
    if not isinstance(data, dict) or not isinstance(data.get("text"), str):
        raise InvalidData('a text is required, for example {"text": "Light as a feather"}')

    text = data["text"]
    stats = {"lines": len(text.splitlines()), "words": len(text.split()), "characters": len(text)}

    # Response lets you choose content type, status and headers.
    if event.params.get("format") == "csv":
        rows = [",".join(stats), ",".join(str(n) for n in stats.values())]
        return Response("\n".join(rows) + "\n", "text/csv")

    return stats
