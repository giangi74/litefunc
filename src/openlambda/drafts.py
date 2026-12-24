"""Console operations: draft files, settings, comparison and restore.

Drafts can also be edited with another editor. That is why every file read comes with a
fingerprint, and whoever saves or deletes must state the one of the content they were seeing.
"""

import hashlib
import json
import os
import re
import shutil
import uuid
from dataclasses import asdict
from difflib import SequenceMatcher
from pathlib import Path

import yaml

from openlambda.functions import (
    EngineError,
    activate,
    draft_folder,
    function_folder,
    is_valid_name,
    parse_settings,
    read_settings,
    settings_from,
)
from openlambda.i18n import t

TEMPLATES = Path(__file__).parent / "templates"
EXCLUDED = {"__pycache__", ".venv", ".git"}
MAX_TEXT = 2 * 1024 * 1024


class Conflict(Exception):
    """The file on disk is no longer the one that was read. `current` is its content, None if it is gone."""

    def __init__(self, current: dict | None):
        super().__init__(t("draft.conflict"))
        self.current = current


def list_functions(data: Path) -> list[dict]:
    found = []
    for draft in sorted((data / "functions").glob("*/draft")):
        if is_valid_name(draft.parent.name):
            file = draft.parent / "active"
            try:
                tags = read_settings(draft).tags
            except (ValueError, OSError):  # the open function shows what is wrong
                tags = ()
            found.append({"name": draft.parent.name, "active": file.read_text().strip() if file.exists() else None, "tags": tags})
    return found


def translate(template: str) -> str:
    """Replaces the keys of a template, written between double at signs, with the texts of the current language."""
    return re.sub(r"@@([\w.]+)@@", lambda m: t(m[1]), template)


def create(data: Path, name: str, template: str) -> None:
    if not is_valid_name(name):
        raise EngineError(422, t("name.invalid"))
    if template not in {t.name for t in TEMPLATES.iterdir()}:
        raise EngineError(422, t("template.not_found", name=template))
    folder = data / "functions" / name
    try:
        folder.mkdir(parents=True)
    except FileExistsError:
        raise EngineError(409, t("function.exists", name=name)) from None
    shutil.copytree(TEMPLATES / template, folder / "draft", ignore=shutil.ignore_patterns(*EXCLUDED))
    handler = folder / "draft/handler.py"
    handler.write_text(translate(handler.read_text(encoding="utf-8")), encoding="utf-8")


def delete_function(data: Path, name: str) -> None:
    folder = function_folder(data, name)
    # moved aside first: if deleting stops halfway, no broken function is left in use
    aside = folder.with_name(f".tmp-{uuid.uuid4().hex}")
    folder.rename(aside)
    shutil.rmtree(aside)


def duplicate_function(data: Path, name: str, new: str) -> None:
    """Copies draft, tests and variables. Not the versions: the copy has never been published."""
    source = draft_folder(data, name).parent
    if not is_valid_name(new):
        raise EngineError(422, t("name.invalid"))
    target = source.with_name(new)
    if target.exists():
        raise EngineError(409, t("function.exists", name=new))
    copy = source.with_name(f".tmp-{uuid.uuid4().hex}")
    try:
        # links stay links: the copy must work like the original
        for part in ("draft", "tests"):
            if (source / part).is_dir():
                shutil.copytree(source / part, copy / part, symlinks=True, ignore=shutil.ignore_patterns(*EXCLUDED))
        if (source / "variables.env").exists():
            shutil.copy2(source / "variables.env", copy, follow_symlinks=False)
        copy.rename(target)
    finally:
        shutil.rmtree(copy, ignore_errors=True)


def _inside(base: Path, path: str) -> Path:
    if (
        "\0" in path
        or any(p in ("", ".", "..") or p in EXCLUDED for p in path.split("/"))
        or not (base / path).resolve().is_relative_to(base.resolve())  # symbolic links to the outside
    ):
        raise EngineError(422, t("path.forbidden", path=repr(path)))
    return base / path


def _fingerprint(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()[:16]


def _state(base: Path, path: str) -> dict | None:
    file = _inside(base, path)
    if not file.is_file():
        return None
    content = file.read_bytes()
    try:
        text = content.decode() if len(content) <= MAX_TEXT else None
    except UnicodeDecodeError:
        text = None
    return {"path": path, "text": text, "fingerprint": _fingerprint(content)}


def list_files(folder: Path) -> list[dict]:
    found = []
    for file in sorted(folder.rglob("*")):
        parts = file.relative_to(folder).parts
        if file.is_file() and not EXCLUDED.intersection(parts) and file.resolve().is_relative_to(folder.resolve()):
            found.append({"path": "/".join(parts), "fingerprint": _fingerprint(file.read_bytes())})
    return found


def read(base: Path, path: str) -> dict:
    state = _state(base, path)
    if state is None:
        raise EngineError(404, t("file.not_found", path=path))
    return state


def _check(base: Path, path: str, fingerprint: str | None) -> Path:
    current = _state(base, path)
    if (current["fingerprint"] if current else None) != fingerprint:
        raise Conflict(current)
    return base / path


def write(base: Path, path: str, text: str, fingerprint: str | None) -> dict:
    """`fingerprint` is the one of the file that was read; None if the file must not exist yet."""
    file = _check(base, path, fingerprint)
    file.parent.mkdir(parents=True, exist_ok=True)
    temporary = file.with_name(f".tmp-{uuid.uuid4().hex}")
    try:
        temporary.write_bytes(text.encode())
        if file.exists():
            shutil.copymode(file, temporary)
        os.replace(temporary, file)
    finally:
        temporary.unlink(missing_ok=True)
    return read(base, path)


def delete(base: Path, path: str, fingerprint: str | None) -> None:
    _check(base, path, fingerprint).unlink(missing_ok=True)


def update_settings(draft: Path, values: dict, fingerprint: str | None) -> dict:
    """Changes only the lines of function.yaml that need it, to keep the comments."""
    state = _state(draft, "function.yaml")
    text = (state and state["text"]) or ""
    try:
        current = parse_settings(text)
    except ValueError:
        text, current = None, settings_from({})
    wanted = settings_from(_plain(current) | values)

    new = text or ""
    for key, value in _plain(wanted).items():
        if value == _plain(current)[key]:
            continue
        if key == "tags":
            value = json.dumps(value, ensure_ascii=False)  # in quotes: YAML would read some words as numbers or booleans
        line = f"{key}: [{', '.join(value)}]" if isinstance(value, list) else f"{key}: {value}"
        new, replaced = re.subn(rf"(?m)^{key}\s*:[^#\n]*?(\s+#.*)?$", lambda m: line + (m[1] or ""), new)
        if not replaced:
            new += ("\n" if new and not new.endswith("\n") else "") + line + "\n"
    try:
        correct = text is not None and parse_settings(new) == wanted
    except ValueError:
        correct = False
    if not correct:  # unreadable, or for example a list written on several lines: rewrite everything
        new = yaml.safe_dump(_plain(wanted), sort_keys=False, allow_unicode=True)
    return write(draft, "function.yaml", new, fingerprint)


def _plain(settings) -> dict:
    return asdict(settings) | {"methods": list(settings.methods), "tags": list(settings.tags)}


def _hunks(before: str, after: str) -> list[list[tuple]]:
    """Groups of (tag, i1, i2, j1, j2), see difflib, with three equal lines around. Empty if only line endings change."""
    # the page splits the lines in the same way
    a, b = (re.split(r"\r\n|\r|\n", text) for text in (before, after))
    for lines in (a, b):
        if not lines[-1]:  # what follows the last line ending is not a line
            lines.pop()
    return list(SequenceMatcher(None, a, b).get_grouped_opcodes(3)) if a != b else []


def compare(before: Path, after: Path) -> list[dict]:
    """The files that differ. `hunks` is None if a file is not text."""
    a = {f["path"]: f["fingerprint"] for f in list_files(before)}
    b = {f["path"]: f["fingerprint"] for f in list_files(after)}
    differences = []
    for path in sorted(a | b):
        if a.get(path) == b.get(path):
            continue
        old = read(before, path)["text"] if path in a else ""
        new = read(after, path)["text"] if path in b else ""
        differences.append({
            "path": path,
            "state": "added" if path not in a else "removed" if path not in b else "changed",
            "before": old,
            "after": new,
            "hunks": None if old is None or new is None else _hunks(old, new),
        })  # fmt: skip
    return differences


def _version_folders(folder: Path) -> dict[str, Path]:
    return {v.name: v for v in (folder / "versions").glob("*") if v.name.isdigit()}


def list_versions(data: Path, name: str) -> list[dict]:
    folder = function_folder(data, name)
    active = (folder / "active").read_text().strip() if (folder / "active").exists() else None
    found = sorted(_version_folders(folder).items(), key=lambda v: int(v[0]), reverse=True)
    return [{"version": n, "date": f.stat().st_mtime, "active": n == active} for n, f in found]


def version_folder(data: Path, name: str, version: str) -> Path:
    found = _version_folders(function_folder(data, name)).get(version)
    if found is None:
        raise EngineError(404, t("version.not_found", version=version, name=name))
    return found


def restore(data: Path, name: str, version: str) -> None:
    version_folder(data, name, version)
    activate(function_folder(data, name), version)
