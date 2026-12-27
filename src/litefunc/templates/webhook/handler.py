import hashlib
import hmac

from litefunc import Failure


def handler(event, context):
    secret = context.env.get("WEBHOOK_SECRET")
    if not secret:  # with an empty one, anybody could sign
        raise Failure("@@template.webhook.secret@@", 500)
    # the signature is of the bytes as they arrived, not of the JSON
    expected = "sha256=" + hmac.new(secret.encode(), event.body, hashlib.sha256).hexdigest()
    received = event.headers.get("x-hub-signature-256", "")
    if not hmac.compare_digest(received.encode(), expected.encode()):
        raise Failure("@@template.webhook.signature@@", 401)

    data = event.json()  # on GitHub, choose the content type application/json
    context.log.info("@@template.webhook.log@@", event.headers.get("x-github-event"))
    # from here on, do what you need with data
    return {"received": True}
