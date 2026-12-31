"""Access tokens, in data/tokens.json: only the hash of a secret is stored. Nothing here knows about HTTP."""

import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import uuid
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from litefunc.deployments import list_deployments
from litefunc.functions import EngineError
from litefunc.i18n import t
from litefunc.projects import list_projects

TOKEN_HEADER = "x-litefunc-token"
ON_PROJECTS = ("call", "read", "deploy", "secrets", "write")
PERMISSIONS = (*ON_PROJECTS, "monitor")  # "monitor" is about LiteFunc as a whole: only on every project
ON_DEPLOYMENTS = ("call", "deploy")  # the only ones allowed on "shop/live"
EVERY = "*"
_DATE = "%Y-%m-%dT%H:%M:%SZ"
_SCOPE = r"\*|[^*/]+(/[^*/]+)?"


def _moment(text: str) -> datetime:
    return datetime.strptime(text, _DATE).replace(tzinfo=UTC)


@dataclass(frozen=True)
class Token:
    id: str
    name: str
    type: str  # "management" or "client"
    permissions: dict[str, list[str]]  # "*", "shop" or "shop/live" -> permissions
    created: str
    expires: str | None

    @property
    def expired(self) -> bool:
        return self.expires is not None and _moment(self.expires).timestamp() <= time.time()

    def allows(self, permission: str, project: str | None = None, deployment: str | None = None) -> bool:
        """Without a project: on all of them. Without a deployment: on the whole project."""
        if permission not in PERMISSIONS:
            return False
        if self.type == "management":
            return True
        if permission == "monitor" and project is not None:
            return False
        granted = set(self.permissions.get(EVERY, []))
        if project is not None:
            granted.update(self.permissions.get(project, []))
            if deployment is not None:
                granted.update(self.permissions.get(f"{project}/{deployment}", []))
        if permission in granted:
            return True
        # whoever can change or release the code of a project can also read it, and whoever reads all of them can monitor
        return permission in ("read", "monitor") and (
            bool(granted & {"read", "deploy", "secrets", "write"}) or project is not None and self.releases(project)
        )

    def releases(self, project: str) -> bool:
        """Whether it has deploy on the project or on at least one of its deployments."""
        return self.type == "management" or any(
            "deploy" in granted and (scope in (EVERY, project) or scope.startswith(f"{project}/")) for scope, granted in self.permissions.items()
        )


def _check_grants(name, type, permissions) -> None:
    """The rules that hold both for a new token and for one in the file. ValueError if one is broken."""
    if not (isinstance(name, str) and 1 <= len(name) <= 64 and name.isprintable() and name == name.strip()):
        raise ValueError(t("token.name"))
    if type not in ("management", "client"):
        raise ValueError(t("token.type", type=type))
    if type == "management":
        if permissions != {}:
            raise ValueError(t("token.management"))
        return
    if not isinstance(permissions, dict) or not permissions:
        raise ValueError(t("token.no_permissions"))
    for scope, granted in permissions.items():
        if not re.fullmatch(_SCOPE, scope):
            raise ValueError(t("token.scope", scope=scope))
        allowed = PERMISSIONS if scope == EVERY else ON_DEPLOYMENTS if "/" in scope else ON_PROJECTS
        if not isinstance(granted, list) or not granted or not all(p in allowed for p in granted):
            raise ValueError(t("token.permissions", scope=scope, allowed=", ".join(allowed)))


def _expiry(value) -> str | None:
    """A date alone lasts until the end of that day. Without a time zone, UTC."""
    if value is None:
        return None
    try:
        try:
            moment = datetime.combine(date.fromisoformat(value), datetime.max.time())
        except ValueError:
            moment = datetime.fromisoformat(value)
        moment = moment.replace(tzinfo=moment.tzinfo or UTC).astimezone(UTC).replace(microsecond=0)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(t("token.expiry", value=value)) from None
    if moment.timestamp() <= time.time():
        raise ValueError(t("token.expiry", value=value))
    return moment.strftime(_DATE)


def _stored(id: str, entry) -> tuple[Token, str]:
    """A token of the file and the hash of its secret. ValueError or TypeError if anything is wrong."""
    if not re.fullmatch(r"[0-9a-f]{8}", id) or not isinstance(entry, dict):
        raise ValueError
    entry = dict(entry)
    digest = entry.pop("hash", None)
    token = Token(id, **entry)  # TypeError if a field is missing or unknown
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError
    _check_grants(token.name, token.type, token.permissions)
    _moment(token.created)
    if token.expires is not None:
        _moment(token.expires)
    return token, digest


def _digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


class Tokens:
    def __init__(self, data: Path):
        self.data = data
        self.file = data / "tokens.json"

    def create(self, name: str, type: str, permissions: dict, expires: str | None) -> tuple[Token, str]:
        """The token and its secret, which is not stored anywhere."""
        try:
            _check_grants(name, type, permissions)
            self._check_places(permissions)
            expires = _expiry(expires)
        except ValueError as e:
            raise EngineError(422, str(e)) from None
        secret = f"lf_{secrets.token_urlsafe(32)}"
        with self._changing() as entries:
            id = secrets.token_hex(4)
            while id in entries:
                id = secrets.token_hex(4)
            token = Token(id, name, type, permissions, datetime.now(UTC).strftime(_DATE), expires)
            entries[id] = token, _digest(secret)
        return token, secret

    def revoke(self, id: str) -> Token:
        """The token, which from now on is no longer in the file."""
        with self._changing() as entries:
            if id not in entries:
                raise EngineError(404, t("token.not_found", id=id))
            token, _ = entries.pop(id)
        return token

    def check(self, secret: str) -> Token:
        digest = _digest(secret)
        for token, stored in self._read().values():
            if hmac.compare_digest(digest, stored):
                if token.expired:
                    raise EngineError(401, t("token.expired", name=token.name))
                return token
        raise EngineError(401, t("token.invalid"))

    def _check_places(self, permissions: dict) -> None:
        for scope in permissions:
            if scope == EVERY:
                continue
            project, slash, deployment = scope.partition("/")
            if project not in list_projects(self.data):
                raise ValueError(t("project.not_found", name=project))
            if slash and deployment not in (d["name"] for d in list_deployments(self.data, project)):
                raise ValueError(t("deployment.not_found", name=deployment))

    def _read(self) -> dict[str, tuple[Token, str]]:
        """Read again every time: a token revoked by another process stops working at once."""
        try:
            content = json.loads(self.file.read_text(encoding="utf-8"))
            if not isinstance(content, dict):
                raise ValueError
            return {id: _stored(id, entry) for id, entry in content.items()}
        except FileNotFoundError:
            return {}
        except OSError as e:  # its message would show the path on the disk
            raise EngineError(500, t("token.unreadable", reason=e.strerror)) from None
        except (ValueError, TypeError, RecursionError):  # their messages could show some of the content
            raise EngineError(500, t("token.unreadable", reason=t("token.damaged"))) from None

    @contextmanager
    def _changing(self):
        """The tokens of the file, written back at the end. One writer at a time, also among processes."""
        temporary = self.data / f"tokens.tmp-{uuid.uuid4().hex}"
        try:
            self.data.mkdir(parents=True, exist_ok=True)
            with open(self.data / "tokens.lock", "a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                entries = self._read()
                yield entries
                content = {}
                for id, (token, digest) in entries.items():
                    content[id] = asdict(token) | {"hash": digest}
                    del content[id]["id"]
                with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
                    json.dump(content, f, indent=2, ensure_ascii=False)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(temporary, self.file)
        except OSError as e:
            raise EngineError(500, t("service.disk", reason=e.strerror)) from None
        finally:
            with suppress(OSError):  # it must not hide the error that is on its way out
                temporary.unlink()

    # the last one: after it, "list" in the annotations of this class would mean this method
    def list(self) -> list[Token]:
        """The latest first."""
        return sorted((token for token, _ in reversed(self._read().values())), key=lambda token: token.created, reverse=True)
