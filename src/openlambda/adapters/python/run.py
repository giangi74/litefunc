"""Runs a function's handler(event, context): run.py <exchange> <folder>.

Runs in the function's environment: standard library only.
"""

import json
import logging
import os
import sys
import traceback
from pathlib import Path

from openlambda import Context, Event, InvalidData, Response


def convert(value) -> tuple[dict, bytes]:
    r = value if isinstance(value, Response) else Response(value, status=204 if value is None else 200)
    if type(r.status) is not int or not 200 <= r.status <= 599:
        raise ValueError(f"stato della risposta non valido: {r.status!r}")
    if not isinstance(r.type, str | None):
        raise TypeError(f"il tipo della risposta deve essere un testo, non {r.type!r}")
    if r.body is None:
        content_type, body = None, b""
    elif isinstance(r.body, str):
        content_type, body = "text/plain; charset=utf-8", r.body.encode()
    elif isinstance(r.body, (bytes, bytearray)):
        content_type, body = "application/octet-stream", bytes(r.body)
    else:
        try:
            content_type, body = "application/json", json.dumps(r.body, ensure_ascii=False, allow_nan=False).encode()
        except (TypeError, ValueError) as e:
            raise TypeError(f"il risultato non si può convertire in JSON: {e}") from e
    if isinstance(r.body, str) and r.type and r.type.startswith("text/") and "charset" not in r.type:
        r.type += "; charset=utf-8"
    headers = {str(k): str(v) for k, v in (r.headers or {}).items()}
    return {"status": r.status, "type": r.type or content_type, "headers": headers}, body


def describe(e: BaseException, folder: Path) -> str:
    message = f"{type(e).__name__}: {e}"
    if isinstance(e, SyntaxError) and e.filename:
        places = [(e.filename, e.lineno)]
        message = f"{type(e).__name__}: {e.msg}"
    else:
        places = [(f.filename, f.lineno) for f in traceback.extract_tb(e.__traceback__)]
    for file, line in reversed(places):
        if Path(file).is_relative_to(folder):
            return f"{message} ({Path(file).relative_to(folder)}, riga {line})"
    return message


def main() -> None:
    exchange, folder = Path(sys.argv[1]), Path(sys.argv[2])
    logging.basicConfig(stream=sys.stderr, format="%(levelname)s %(message)s")
    log = logging.getLogger("function")
    log.setLevel(logging.INFO)
    sys.path.insert(0, str(folder))
    try:
        request = json.loads((exchange / "request.json").read_bytes())
        import handler

        if not callable(getattr(handler, "handler", None)):
            raise AttributeError("handler.py non contiene la funzione handler(event, context)")
        context = Context(folder, request["env"], log)
        result, body = convert(handler.handler(Event(request, exchange / "body"), context))
        (exchange / "result").write_bytes(body)
        (exchange / "result.json").write_text(json.dumps(result), encoding="utf-8")
    except BaseException as e:  # sys.exit() must become a readable error too
        traceback.print_exc()
        rejected = isinstance(e, InvalidData)
        error = {"status": 422 if rejected else 500, "message": str(e) if rejected else describe(e, folder)}
        (exchange / "error.json").write_text(json.dumps(error), encoding="utf-8")


if __name__ == "__main__":  # multiprocessing may import this file again in child processes
    try:
        main()
        logging.shutdown()
        sys.stdout.flush()
        sys.stderr.flush()
    finally:
        # a normal exit would wait for running threads and children, with the response already available
        os._exit(0)
