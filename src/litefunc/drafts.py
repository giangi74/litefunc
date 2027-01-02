"""Console operations: draft files, settings, versions and comparison.

Drafts can also be edited with another editor. That is why every file read comes with a
fingerprint, and whoever saves or deletes must state the one of the content they were seeing.
"""

import hashlib
import json
import os
import re
import shutil
import time
import uuid
from collections import Counter
from contextlib import suppress
from dataclasses import asdict
from difflib import SequenceMatcher
from pathlib import Path

import yaml

from litefunc.functions import (
    EngineError,
    Settings,
    check_free_name,
    draft_folder,
    function_folder,
    is_valid_name,
    parse_settings,
    read_settings,
    settings_from,
)
from litefunc.i18n import t

TEMPLATES = Path(__file__).parent / "templates"
BUILT_IN = {  # the folders of TEMPLATES, in the order of the list: the keys of title and description
    "json": ("new_function.json", "template.json.about"),
    "api": ("new_function.api", "template.api.about"),
    "file": ("new_function.file", "template.file.about"),
    "site": ("new_function.site", "template.site.about"),
    "email": ("new_function.email", "template.email.about"),
    "webhook": ("new_function.webhook", "template.webhook.about"),
    "uptime": ("new_function.uptime", "template.uptime.about"),
    "csv": ("new_function.csv", "template.csv.about"),
    "form": ("new_function.form", "template.form.about"),
}
EXCLUDED = {"__pycache__", ".venv", ".git"}
MAX_TEXT = 2 * 1024 * 1024
FIXED = ("function.yaml", "handler.py", "requirements.txt")  # the engine looks for them by name, next to the code
MAX_FILE_MB, MAX_DRAFT_MB, MAX_DRAFT_FILES = 20, 50, 1000  # only for what is uploaded: a draft already over them goes on working


class Conflict(Exception):
    """The file on disk is no longer the one that was read. `current` is its content, None if it is gone."""

    def __init__(self, current: dict | None):
        super().__init__(t("draft.conflict"))
        self.current = current


def list_functions(project: Path) -> list[dict]:
    found = []
    for draft in sorted((project / "functions").glob("*/draft")):
        if is_valid_name(draft.parent.name):
            latest = max(_version_folders(draft.parent), key=int, default=None)
            # the tags need no publication; how it starts and who can call it are those of the version that is shown
            published = _settings(draft.parent / "versions" / latest) if latest else Settings()
            found.append({"name": draft.parent.name, "latest": latest, "tags": _settings(draft).tags, "scheduled": published.schedule is not None,
                          "public": published.public and published.schedule is None})  # fmt: skip
    return found


def _settings(folder: Path) -> Settings:
    try:
        return read_settings(folder)
    except (ValueError, OSError):  # the open function shows what is wrong
        return Settings()


def translate(template: str) -> str:
    """Replaces the keys of a template, written between double at signs, with the texts of the current language."""
    return re.sub(r"@@([\w.]+)@@", lambda m: t(m[1]), template)


def _saved_template(data: Path, name: str) -> Path | None:
    folder = data / "templates" / name
    return folder if is_valid_name(name) and (folder / "draft").is_dir() else None


def _description(template: Path) -> str:
    """Empty if it cannot be read: the template can be used all the same."""
    try:
        return _clean(json.loads((template / "info.json").read_text(encoding="utf-8"))["description"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ""


def list_templates(data: Path) -> list[dict]:
    """The built-in ones first. A saved one with the same name, older than the built-in, takes its place."""
    saved = [folder for f in sorted((data / "templates").glob("*")) if (folder := _saved_template(data, f.name))]
    names = {folder.name for folder in saved}
    found = [
        {"name": name, "title": t(title), "description": t(about), "builtin": True}
        for name, (title, about) in BUILT_IN.items() if name not in names
    ]  # fmt: skip
    return found + [{"name": f.name, "title": f.name, "description": _description(f), "builtin": False} for f in saved]


def save_template(data: Path, project: Path, function: str, name: str, description: str) -> None:
    """Keeps draft and tests of a function, for any project. Not the variables, which are not in it."""
    if not is_valid_name(name):
        raise EngineError(422, t("name.invalid"))
    source, target = draft_folder(project, function).parent, data / "templates" / name
    if name in BUILT_IN or target.exists():
        raise EngineError(409, t("template.exists", name=name))
    _copy_parts(source, target, {"description": description})


def delete_template(data: Path, name: str) -> None:
    if folder := _saved_template(data, name):
        _remove(folder)
    elif name in BUILT_IN:
        raise EngineError(409, t("template.builtin", name=name))
    else:
        raise EngineError(404, t("template.not_found", name=name))


def create(data: Path, project: Path, name: str, template: str) -> None:
    check_free_name(project, name)
    folder = project / "functions" / name
    if saved := _saved_template(data, template):
        return _copy_parts(saved, folder)
    if template not in BUILT_IN:
        raise EngineError(422, t("template.not_found", name=template))
    folder.mkdir(parents=True)
    shutil.copytree(TEMPLATES / template, folder / "draft", ignore=shutil.ignore_patterns(*EXCLUDED, "tests"))
    if (tests := TEMPLATES / template / "tests").is_dir():
        shutil.copytree(tests, folder / "tests")
    handler = folder / "draft/handler.py"
    handler.write_text(translate(handler.read_text(encoding="utf-8")), encoding="utf-8")


def _remove(folder: Path) -> None:
    # moved aside first: if deleting stops halfway, nothing broken is left in use
    aside = folder.with_name(f".tmp-{uuid.uuid4().hex}")
    folder.rename(aside)
    shutil.rmtree(aside)


def delete_function(project: Path, name: str) -> None:
    _remove(function_folder(project, name))


def _copy_parts(source: Path, target: Path, info: dict | None = None) -> None:
    """Copies draft and tests, all or nothing. `info` is what a template says about itself."""
    copy = target.with_name(f".tmp-{uuid.uuid4().hex}")
    try:
        # links stay links: the copy must work like the original
        for part in ("draft", "tests"):
            if (source / part).is_dir():
                shutil.copytree(source / part, copy / part, symlinks=True, ignore=shutil.ignore_patterns(*EXCLUDED))
        if info is not None:
            (copy / "info.json").write_text(json.dumps(info), encoding="utf-8")
        copy.rename(target)
    finally:
        shutil.rmtree(copy, ignore_errors=True)


def duplicate_function(project: Path, name: str, new: str) -> None:
    """Copies draft and tests. Not the versions: the copy has never been published."""
    source = draft_folder(project, name).parent
    check_free_name(project, new)
    _copy_parts(source, source.with_name(new))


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
    return {"path": path, "text": _text(content), "fingerprint": _fingerprint(content)}


def _text(content: bytes) -> str | None:
    """None if the console cannot edit it."""
    try:
        return content.decode() if len(content) <= MAX_TEXT else None
    except UnicodeDecodeError:
        return None


def _entry(base: Path, path: str) -> dict:
    content = (base / path).read_bytes()
    return {"path": path, "fingerprint": _fingerprint(content), "size": len(content), "is_text": _text(content) is not None}


def list_files(folder: Path) -> list[dict]:
    found = []
    for file in sorted(folder.rglob("*")):
        parts = file.relative_to(folder).parts
        if file.is_file() and not EXCLUDED.intersection(parts) and file.resolve().is_relative_to(folder.resolve()):
            with suppress(FileNotFoundError):  # another editor has just taken it away
                found.append(_entry(folder, "/".join(parts)))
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


def _free(base: Path, path: str) -> Path:
    """EngineError if there is a folder with that name, or a file with the name of one of its folders."""
    file = _inside(base, path)
    if file.is_dir():
        raise EngineError(422, t("path.taken", path=path))
    for parent in Path(path).parents[:-1]:
        if os.path.lexists(base / parent) and not (base / parent).is_dir():
            raise EngineError(422, t("path.taken", path=parent))
    return file


def _prune(base: Path, folder: Path) -> None:
    """Removes the folders left empty, up to `base`: a file could not take their name."""
    with suppress(OSError):  # the first that is not empty
        while folder != base:
            with suppress(FileNotFoundError):
                folder.rmdir()
            folder = folder.parent


def write(base: Path, path: str, text: str, fingerprint: str | None) -> dict:
    """`fingerprint` is the one of the file that was read; None if the file must not exist yet."""
    _check(base, path, fingerprint)
    file = _free(base, path)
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
    file = _check(base, path, fingerprint)
    file.unlink(missing_ok=True)
    _prune(base, file.parent)


def upload(draft: Path, path: str, source: Path, fingerprint: str | None) -> dict:
    """Moves `source`, which is on the same disk, to its place in the draft. `fingerprint` is as for `write`."""
    _check(draft, path, fingerprint)
    file = _free(draft, path)
    sizes = {name: found.lstat().st_size for name, found in _entries(draft).items()}
    size, before = source.stat().st_size, sizes.get(path, 0)
    if path not in sizes and len(sizes) >= MAX_DRAFT_FILES:
        raise EngineError(413, t("draft.too_many", max=MAX_DRAFT_FILES))
    if size > before and sum(sizes.values()) - before + size > MAX_DRAFT_MB * 1024 * 1024:
        raise EngineError(413, t("draft.too_large", max=MAX_DRAFT_MB))
    file.parent.mkdir(parents=True, exist_ok=True)
    source.chmod(file.stat().st_mode & 0o777 if file.exists() else 0o644)
    os.replace(source, file)
    return _entry(draft, path)


def _vacant(draft: Path, old: Path, new: Path) -> None:
    # it can be the same file, if only the case changes and the disk does not tell it apart
    if os.path.lexists(new) and not os.path.samestat(old.lstat(), new.lstat()):
        raise EngineError(422, t("path.taken", path=new.relative_to(draft)))


def move_files(draft: Path, items: list[dict]) -> None:
    """Each item has `from`, `to` and `fingerprint`. All or none: a name in use stays in use even if its file moves too."""
    moves = {}
    for item in items:
        if item["from"] in FIXED:
            raise EngineError(422, t("file.fixed", path=item["from"]))
        old = _check(draft, item["from"], item["fingerprint"])
        if old in moves:
            raise EngineError(422, t("path.forbidden", path=repr(item["from"])))
        moves[old] = _free(draft, item["to"])
    wanted = Counter(moves.values())
    for old, new in moves.items():
        if wanted[new] > 1 or any(folder in wanted for folder in new.parents):
            raise EngineError(422, t("path.taken", path=new.relative_to(draft)))
        _vacant(draft, old, new)
    done = []
    try:
        for old, new in moves.items():
            new.parent.mkdir(parents=True, exist_ok=True)
            _vacant(draft, old, new)  # two names that this disk holds equal
            os.rename(old, new)
            done.append((old, new))
    except (OSError, EngineError):
        for old, new in reversed(done):
            with suppress(OSError):  # the others go back all the same
                os.rename(new, old)
        for new in moves.values():
            _prune(draft, new.parent)
        raise
    for old in moves:
        _prune(draft, old.parent)


def delete_files(draft: Path, items: list[dict]) -> None:
    """Each item has `path` and `fingerprint`. Nothing is deleted if one of them cannot be."""
    if any(item["path"] == "handler.py" for item in items):
        raise EngineError(422, t("file.needed"))
    for file in [_check(draft, item["path"], item["fingerprint"]) for item in items]:
        file.unlink(missing_ok=True)
        _prune(draft, file.parent)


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
        if key in ("schedule", "retry", "variables"):
            new = _replace_block(new, key, value)
            continue
        if key in ("tags", "public"):  # tags in quotes, or YAML reads some words as numbers; true and false in lowercase
            value = json.dumps(value, ensure_ascii=False)
        line = f"{key}: [{', '.join(value)}]" if isinstance(value, list) else f"{key}: {value}"
        new, replaced = re.subn(rf"(?m)^{key}\s*:[^#\n]*?(\s+#.*)?$", lambda m: line + (m[1] or ""), new)
        if not replaced:
            new += ("\n" if new and not new.endswith("\n") else "") + line + "\n"
    try:
        correct = text is not None and parse_settings(new) == wanted
    except ValueError:
        correct = False
    if not correct:  # unreadable, or for example a list written on several lines: rewrite everything
        plain = {key: value for key, value in _plain(wanted).items() if value is not None}
        new = yaml.safe_dump(plain, sort_keys=False, allow_unicode=True)
    return write(draft, "function.yaml", new, fingerprint)


def _replace_block(text: str, key: str, value: dict | None) -> str:
    """Rewrites a key with the lines indented under it, or removes them. Also after empty lines and comments."""
    block = "" if value is None else yaml.safe_dump({key: value}, sort_keys=False, allow_unicode=True)
    text, replaced = re.subn(rf"(?m)^{key}[ \t]*:.*(?:\n(?:[ \t]*(?:#.*)?\n)*(?:[ \t]+\S|-[ \t]).*)*\n?", lambda m: block, text)
    if replaced:
        return text
    return text + ("\n" if text and not text.endswith("\n") else "") + block


def _plain(settings) -> dict:
    """As they are read from the file: `settings_from` accepts only lists."""
    plain = asdict(settings) | {"methods": list(settings.methods), "tags": list(settings.tags)}
    if settings.schedule:
        plain["schedule"]["times"] = list(plain["schedule"]["times"])
    if settings.variables:
        plain["variables"]["names"] = list(settings.variables.names)
    return plain


def hunks(before: str, after: str) -> list[list[tuple]]:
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
            "hunks": None if old is None or new is None else hunks(old, new),
        })  # fmt: skip
    return differences


def _version_folders(folder: Path) -> dict[str, Path]:
    return {v.name: v for v in (folder / "versions").glob("*") if v.name.isdigit()}


def same_as_latest(project: Path, name: str, lock: str) -> str | None:
    """The number of the latest version, if it has the files of the draft and these libraries."""
    folder = function_folder(project, name)
    latest = max(_version_folders(folder), key=int, default=None)
    if latest is None or list_files(folder / "draft") != list_files(folder / "versions" / latest):
        return None
    file = folder / "versions" / f"{latest}.lock"
    return latest if file.is_file() and file.read_text(encoding="utf-8") == lock else None


def list_versions(project: Path, name: str) -> list[dict]:
    """The latest first."""
    found = sorted(_version_folders(function_folder(project, name)).items(), key=lambda v: int(v[0]), reverse=True)
    return [{"version": n, "date": f.stat().st_mtime} for n, f in found]


def version_folder(project: Path, name: str, version: str) -> Path:
    found = _version_folders(function_folder(project, name)).get(version)
    if found is None:
        raise EngineError(404, t("version.not_found", version=version, name=name))
    return found


def _clean(text: str) -> str:
    return text.strip().encode(errors="replace").decode()  # JSON can contain lone surrogates


def stash_draft(project: Path, name: str, label: str = "", version: str | None = None) -> str:
    """Keeps a copy of the draft aside. `version` is the one about to replace it, if any."""
    draft = draft_folder(project, name)
    id = f"stash-{uuid.uuid4().hex[:12]}"
    stash = draft.with_name("stash")
    copy = stash / f".tmp-{uuid.uuid4().hex}"
    try:
        shutil.copytree(draft, copy / "draft", symlinks=True, ignore=shutil.ignore_patterns(*EXCLUDED))
        (copy / "info.json").write_text(json.dumps({"name": _clean(label), "date": time.time(), "version": version}), encoding="utf-8")
        copy.rename(stash / id)
    finally:
        shutil.rmtree(copy, ignore_errors=True)
    return id


def list_stash(project: Path, name: str) -> list[dict]:
    """The drafts kept aside, the latest first."""
    found = []
    for folder in (function_folder(project, name) / "stash").glob("stash-*/draft"):
        info = json.loads((folder.parent / "info.json").read_text(encoding="utf-8"))
        found.append({"id": folder.parent.name, "name": info["name"], "date": info["date"], "version": info["version"]})
    return sorted(found, key=lambda s: s["date"], reverse=True)


def _stash_folder(project: Path, name: str, id: str) -> Path:
    folder = function_folder(project, name) / "stash" / id
    if not re.fullmatch("stash-[0-9a-f]+", id) or not folder.is_dir():
        raise EngineError(404, t("stash.not_found"))
    return folder


def delete_stash(project: Path, name: str, id: str) -> None:
    shutil.rmtree(_stash_folder(project, name, id))


def side_folder(project: Path, name: str, side: str) -> Path:
    """The files of the draft, for the side "draft", of a draft kept aside or of a version."""
    if side == "draft":
        return draft_folder(project, name)
    return _stash_folder(project, name, side) / "draft" if side.startswith("stash-") else version_folder(project, name, side)


def _entries(folder: Path) -> dict[str, Path]:
    """Files and links, without what does not belong to the function. Links are not followed."""
    paths = ((p, p.relative_to(folder)) for p in folder.rglob("*") if p.is_symlink() or p.is_file())
    return {str(relative): p for p, relative in paths if not EXCLUDED.intersection(relative.parts)}


def _snapshot(folder: Path) -> dict[str, str]:
    return {k: f"-> {os.readlink(p)}" if p.is_symlink() else _fingerprint(p.read_bytes()) for k, p in _entries(folder).items()}


def load_draft(project: Path, name: str, side: str) -> dict:
    """Copies a version, or a draft kept aside, into the draft. The current draft is first kept aside, unless a copy exists."""
    source, draft = side_folder(project, name, side), draft_folder(project, name)
    is_stash = side.startswith("stash-")
    current = _snapshot(draft)
    changed, stashed = current != _snapshot(source), False
    if changed:
        others = [*_version_folders(draft.parent).values(), *draft.parent.glob("stash/stash-*/draft")]
        if stashed := all(current != _snapshot(other) for other in others):
            stash_draft(project, name, version=None if is_stash else side)
        _copy_into(source, draft)
    if is_stash:
        delete_stash(project, name, side)
    return {"changed": changed, "stashed": stashed}


def _copy_into(source: Path, draft: Path) -> None:
    """One file at a time, and not the whole folder, which may also hold a .git or a .venv."""
    wanted = _entries(source)
    for path, old in _entries(draft).items():
        if path not in wanted:
            old.unlink()
            _prune(draft, old.parent)
    for path, new in wanted.items():
        target = draft / path
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".tmp-{uuid.uuid4().hex}")
        try:
            shutil.copy2(new, temporary, follow_symlinks=False)
            if not temporary.is_symlink():
                temporary.chmod(temporary.stat().st_mode | 0o200)  # the files of a version are read-only
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
