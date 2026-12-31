"""Zip files with one or more functions, laid out like the folder of the functions in a project. They come from outside: nothing in them is trusted."""

import csv
import errno
import io
import lzma
import os
import re
import shutil
import stat
import uuid
import zipfile
import zlib
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

from litefunc import drafts
from litefunc.functions import EngineError, function_folder, is_valid_name, parse_settings, parse_variables
from litefunc.i18n import t

MAX_ZIP_MB = 50
MAX_UNPACKED = 200 * 1024 * 1024
MAX_FILES = 5000
IMPOSSIBLE = {errno.EEXIST, errno.EISDIR, errno.ENOTDIR, errno.ENAMETOOLONG}
IGNORED = drafts.EXCLUDED | {"__MACOSX", ".DS_Store", "Thumbs.db", "desktop.ini"}
COLUMNS = ["id", "date_utc", "version", "status", "duration_ms", "cpu_ms", "memory_bytes", "error", "log"]


# ---------- download ----------


def _new_zip(file: BinaryIO) -> zipfile.ZipFile:
    return zipfile.ZipFile(file, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False)


def export_function(project: Path, name: str, file: BinaryIO, calls: Iterable[dict] | None, history: bool) -> None:
    """The draft, the tests and the latest version; the rest only if requested."""
    folder = function_folder(project, name)
    versions = [v["version"] for v in drafts.list_versions(project, name)][: None if history else 1]
    with _new_zip(file) as z:
        for part in ("draft", "tests", *(f"versions/{v}" for v in versions)):
            for found in drafts.list_files(folder / part):
                z.write(folder / part / found["path"], f"{name}/{part}/{found['path']}")
        for lock in (f"versions/{v}.lock" for v in versions):
            if (folder / lock).exists():  # not for versions published before the locks
                z.write(folder / lock, f"{name}/{lock}")
        if calls is not None:
            with z.open(f"{name}/logs/calls.csv", "w", force_zip64=True) as output:
                _write_csv(output, calls)


def export_files(draft: Path, paths: list[str], file: BinaryIO) -> None:
    """Files and folders of a draft, with the paths they have in it."""
    listed, wanted = [f["path"] for f in drafts.list_files(draft)], set()
    for path in paths:
        found = [name for name in listed if name == path or name.startswith(f"{path}/")]
        if not found:
            raise EngineError(404, t("file.not_found", path=path))
        wanted.update(found)
    with _new_zip(file) as z:
        for name in sorted(wanted):
            z.write(draft / name, name)


def _write_csv(output: BinaryIO, calls: Iterable[dict]) -> None:
    text = io.TextIOWrapper(output, encoding="utf-8-sig", newline="")  # without the mark, Excel misreads the accents
    table = csv.writer(text, delimiter=t("package.csv_delimiter"))
    table.writerow(COLUMNS)
    for call in calls:
        date = datetime.fromtimestamp(call["start"], UTC).strftime("%Y-%m-%d %H:%M:%S")
        # shortcut: spreadsheets show at most 32,767 characters per cell; the file has them all
        numbers = [call[key] for key in ("status", "duration_ms", "cpu_ms", "memory")]
        row = [call["id"], date, call["version"], *numbers, call["error"] or "", call["log"] or ""]
        table.writerow([_harmless(value) if isinstance(value, str) else value for value in row])
    text.detach()  # writes what is left; closing is up to the caller


def _harmless(text: str) -> str:
    """A spreadsheet would run as a formula a text that starts like one."""
    return f"'{text}" if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


def export_template(file: BinaryIO) -> None:
    name = t("package.example")
    test = '{\n  "method": "POST",\n  "type": "application/json",\n  "body": "{\\"name\\": \\"Anna\\"}"\n}\n'
    with _new_zip(file) as z:
        z.writestr(t("package.readme_name"), t("package.readme", example=name))
        for source in sorted((drafts.TEMPLATES / "json").iterdir()):
            if source.is_file():
                z.writestr(f"{name}/draft/{source.name}", drafts.translate(source.read_text(encoding="utf-8")))
        z.writestr(f"{name}/tests/{t('package.example_test')}.json", test)


# ---------- upload ----------


@contextmanager
def _open(file: BinaryIO) -> Iterator[tuple[zipfile.ZipFile, dict[str, dict[str, zipfile.ZipInfo]]]]:
    """The files of each function: {function: {path: entry}}. ValueError if the zip cannot be accepted."""
    try:
        with zipfile.ZipFile(file) as z:
            functions = defaultdict(dict)
            for entry in z.infolist():
                path = _name(entry).replace("\\", "/")  # old Windows tools
                parts = path.removesuffix("/").split("/")
                if any(p in ("", ".", "..") for p in parts) or stat.S_ISLNK(entry.external_attr >> 16):
                    raise ValueError(t("path.forbidden", path=repr(entry.filename)))
                if entry.flag_bits & 1:
                    raise ValueError(t("package.encrypted"))
                if not path.endswith("/") and len(parts) > 1 and not IGNORED.intersection(parts):
                    functions[parts[0]]["/".join(parts[1:])] = entry
            if not functions:
                raise ValueError(t("package.no_functions"))
            # the declared sizes can be trusted as a limit: zipfile never reads beyond them
            wanted = [entry for files in functions.values() for entry in _wanted(files, _version(z, files)).values()]
            if len(wanted) > MAX_FILES or sum(e.file_size for e in wanted) > MAX_UNPACKED:
                raise ValueError(t("package.too_large", files=MAX_FILES, max=MAX_UNPACKED // 1024 // 1024))
            yield z, dict(sorted(functions.items()))
    except (zipfile.BadZipFile, zlib.error, lzma.LZMAError, EOFError, NotImplementedError) as e:
        raise ValueError(t("package.not_zip", reason=e)) from e
    except OSError as e:
        if e.errno:  # a real problem of the disk
            raise
        raise ValueError(t("package.not_zip", reason=e)) from e  # damaged bz2 data


def _name(entry: zipfile.ZipInfo) -> str:
    """macOS writes the names in UTF-8 without declaring it, and zipfile reads them as cp437."""
    if entry.flag_bits & 0x800:
        return entry.filename
    try:
        return entry.filename.encode("cp437").decode("utf-8")
    except UnicodeError:
        return entry.filename


def _version(z: zipfile.ZipFile, files: dict[str, zipfile.ZipInfo]) -> str | None:
    """The version to load: the latest, or the one that a zip of an earlier release says was in use."""
    versions = {found[1] for path in files if (found := re.fullmatch(r"versions/([0-9]{1,9})/handler\.py", path))}
    if "active" in files and files["active"].file_size <= 20:
        active = z.read(files["active"]).decode(errors="replace").strip()
        if active in versions:
            return active
    return max(versions, key=int, default=None)


def _wanted(files: dict[str, zipfile.ZipInfo], version: str | None) -> dict[str, zipfile.ZipInfo]:
    """Not the logs nor the earlier versions, which are there to be analysed."""
    folders = ("draft/", "tests/", *([f"versions/{version}/"] if version else []))
    return {path: entry for path, entry in files.items() if path.startswith(folders) or path == f"versions/{version}.lock"}


def _taken(project: Path, name: str) -> bool:
    return (project / "functions" / name).exists() or (project / "chains" / f"{name}.yaml").exists()


def _state(project: Path, name: str, files: dict[str, zipfile.ZipInfo]) -> str:
    if not is_valid_name(name):
        return "invalid"
    if not any(path.startswith("draft/") for path in files):
        return "empty"
    return "exists" if _taken(project, name) else "new"


def _required(text: str) -> tuple[str, ...]:
    required = parse_settings(text).variables
    return required.names if required else ()


def _names(z: zipfile.ZipFile, entry: zipfile.ZipInfo | None, read: Callable[[str], Iterable[str]]) -> list[str]:
    """The names of variables in a file of the zip. None if it is not there, or cannot be read."""
    if entry is None or entry.file_size > drafts.MAX_TEXT:
        return []
    try:
        return list(read(z.read(entry).decode()))
    except ValueError:
        return []


def inspect_package(project: Path, file: BinaryIO) -> list[dict]:
    """What import_package would do, function by function."""
    found = []
    with _open(file) as (z, functions):
        for name, files in functions.items():
            state, version, variables = _state(project, name, files), None, []
            if state == "new":
                version = _version(z, files)
                # the values are not loaded, not even those of a zip of an earlier release: whoever loads it must know it
                variables = list(dict.fromkeys([*_names(z, files.get("variables.env"), parse_variables), *_names(z, files.get("draft/function.yaml"), _required)]))
            found.append({
                "name": name,
                "state": state,
                "files": sum(path.startswith("draft/") for path in files) if state == "new" else 0,
                "version": version,
                "variables": variables,
                "extra": any(path.startswith(("versions/", "logs/")) for path in files.keys() - _wanted(files, version).keys()),
            })  # fmt: skip
    return found


def import_package(project: Path, file: BinaryIO) -> list[str]:
    """Creates the new functions and returns their names. Those that already exist are never touched."""
    with _open(file) as (z, functions):
        temporary = project / "functions" / f".tmp-{uuid.uuid4().hex}"
        temporary.mkdir(parents=True)
        try:
            names = [name for name, files in functions.items() if _state(project, name, files) == "new"]
            for name in names:
                version = _version(z, functions[name])
                for path, entry in _wanted(functions[name], version).items():
                    _extract(z, entry, temporary / name / path, read_only=path.startswith("versions/"))
            created = []
            for name in names:  # only now that everything has been read
                if not _taken(project, name):
                    os.rename(temporary / name, project / "functions" / name)
                    created.append(name)
            return created
        finally:
            shutil.rmtree(temporary, ignore_errors=True)


def _extract(z: zipfile.ZipFile, entry: zipfile.ZipInfo, target: Path, read_only: bool) -> None:
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with z.open(entry) as source, target.open("xb") as copy:
            shutil.copyfileobj(source, copy)
    except OSError as e:
        if e.errno in IMPOSSIBLE:  # for example a file and a folder with the same name
            raise ValueError(t("path.forbidden", path=repr(entry.filename))) from e
        raise
    executable = 0o111 if entry.external_attr >> 16 & 0o100 else 0
    target.chmod((0o444 if read_only else 0o644) | executable)
