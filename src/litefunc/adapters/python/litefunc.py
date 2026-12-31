"""What a function can import: Response, InvalidData, Failure, Stop and, to declare types, Event, Context, File.

Runs in the function's environment: standard library only.
"""

import json
import re
from dataclasses import dataclass
from datetime import date as _date  # with the underscore, a star import does not bring it
from datetime import datetime as _datetime
from email.message import Message
from math import isfinite as _isfinite
from pathlib import Path


def fill(text: str, /, **values) -> str:
    """Replaces the {placeholders} of a message. One pass, so the values are never interpreted."""
    return re.sub(r"\{(\w+)\}", lambda m: str(values.get(m[1], m[0])), text)


class InvalidData(Exception):
    """The function rejects the data it received: the caller gets a 422."""


class Failure(Exception):
    """The function cannot go on: the caller gets this message and this status. From 500 on, the call can be tried again."""

    status = 500  # a subclass can have its own

    def __init__(self, message, status: int | None = None):
        super().__init__(message)
        if status is not None:
            self.status = status


@dataclass
class Response:
    body: object = None
    type: str | None = None
    status: int = 200
    headers: dict[str, str] | None = None


class Stop(Response):
    """In a chain, the steps that follow do not run and this is the response of the chain. Elsewhere, a response like the others."""


@dataclass
class File:
    path: str
    name: str
    type: str | None


def _integer(text: str) -> int:
    if "_" in text:  # Python reads 12_3 as 123
        raise ValueError(text)
    return int(text)


def _number(text: str) -> float:
    if "_" in text or not _isfinite(value := float(text)):  # JSON has no way to write nan and infinity
        raise ValueError(text)
    return value


def _boolean(text: str) -> bool:
    return {"true": True, "false": False}[text.lower()]


def _day(text: str) -> _date:
    if str(day := _date.fromisoformat(text)) != text:  # it also reads 20261227 and 2026-W52-7
        raise ValueError(text)
    return day


_FROM_TEXT = {str: str, int: _integer, float: _number, bool: _boolean, _date: _day}
_IN_JSON = {str: str, int: int, float: (int, float), bool: bool, list: list, dict: dict}
_KINDS = {
    str: "adapter.kind_text",
    int: "adapter.kind_integer",
    float: "adapter.kind_number",
    bool: "adapter.kind_bool",
    _date: "adapter.kind_date",
    list: "adapter.kind_list",
    dict: "adapter.kind_object",
}
_REQUIRED = object()


def _all(values: dict, name: str) -> list:
    """A name that was sent once has a plain value, one that was repeated has a list."""
    value = values.get(name, [])
    return value if isinstance(value, list) else [value]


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

    def json(self, /, **fields: type):
        """The body converted from JSON. With fields, such as name=str, it must be an object that has them, each of its type."""
        for kind in fields.values():
            self._check_kind(kind, _IN_JSON)
        try:
            data = json.loads(self.body)
        except ValueError as e:  # includes JSONDecodeError and UnicodeDecodeError
            raise InvalidData(fill(self._messages["adapter.not_json"], reason=e)) from e
        if fields and not isinstance(data, dict):
            raise self._invalid("adapter.json_object")
        for name, kind in fields.items():
            if name not in data:
                raise self._invalid("adapter.json_missing", name=name)
            value = data[name]
            if isinstance(value, bool):  # an int, in Python
                valid = kind is bool
            else:  # Python also reads NaN and Infinity, which are not JSON
                valid = isinstance(value, _IN_JSON[kind]) and not (isinstance(value, float) and not _isfinite(value))
            if not valid:
                raise self._invalid("adapter.json_kind", name=name, kind=self._messages[_KINDS[kind]])
        return data

    def param(self, name: str, type: type = str, default=_REQUIRED):
        """The only value of a parameter, converted. An empty one counts as missing: a form sends it for a field left blank."""
        self._check_kind(type, _FROM_TEXT)
        values = [value for value in _all(self.params, name) if value]
        if len(values) > 1:
            raise self._invalid("adapter.param_repeated", name=name)
        if not values:
            if default is _REQUIRED:
                raise self._invalid("adapter.param_missing", name=name)
            return default
        try:
            return _FROM_TEXT[type](values[0])
        except (ValueError, KeyError):  # from None: the reason holds the value, which must not reach the log
            raise self._invalid("adapter.param_kind", name=name, kind=self._messages[_KINDS[type]]) from None

    def file(self, name: str) -> File:
        """The only file of a field. One without a name counts as missing: a form sends it when no file is chosen."""
        files = [file for file in _all(self.files, name) if file.name]
        if len(files) != 1:
            raise self._invalid("adapter.file_single" if files else "adapter.file_missing", name=name)
        return files[0]

    def _check_kind(self, kind: type, allowed: dict) -> None:
        if kind not in tuple(allowed):  # in a dict, [str] would fail as not hashable
            raise TypeError(fill(self._messages["adapter.kind_unknown"], value=repr(kind)))

    def _invalid(self, key: str, **values) -> InvalidData:
        return InvalidData(fill(self._messages[key], **values))


@dataclass
class Context:
    folder: Path
    env: dict[str, str]
    log: object
    call: str = ""  # the same in every attempt
    function: str = ""
    version: str = ""  # or "draft"
    deployment: str | None = None  # nothing for a trial from the page of a function or a chain
    test: bool = False
    attempt: int = 1
    schedule: int | None = None  # which of the times of the function started it, from 1
    due: _datetime | None = None  # the planned moment of the start, the same in every attempt. Nothing without a schedule
    previous: _datetime | None = None  # the planned start before that one: between the two is the period to work on
    last_attempt: bool = True  # after this one there are no others
