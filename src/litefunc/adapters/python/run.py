"""Runs a function's handler(event, context): run.py <exchange> <folder>.

Runs in the function's environment: standard library only.
"""

import json
import logging
import os
import resource
import sys
import traceback
from datetime import date, datetime
from pathlib import Path

from litefunc import Context, Event, Failure, InvalidData, Response, Stop, fill

del sys.modules["resource"]  # a function may have a module with this name


def _date_text(value: object) -> str:
    """For what JSON does not know: a date becomes ISO text, the rest is the usual error."""
    return value.isoformat() if isinstance(value, date) else json.JSONEncoder().default(value)


def convert(value, messages: dict[str, str]) -> tuple[dict, bytes]:
    r = value if isinstance(value, Response) else Response(value, status=204 if value is None else 200)
    if type(r.status) is not int or not 200 <= r.status <= 599:
        raise ValueError(fill(messages["adapter.status"], value=repr(r.status)))
    if not isinstance(r.type, str | None):
        raise TypeError(fill(messages["adapter.type"], value=repr(r.type)))
    if r.body is None:
        content_type, body = None, b""
    elif isinstance(r.body, str):
        content_type, body = "text/plain; charset=utf-8", r.body.encode()
    elif isinstance(r.body, (bytes, bytearray)):
        content_type, body = "application/octet-stream", bytes(r.body)
    else:
        try:
            content_type, body = "application/json", json.dumps(r.body, ensure_ascii=False, allow_nan=False, default=_date_text).encode()
        except (TypeError, ValueError) as e:
            raise TypeError(fill(messages["adapter.result"], reason=e)) from e
    if isinstance(r.body, str) and r.type and r.type.startswith("text/") and "charset" not in r.type:
        r.type += "; charset=utf-8"
    headers = {str(k): str(v) for k, v in (r.headers or {}).items()}
    return {"status": r.status, "type": r.type or content_type, "headers": headers, "stop": isinstance(r, Stop)}, body


def describe(e: BaseException, folder: Path, messages: dict[str, str]) -> str:
    message = f"{type(e).__name__}: {e}"
    if isinstance(e, SyntaxError) and e.filename:
        places = [(e.filename, e.lineno)]
        message = f"{type(e).__name__}: {e.msg}"
    else:
        places = [(f.filename, f.lineno) for f in traceback.extract_tb(e.__traceback__)]
    for file, line in reversed(places):
        if Path(file).is_relative_to(folder):
            return fill(messages["adapter.place"], message=message, file=Path(file).relative_to(folder), line=line)
    return message


def refusal(e: BaseException, folder: Path, messages: dict[str, str]) -> tuple[int, str, bool]:
    """The status and the message for an error, and whether the function wrote that message for its caller."""
    if isinstance(e, InvalidData):
        return 422, str(e), True
    if isinstance(e, Failure):
        if isinstance(e.status, int) and 400 <= e.status <= 599:  # HTTPStatus.NOT_FOUND is an int too
            return int(e.status), str(e), True
        return 500, fill(messages["adapter.failure"], value=repr(e.status)), False
    return 500, describe(e, folder, messages), False


def usage() -> dict[str, int]:
    """CPU time and memory peak, in bytes, of this process and of the children it waited for."""
    unit = 1 if sys.platform == "darwin" else 1024
    try:
        # not ru_maxrss: on Linux it starts from the peak of the service, which started this process
        lines = Path("/proc/self/status").read_text().splitlines()
        peak = next(int(line.split()[1]) for line in lines if line.startswith("VmHWM:"))
    except (OSError, StopIteration):
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # the peak of the largest process, not the sum, like the limit
    peak = max(peak, resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)
    return {"cpu_ms": round(sum(os.times()[:4]) * 1000), "memory": peak * unit}


def main() -> None:
    exchange, folder = Path(sys.argv[1]), Path(sys.argv[2])
    logging.basicConfig(stream=sys.stderr, format="%(levelname)s %(message)s")
    log = logging.getLogger("function")
    log.setLevel(logging.INFO)
    sys.path.insert(0, str(folder))
    messages = {}
    try:
        request = json.loads((exchange / "request.json").read_bytes())
        messages = request["messages"]
        import handler

        if not callable(getattr(handler, "handler", None)):
            raise AttributeError(messages["adapter.no_handler"])
        info = request["context"]
        if timezone := info.pop("timezone"):
            from zoneinfo import ZoneInfo  # here: it takes some milliseconds, and most calls do not need it

            info |= {key: datetime.fromtimestamp(info[key], ZoneInfo(timezone)) for key in ("due", "previous")}
        context = Context(folder, request["env"], log, **info)
        for value in request["files"].values():
            for file in value if isinstance(value, list) else [value]:
                file["path"] = str(exchange / file["path"])
        result, body = convert(handler.handler(Event(request, exchange / "body"), context), messages)
        (exchange / "result").write_bytes(body)
        (exchange / "result.json").write_text(json.dumps(result), encoding="utf-8")
    except BaseException as e:  # sys.exit() must become a readable error too
        traceback.print_exc()
        status, message, chosen = refusal(e, folder, messages)
        (exchange / "error.json").write_text(json.dumps({"status": status, "message": message, "chosen": chosen}), encoding="utf-8")


if __name__ == "__main__":  # multiprocessing may import this file again in child processes
    try:
        main()
        logging.shutdown()
        sys.stdout.flush()
        sys.stderr.flush()
        (Path(sys.argv[1]) / "usage.json").write_text(json.dumps(usage()))
    finally:
        # a normal exit would wait for running threads and children, with the response already available
        os._exit(0)
