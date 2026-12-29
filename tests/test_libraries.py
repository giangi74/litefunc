import asyncio
import os
import shutil
import time
from contextlib import nullcontext
from pathlib import Path

import pytest

from litefunc import environments as module
from litefunc.drafts import stash_draft
from litefunc.environments import environment_name, prepare, publish_draft
from litefunc.functions import EngineError
from litefunc.libraries import clean, unused
from litefunc.monitor import Monitor

HOUR = 3600


@pytest.fixture
def folder(tmp_path):
    """Where the libraries are. Not the shared one: here things are deleted."""
    return tmp_path / "environments"


@pytest.fixture
def home(folder):
    """The part of the project called p."""
    return folder / "p"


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


def names(home: Path) -> set[str]:
    return {item.name for item in (home / "ready").iterdir()}


def cached(home: Path) -> int:
    return sum(1 for file in (home / "build/cache").rglob("*") if file.is_file())


def test_what_someone_uses_stays(data, project, install, folder, home):
    stashed = install("f", "one")
    stash_draft(project, "f")
    published = install("f", "two")
    asyncio.run(publish_draft(folder, project, "f"))
    drafted = install("f", "three")
    gone = install("g", "four")
    kept = names(home)
    assert {stashed.name, published.name, drafted.name, gone.name} <= kept
    for name in kept:
        age(home / "ready" / name, 2)

    asyncio.run(clean(data, folder))
    functions = project / "functions"
    drafts = (functions / "f/draft", functions / "f/versions/0001", functions / "g/draft")
    assert names(home) == {environment_name(d) for d in drafts} | {stashed.name}

    (functions / "g/draft/requirements.txt").write_text("")
    asyncio.run(clean(data, folder))
    assert gone.name not in names(home) and stashed.name in names(home)


def test_clean_goes_project_by_project(data, project, install, folder, home):
    shared = install("f", "one")
    other = data / "projects/q"
    shutil.copytree(project, other)
    used = asyncio.run(prepare(folder, other / "functions/f/draft")).parent.parent
    assert used.name == shared.name and used != shared
    install("f", "two")  # p does not need the first any more
    for item in (shared, used):
        age(item, 2)
    assert cached(home) and cached(folder / "q")
    before = {name: cached(folder / name) for name in ("p", "q")}
    asyncio.run(clean(data, folder))
    assert not shared.exists() and used.exists() and len(names(home)) == 1
    assert all(cached(folder / name) < before[name] for name in ("p", "q"))


def test_clean_removes_what_is_no_longer_read(data, project, install, folder, home):
    """The folders of the projects that were deleted, and the layout of before."""
    install("f", "one")
    hexadecimal = "0123456789abcdef"
    (data / "projects" / hexadecimal).mkdir()
    gone = [folder / name for name in (f"q/ready/{'ab' * 8}", f"{'cd' * 8}/ready/{'ab' * 8}", f"{'ef' * 8}/bin", ".cache/wheels-v8")]
    kept = [folder / name for name in ("keep", "0123", f"{hexadecimal}/bin", "other/ready", "other/x", f"just-deleted/ready/{'ab' * 8}")]
    for item in [*gone, *kept]:
        item.mkdir(parents=True)
        age(item, 2)
    for item in gone:
        age(item.parent, 2)
    age(kept[-1], 0.9)
    (folder / "q/build/cache").mkdir(parents=True)
    asyncio.run(clean(data, folder))
    assert {item.name for item in folder.iterdir()} == {"p", "keep", "0123", hexadecimal, "other", "just-deleted"}
    assert [item for item in kept if not item.exists()] == [] and len(names(home)) == 1


def test_nothing_is_installed_again(data, project, install, folder, home, monkeypatch):
    for library in ("one", "two"):
        age(install("f", library), 2)
    asyncio.run(clean(data, folder))
    monkeypatch.setattr(module, "_uv", None)
    python = asyncio.run(prepare(folder, project / "functions/f/draft"))
    assert os.system(f"{python} -c 'import two'") == 0
    assert len(names(home)) == 1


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


def test_leftovers_of_what_was_interrupted(data, project, make, folder, home, monkeypatch):
    draft = make("f")
    leftover = ".tmp-" + "0a" * 16
    places = [home / "ready", home / "build", folder / "deleted/build", data / "projects", project / "functions", project / "functions/f/versions"]
    old = [folder / leftover, folder / (".tmp-" + "0b" * 16), *(place / leftover for place in places)]
    for item in old:
        (item / ("ready" if "0b" in item.name else "inside")).mkdir(parents=True)  # the first is the folder of a deleted project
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
    assert [item for item in [*old, lock, folder / "deleted"] if item.exists()] == []
    assert [item for item in mine if not item.exists()] == []


def test_leftovers_are_announced_with_a_relative_folder(data, project, folder, home, tmp_path, monkeypatch):
    """As without Docker, where it is data/.environments."""
    leftover = home / "build" / (".tmp-" + "0a" * 16)
    leftover.mkdir(parents=True)
    (leftover / "file").write_bytes(os.urandom(50_000))
    later(monkeypatch, 25)
    monkeypatch.chdir(tmp_path)
    assert unused(data, Path("environments")) == unused(data, folder) >= 50_000


@pytest.fixture
def outside(tmp_path):
    """A folder that the cleaning must not touch, nor measure, even if it looks like that of a project."""
    file = tmp_path / "outside/ready" / ("ab" * 8) / "file"
    file.parent.mkdir(parents=True)
    file.write_bytes(os.urandom(200_000))
    file.parent.chmod(0o750)
    age(file.parent, 100)
    yield tmp_path / "outside"
    assert file.stat().st_size == 200_000 and file.parent.stat().st_mode & 0o777 == 0o750


def test_a_link_is_never_followed(data, project, folder, home, outside, monkeypatch):
    links = [folder / ("ab" * 8), home / "ready" / ("ab" * 8), home / "build/cache", home / "build/x/link", folder / "deleted", folder / "q"]
    (data / "projects/q").mkdir()
    for link in links:
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(outside)
        age(link, 100)
    later(monkeypatch, 25)
    assert unused(data, folder) < 50_000
    asyncio.run(clean(data, folder))
    assert [link.name for link in links if link.is_symlink()] == ["deleted", "q"]  # these do not come from an installation


@pytest.mark.parametrize("closed", ["build", "build/cache", "build/cache/x", "build/x", "build/x/y"])
def test_what_a_library_left_does_not_stop_the_others(data, install, folder, home, monkeypatch, closed):
    """The code of a library can write what it wants in `build`, but only for its project."""
    install("f", "one")
    (home / "build/cache/x/y").mkdir(parents=True)
    (home / "build/x/y").mkdir(parents=True)
    (home / "build/x/y/file").write_bytes(os.urandom(50_000))
    os.mkfifo(home / "build/pipe")
    other = folder / "z/ready" / ("ab" * 8)
    other.mkdir(parents=True)
    later(monkeypatch, 25)
    (home / closed).chmod(0o400)
    assert Monitor(data, folder).disk()[2]["used"] > 0
    unused(data, folder)
    asyncio.run(clean(data, folder))
    assert not other.exists() and [item.name for item in (home / "build").iterdir()] == ["cache"]
    assert {item.name for item in (home / "build/cache").iterdir()} <= {".lock"} and unused(data, folder) == 0


@pytest.fixture
def spoil():
    """What the code of a library can do so that uv does not empty the cache."""

    def _spoil(home):
        (home / "build/cache/.lock").unlink()
        (home / "build/cache/.lock").mkdir()

    return _spoil


def test_a_cache_that_uv_cannot_empty(data, install, folder, home, spoil):
    install("f", "one")
    spoil(home)
    asyncio.run(clean(data, folder))
    assert not (home / "build/cache").exists() and len(names(home)) == 1
    assert install("f", "two").exists()


def test_a_cache_in_use_does_not_stop_the_others(data, install, folder, home, spoil, monkeypatch):
    install("f", "one")
    for name in ("a", "z"):  # of projects that were deleted
        shutil.copytree(home, folder / name, symlinks=True)
        spoil(folder / name)
    spoil(home)
    (home / "build" / (".tmp-" + "0a" * 16)).mkdir()  # an installation in progress
    later(monkeypatch, 2)
    with pytest.raises(EngineError):
        asyncio.run(clean(data, folder))
    assert [item.name for item in folder.iterdir()] == ["p"] and cached(home) > 1


def test_a_project_created_meanwhile_keeps_its_libraries(data, project, folder, monkeypatch):
    """With the name of one that was deleted, while the folder of that one goes."""
    (folder / "q/ready").mkdir(parents=True)
    delete, new = module._delete, folder / "q/ready/new"

    def _delete(item):
        new.mkdir(parents=True, exist_ok=True)
        delete(item)

    monkeypatch.setattr("litefunc.libraries._delete", _delete)
    asyncio.run(clean(data, folder))
    assert new.exists() and [item.name for item in folder.iterdir()] == ["q"]


# None: there is nothing where the projects should be
@pytest.mark.parametrize("place", [None, "", "p", "p/functions", "p/functions/f", "p/functions/f/versions", "p/functions/f/stash"])
def test_what_cannot_be_reached_is_not_deleted(data, install, folder, home, tmp_path, place):
    """For example through a link to a disk that is not mounted."""
    environment = install("f", "one")
    age(environment, 2)
    before = cached(home)
    link = data / "projects" / (place or "")
    link.mkdir(exist_ok=True)
    link.rename(tmp_path / "disk")
    if place is not None:
        link.symlink_to(tmp_path / "not mounted")
    for action in (lambda: unused(data, folder), lambda: asyncio.run(clean(data, folder))):
        with pytest.raises(OSError) as e:
            action()
        assert e.value.strerror  # the console shows it
    assert environment.exists() and cached(home) == before


@pytest.mark.parametrize("name, stops", [("lost+found", False), ("q", True)])
def test_a_folder_that_cannot_be_read(data, install, folder, name, stops):
    """It stops the cleaning only if it is that of a project."""
    (data / "projects/q").mkdir(parents=True)
    first = install("f", "one")
    install("f", "two")
    age(first, 2)
    (folder / name).mkdir()
    (folder / name).chmod(0)
    with pytest.raises(PermissionError) if stops else nullcontext():
        asyncio.run(clean(data, folder))
    (folder / name).chmod(0o700)
    assert first.exists() == stops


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


@pytest.mark.parametrize("chosen", [True, False])
def test_the_cache_is_not_the_personal_one(data, install, folder, home, tmp_path, monkeypatch, chosen):
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "personal")) if chosen else monkeypatch.delenv("UV_CACHE_DIR", raising=False)
    (tmp_path / "personal").mkdir()
    (tmp_path / "personal/file").touch()
    install("f", "one")
    before = cached(home)
    asyncio.run(clean(data, folder))
    assert cached(home) < before and [item.name for item in (tmp_path / "personal").iterdir()] == ["file"]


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
    """Before the first project."""
    (tmp_path / "some/keep").mkdir(parents=True)
    for folder in (tmp_path / "none", tmp_path / "some"):
        asyncio.run(clean(data, folder))
        assert unused(data, folder) == 0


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
