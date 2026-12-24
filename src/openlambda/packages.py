"""Zip files with one or more functions, laid out like data/functions. They come from outside: nothing in them is trusted."""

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
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

from openlambda import drafts
from openlambda.functions import function_folder, is_valid_name, parse_variables
from openlambda.i18n import t

MAX_ZIP_MB = 50
MAX_UNPACKED = 200 * 1024 * 1024
MAX_FILES = 5000
IMPOSSIBLE = {errno.EEXIST, errno.EISDIR, errno.ENOTDIR, errno.ENAMETOOLONG}
IGNORED = drafts.EXCLUDED | {"__MACOSX", ".DS_Store", "Thumbs.db", "desktop.ini"}
COLUMNS = ["id", "date_utc", "version", "status", "duration_ms", "cpu_ms", "memory_bytes", "error", "log"]


# ---------- download ----------


def _new_zip(file: BinaryIO) -> zipfile.ZipFile:
    return zipfile.ZipFile(file, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False)


def export_function(data: Path, name: str, file: BinaryIO, calls: Iterable[dict] | None, history: bool, values: bool) -> None:
    """The draft, the tests and the published version; the rest only if requested."""
    folder = function_folder(data, name)
    active = (folder / "active").read_text().strip() if (folder / "active").exists() else None
    versions = [v["version"] for v in drafts.list_versions(data, name) if history or v["active"]]
    with _new_zip(file) as z:
        for part in ("draft", "tests", *(f"versions/{v}" for v in versions)):
            for found in drafts.list_files(folder / part):
                z.write(folder / part / found["path"], f"{name}/{part}/{found['path']}")
        if active in versions:
            z.writestr(f"{name}/active", active)
        if (folder / "variables.env").exists():
            text = (folder / "variables.env").read_text(encoding="utf-8")
            if not values:  # rebuilt from the names: a comment may hold an old password
                text = "".join(f"{key}=\n" for key in parse_variables(text))
            z.writestr(f"{name}/variables.env", text)
        if calls is not None:
            with z.open(f"{name}/logs/calls.csv", "w", force_zip64=True) as output:
                _write_csv(output, calls)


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
            wanted = [entry for files in functions.values() for entry in _wanted(files, _active(z, files)).values()]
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


def _active(z: zipfile.ZipFile, files: dict[str, zipfile.ZipInfo]) -> str | None:
    """The published version, if the zip really contains it."""
    if "active" not in files or files["active"].file_size > 20:
        return None
    version = z.read(files["active"]).decode(errors="replace").strip()
    return version if re.fullmatch("[0-9]+", version) and f"versions/{version}/handler.py" in files else None


def _wanted(files: dict[str, zipfile.ZipInfo], version: str | None) -> dict[str, zipfile.ZipInfo]:
    """Not the logs nor the earlier versions, which are there to be analysed."""
    folders = ("draft/", "tests/", *([f"versions/{version}/"] if version else []))
    single = {"variables.env", *(["active"] if version else [])}
    return {path: entry for path, entry in files.items() if path in single or path.startswith(folders)}


def _state(data: Path, name: str, files: dict[str, zipfile.ZipInfo]) -> str:
    if not is_valid_name(name):
        return "invalid"
    if not any(path.startswith("draft/") for path in files):
        return "empty"
    return "exists" if (data / "functions" / name).exists() else "new"


def inspect_package(data: Path, file: BinaryIO) -> list[dict]:
    """What import_package would do, function by function."""
    found = []
    with _open(file) as (z, functions):
        for name, files in functions.items():
            state, version, variables = _state(data, name, files), None, []
            if state == "new":
                version = _active(z, files)
                if "variables.env" in files:
                    try:
                        values = parse_variables(z.read(files["variables.env"]).decode())
                        variables = [key for key, value in values.items() if not value]
                    except ValueError:  # it can be corrected in the console
                        pass
            found.append({
                "name": name,
                "state": state,
                "files": sum(path.startswith("draft/") for path in files) if state == "new" else 0,
                "version": version,
                "variables": variables,
                "extra": any(path.startswith(("versions/", "logs/")) for path in files.keys() - _wanted(files, version).keys()),
            })  # fmt: skip
    return found


def import_package(data: Path, file: BinaryIO) -> list[str]:
    """Creates the new functions and returns their names. Those that already exist are never touched."""
    with _open(file) as (z, functions):
        temporary = data / "functions" / f".tmp-{uuid.uuid4().hex}"
        temporary.mkdir(parents=True)
        try:
            names = [name for name, files in functions.items() if _state(data, name, files) == "new"]
            for name in names:
                version = _active(z, functions[name])
                for path, entry in _wanted(functions[name], version).items():
                    _extract(z, entry, temporary / name / path, read_only=path.startswith("versions/"))
            created = []
            for name in names:  # only now that everything has been read
                if not (data / "functions" / name).exists():
                    os.rename(temporary / name, data / "functions" / name)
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
