"""What a function can import: from litefunc import Response, InvalidData.

Runs in the function's environment: standard library only.
"""

import json
import re
from dataclasses import dataclass
from email.message import Message
from pathlib import Path


def fill(text: str, /, **values) -> str:
    """Replaces the {placeholders} of a message. One pass, so the values are never interpreted."""
    return re.sub(r"\{(\w+)\}", lambda m: str(values.get(m[1], m[0])), text)


class InvalidData(Exception):
    """The function rejects the data it received: the caller gets a 422."""


@dataclass
class Response:
    body: object = None
    type: str | None = None
    status: int = 200
    headers: dict[str, str] | None = None


@dataclass
class File:
    path: str
    name: str
    type: str | None


class Event:
    def __init__(self, request: dict, body: Path):
        self.method = request["method"]
        self.path = request["path"]
        self.params = request["params"]
        self.headers = request["headers"]
        self.files = {
            field: [File(**f) for f in value] if isinstance(value, list) else File(**value)
            for field, value in request["files"].items()
        }
        self._body = body
        self._messages = request["messages"]

    @property
    def body(self) -> bytes:
        return self._body.read_bytes()

    @property
    def text(self) -> str:
        content_type = Message()
        content_type["content-type"] = self.headers.get("content-type", "")
        charset = content_type.get_content_charset("utf-8")
        try:
            return self.body.decode(charset)
        except (UnicodeDecodeError, LookupError) as e:
            raise InvalidData(fill(self._messages["adapter.not_text"], charset=charset, reason=e)) from e

    def json(self):
        try:
            return json.loads(self.body)
        except ValueError as e:  # includes JSONDecodeError and UnicodeDecodeError
            raise InvalidData(fill(self._messages["adapter.not_json"], reason=e)) from e


@dataclass
class Context:
    folder: Path
    env: dict[str, str]
    log: object
    call: str  # the same in every attempt
    function: str
    version: str  # or "draft"
    deployment: str | None  # nothing for a trial from the page of a function or a chain
    test: bool
    attempt: int  # from 1
    schedule: int | None  # which of the times of the function started it, from 1
