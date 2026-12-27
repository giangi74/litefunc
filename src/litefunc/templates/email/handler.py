import smtplib
import ssl
from email.message import EmailMessage

from litefunc import Failure, InvalidData


def handler(event, context):
    data = event.json(to=str, subject=str, text=str)
    message = EmailMessage()
    message["From"] = context.env["MAIL_FROM"]
    if any(len(f"{data[name]}.".splitlines()) > 1 for name in ("to", "subject")):  # a line break could add other headers
        raise InvalidData("@@template.email.headers@@")
    try:
        message["To"], message["Subject"] = data["to"], data["subject"]
    except ValueError as e:  # characters that cannot be sent
        raise InvalidData(f"@@template.email.unreadable@@: {e}") from e
    recipients = message["To"].addresses
    if not recipients or not all(r.username and r.domain for r in recipients):
        raise InvalidData("@@template.email.recipient@@")
    message.set_content(data["text"])

    host, port = context.env["SMTP_HOST"], int(context.env.get("SMTP_PORT") or 587)
    tls = ssl.create_default_context()
    try:
        # port 465 is encrypted from the start, the others after starttls
        with smtplib.SMTP_SSL(host, port, timeout=20, context=tls) if port == 465 else smtplib.SMTP(host, port, timeout=20) as server:
            if port != 465:
                server.starttls(context=tls)
            server.login(context.env["SMTP_USER"], context.env["SMTP_PASSWORD"])
            server.send_message(message)
    except OSError as e:  # the errors of smtplib are of this kind too
        raise Failure(f"@@template.email.refused@@: {e}", 502) from e
    context.log.info("@@template.email.log@@", data["to"])
    return {"sent": data["to"]}
