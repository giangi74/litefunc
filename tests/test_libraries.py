import asyncio
import os
import shutil
import time
from pathlib import Path

import pytest

from litefunc import environments as module
from litefunc.drafts import stash_draft
from litefunc.environments import environment_name, prepare, publish_draft
from litefunc.libraries import clean, unused

HOUR = 3600


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """Where the libraries are, with the cache of uv inside as in Docker. Not the shared one: here things are deleted."""
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "environments/.cache"))
    return tmp_path / "environments"


@pytest.fixture
def install(make, add_wheel, folder):
    """Prepares the draft of a function that needs a library, and returns its environment."""

    def _install(name, library):
        requirements = f"--no-index\n--find-links wheels\n{library}==1.0\n"
        draft = make(name, f"import {library}\ndef handler(event, context): return 1", requirements=requirements)
        add_wheel(draft, library)
        return asyncio.run(prepare(folder, draft)).parent.parent

    return _install


def age(path: Path, hours: float) -> None:
    moment = time.time() - hours * HOUR
    os.utime(path, (moment, moment), follow_symlinks=False)


def names(folder: Path) -> set[str]:
    return {item.name for item in folder.iterdir()} - {".cache"}


def test_what_someone_uses_stays(data, project, make, install, folder):
    stashed = install("f", "one")
    stash_draft(project, "f")
    published = install("f", "two")
    asyncio.run(publish_draft(folder, project, "f"))
    drafted = install("f", "three")
    other = data / "projects/q/functions/g"
    other.parent.mkdir(parents=True)
    gone = install("g", "four")
    (project / "functions/g").rename(other)  # another project
    kept = {item for item in names(folder)}
    assert {stashed.name, published.name, drafted.name, gone.name} <= kept
    for name in kept:
        age(folder / name, 2)

    asyncio.run(clean(data, folder))
    version = project / "functions/f/versions/0001"
    assert names(folder) == {environment_name(d) for d in (project / "functions/f/draft", version, other / "draft")} | {stashed.name}

    (other / "draft/requirements.txt").write_text("")
    asyncio.run(clean(data, folder))
    assert gone.name not in names(folder) and stashed.name in names(folder)


def test_nothing_is_installed_again(data, project, install, folder, monkeypatch):
    for library in ("one", "two"):
        age(install("f", library), 2)
    asyncio.run(clean(data, folder))
    monkeypatch.setattr(module, "_uv", None)
    python = asyncio.run(prepare(folder, project / "functions/f/draft"))
    assert os.system(f"{python} -c 'import two'") == 0
    assert len(names(folder)) == 1


def test_a_new_environment_may_belong_to_a_publication_in_progress(data, install, folder):
    first = install("f", "one")
    install("f", "two")
    age(first, 0.9)
    asyncio.run(clean(data, folder))
    assert first.exists()
    age(first, 1.1)
    asyncio.run(clean(data, folder))
    assert not first.exists()


def later(monkeypatch, hours: float) -> None:
    """When something last changed cannot be written on the disk, as `age` does: the clock moves instead."""
    now = time.time()
    monkeypatch.setattr("litefunc.libraries.time.time", lambda: now + hours * HOUR)


def test_a_version_being_published_is_not_a_leftover(data, project, make, folder):
    """The copy of a draft that nobody has touched for days takes its date."""
    draft = make("f")
    age(draft, 100)
    copy = project / "functions/f/versions" / (".tmp-" + "0c" * 16)
    shutil.copytree(draft, copy)
    assert time.time() - copy.stat().st_mtime > 99 * HOUR
    asyncio.run(clean(data, folder))
    assert (copy / "handler.py").exists()


def test_leftovers_of_what_was_interrupted(data, project, make, folder, monkeypatch):
    draft = make("f")
    leftover = ".tmp-" + "0a" * 16
    old = [folder / leftover, data / "projects" / leftover, project / "functions" / leftover, project / "functions/f/versions" / leftover]
    for item in old:
        (item / "inside").mkdir(parents=True)
    lock = project / "functions/f/versions" / f"{leftover}.lock"
    lock.touch()
    mine = [draft / ".tmp-note", draft / ".tmp-0a0a", folder / "keep", folder / "0123"]
    for item in mine:
        item.mkdir()
    later(monkeypatch, 23)
    asyncio.run(clean(data, folder))
    assert [item for item in [*old, lock, *mine] if not item.exists()] == []  # something may still be at work there
    later(monkeypatch, 25)
    asyncio.run(clean(data, folder))
    assert [item for item in [*old, lock] if item.exists()] == []
    assert [item for item in mine if not item.exists()] == []


def test_leftovers_are_announced_with_a_relative_folder(data, folder, tmp_path, monkeypatch):
    """As without Docker, where it is data/.environments."""
    leftover = folder / (".tmp-" + "0a" * 16)
    leftover.mkdir(parents=True)
    (leftover / "file").write_bytes(os.urandom(50_000))
    later(monkeypatch, 25)
    monkeypatch.chdir(tmp_path)
    assert unused(data, Path("environments")) == unused(data, folder) >= 50_000


def test_a_link_is_never_followed(data, folder, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "file").touch()
    folder.mkdir()
    (folder / ("ab" * 8)).symlink_to(outside)
    age(folder / ("ab" * 8), 100)
    asyncio.run(clean(data, folder))
    assert (outside / "file").exists() and (folder / ("ab" * 8)).is_symlink()


def test_in_doubt_nothing_goes(data, project, install, folder, monkeypatch):
    """If one function cannot be read, its libraries would look unused."""
    first = install("f", "one")
    install("f", "two")
    age(first, 2)
    read = Path.read_bytes

    def refuse(self):
        if self.name == "requirements.txt":
            raise PermissionError(13, "Permission denied")
        return read(self)

    monkeypatch.setattr(Path, "read_bytes", refuse)
    with pytest.raises(OSError):
        asyncio.run(clean(data, folder))
    assert first.exists()


@pytest.mark.parametrize("inside", [True, False])
def test_the_cache_goes_only_if_it_is_of_this_service(data, install, folder, tmp_path, monkeypatch, inside):
    cache = folder / ".cache" if inside else tmp_path / "personal"
    monkeypatch.setenv("UV_CACHE_DIR", str(cache))
    install("f", "one")
    before = sum(1 for file in cache.rglob("*") if file.is_file())
    asyncio.run(clean(data, folder))
    after = sum(1 for file in cache.rglob("*") if file.is_file()) if cache.exists() else 0
    assert after < before if inside else after == before


def test_without_the_variable_the_cache_is_personal(data, install, folder, monkeypatch):
    install("f", "one")
    monkeypatch.delenv("UV_CACHE_DIR")
    asked = []

    async def _uv(*arguments):
        asked.append(arguments)

    monkeypatch.setattr("litefunc.libraries._uv", _uv)
    asyncio.run(clean(data, folder))
    assert asked == []


def on_disk(folder: Path) -> int:
    """As `du` does: also the folders, which on Linux take some room."""
    return sum({(s.st_dev, s.st_ino): s.st_blocks * 512 for s in map(os.lstat, [folder, *folder.rglob("*")])}.values())


def test_the_room_that_is_announced(data, install, folder):
    first = install("f", "one")
    for i in range(100):
        (first / f"{i}").mkdir()
        (first / f"{i}/file").write_bytes(os.urandom(5000))
    install("f", "two")
    age(first, 2)
    announced = unused(data, folder)
    before = on_disk(folder)
    asyncio.run(clean(data, folder))
    freed = before - on_disk(folder)
    assert announced > 500_000 and abs(announced - freed) <= announced * 0.05
    assert unused(data, folder) == 0  # or the page would go on offering to delete something


def test_nothing_to_do(data, tmp_path):
    asyncio.run(clean(data, tmp_path / "none"))
    assert unused(data, tmp_path / "none") == 0


def test_a_file_among_the_functions_is_not_an_obstacle(data, project, install, folder):
    """For example the .DS_Store of the Mac."""
    first = install("f", "one")
    install("f", "two")
    age(first, 2)
    for place in (data / "projects", project / "functions", project / "functions/f/versions", project / "functions/f/stash"):
        place.mkdir(exist_ok=True)
        (place / ".DS_Store").touch()
    asyncio.run(clean(data, folder))
    assert not first.exists()
