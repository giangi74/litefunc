import asyncio
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import textwrap
from pathlib import Path

import pytest

from litefunc.environments import _delete, _unlock, environment_name, prepare, publish_draft, unpinned
from litefunc.functions import EngineError, project_of, publish
from litefunc.i18n import t
from litefunc.libraries import clean


@pytest.mark.parametrize("text, refused", [
    ("", []),
    ("# a comment\n\n", []),
    ("requests==2.32.5  # why\r\nPyYAML == 6.0.5\r\n", []),
    ("uvicorn[standard]==0.58.0 ; python_version > '3.12'", []),
    ("--extra-index-url https://example.org/simple\nsix==1.17.0", []),
    ("requests", ["requests"]),
    ("requests  # why", ["requests"]),
    ("six>=1.16", ["six>=1.16"]),
    ("six==1.*", ["six==1.*"]),
    ("six==1.16,<2", ["six==1.16,<2"]),
    ("-r other.txt", ["-r other.txt"]),
    ("-e .", ["-e ."]),
    ("--requirement other.txt\n--requirement=other.txt", ["--requirement other.txt", "--requirement=other.txt"]),
    ("--editable .", ["--editable ."]),
    ("a @ https://example.org/a.whl", ["a @ https://example.org/a.whl"]),
])  # fmt: skip
def test_unpinned(text, refused):
    assert unpinned(text) == refused


def test_publish_refuses_libraries_without_a_version(make, project, environments):
    make("f", requirements="Six\nPython_DateUtil>=2.9,<3\n")
    with pytest.raises(ValueError) as e:
        asyncio.run(publish_draft(environments, project, "f"))
    assert re.search(r"Six → Six==\d", str(e.value)) and re.search(r"Python_DateUtil>=2\.9,<3 → Python_DateUtil==2\.", str(e.value))
    assert not (project / "functions/f/versions").exists()


def test_publish_locks_the_dependencies_too(make, project, environments):
    make("f", requirements="python-dateutil==2.9.0.post0\n")
    assert asyncio.run(publish_draft(environments, project, "f")) == "0001"
    lock = project / "functions/f/versions/0001.lock"
    assert {line.split("==")[0] for line in lock.read_text().splitlines()} == {"python-dateutil", "six"}
    assert not lock.stat().st_mode & 0o222


def test_options_stay_in_the_lock(make, project, environments):
    make("f", requirements="--extra-index-url https://pypi.org/simple  # why\nsix==1.17.0\n")
    asyncio.run(publish_draft(environments, project, "f"))
    lock = project / "functions/f/versions/0001.lock"
    assert lock.read_text().splitlines() == ["--extra-index-url https://pypi.org/simple", "six==1.17.0"]


def test_version_keeps_its_libraries(make, project, tmp_path):
    make("f", requirements="six\n")
    publish(project, "f", "six==1.16.0\n")
    for _ in range(2):  # the second time the environment is built again
        python = asyncio.run(prepare(tmp_path / "env", project / "functions/f/versions/0001"))
        found = subprocess.run([python, "-c", "import six; print(six.__version__)"], capture_output=True, text=True)
        assert found.stdout == "1.16.0\n"
        shutil.rmtree(python.parents[1])


OFFLINE = "--no-index\n--find-links wheels\nmylib==1.0\n"  # from a folder next to the code


def test_version_finds_the_libraries_it_ships(make, add_wheel, project, tmp_path):
    draft = make("f", requirements=OFFLINE)
    add_wheel(draft, "mylib", "mydep")
    add_wheel(draft, "mydep")
    assert asyncio.run(publish_draft(tmp_path / "env", project, "f")) == "0001"
    shutil.rmtree(draft / "wheels")  # the version has its own copy
    shutil.rmtree(tmp_path / "env")
    python = asyncio.run(prepare(tmp_path / "env", project / "functions/f/versions/0001"))
    assert subprocess.run([python, "-c", "import mylib, mydep"], capture_output=True).returncode == 0


def test_failed_installation_leaves_no_version(make, add_wheel, project, tmp_path):
    draft = make("f", requirements=OFFLINE)
    add_wheel(draft, "mylib", "mydep")
    add_wheel(draft, "mydep")
    asyncio.run(prepare(tmp_path / "env", draft))  # tried, and then the libraries are no longer reachable
    shutil.rmtree(draft / "wheels")
    with pytest.raises(EngineError, match="mydep|mylib|wheels"):
        asyncio.run(publish_draft(tmp_path / "env", project, "f"))
    assert not list(project.glob("functions/f/versions/*"))


def test_libraries_changed_while_publishing(make, add_wheel, project, tmp_path):
    draft = make("f", requirements=OFFLINE)
    add_wheel(draft, "mylib", "mydep")
    add_wheel(draft, "mydep")

    async def publish_and_save():
        publication = asyncio.create_task(publish_draft(tmp_path / "env", project, "f"))
        await asyncio.sleep(0)  # it has read the libraries and is installing them
        (draft / "requirements.txt").write_text("")
        await publication

    with pytest.raises(EngineError, match="requirements.txt"):
        asyncio.run(publish_and_save())
    assert not list(project.glob("functions/f/versions/*"))


def test_broken_draft_is_not_published(make, project, environments):
    make("f", yaml="timeout: 0")
    with pytest.raises(ValueError, match="timeout"):
        asyncio.run(publish_draft(environments, project, "f"))
    assert not (project / "functions/f/versions").exists()


def ask(python, expression) -> object:
    """The value of an expression in the environment of a function."""
    done = subprocess.run([python, "-c", f"import json, mylib; print(json.dumps({expression}))"], capture_output=True, text=True)
    return json.loads(done.stdout or done.stderr)


def add_source(draft, code):
    """Writes mylib as a source, whose installation runs `code`. What this leaves in `seen` can be read from the library."""
    backend = """
import json, os, shutil, sys, zipfile
from pathlib import Path

def build_wheel(folder, config_settings=None, metadata_directory=None):
    seen = None
{code}
    name, info = "mylib-1.0-py3-none-any.whl", "mylib-1.0.dist-info"
    files = {{
        "mylib.py": f"seen = {{seen!r}}",
        f"{{info}}/METADATA": "Metadata-Version: 2.1\\nName: mylib\\nVersion: 1.0\\n",
        f"{{info}}/WHEEL": "Wheel-Version: 1.0\\nGenerator: test\\nRoot-Is-Purelib: true\\nTag: py3-none-any\\n",
    }}
    with zipfile.ZipFile(Path(folder, name), "w") as z:
        for path, text in files.items():
            z.writestr(path, text)
        z.writestr(f"{{info}}/RECORD", "".join(f"{{path}},,\\n" for path in [*files, f"{{info}}/RECORD"]))
    return name
""".format(code=textwrap.indent(textwrap.dedent(code), "    "))
    project = """
[build-system]
requires = []
build-backend = "backend"
backend-path = ["."]
[project]
name = "mylib"
version = "1.0"
"""
    (draft / "wheels").mkdir(exist_ok=True)
    with tarfile.open(draft / "wheels/mylib-1.0.tar.gz", "w:gz") as archive:
        for name, text in {"backend.py": backend, "pyproject.toml": project}.items():
            entry = tarfile.TarInfo(f"mylib-1.0/{name}")
            entry.size = len(text.encode())
            archive.addfile(entry, io.BytesIO(text.encode()))


def test_projects_do_not_share_libraries(data, project, make, add_wheel, tmp_path):
    draft = make("f", requirements=OFFLINE)
    other = data / "projects/q/functions/f/draft"
    shutil.copytree(draft, other)
    for folder in (draft, other):
        add_wheel(folder, "mylib", code=f"project = {project_of(folder)!r}")
    for folder in (draft, other):
        python = asyncio.run(prepare(tmp_path / "env", folder))
        assert python.parents[3] == (tmp_path / "env").resolve() / project_of(folder)
        assert ask(python, "mylib.project") == project_of(folder)


@pytest.mark.parametrize("line", ["-r {secret}", "-r ../../../../q/variables/v.env", "-c {secret}"])
def test_requirements_cannot_read_another_project(sandboxed, data, make, tmp_path, line):
    secret = data / "projects/q/variables/v.env"
    secret.parent.mkdir(parents=True)
    secret.write_text("KEY=the secret\n")
    draft = make("f", requirements=line.format(secret=secret))
    with pytest.raises(EngineError, match="v.env") as e:
        asyncio.run(prepare(tmp_path / "env", draft))
    assert "secret" not in str(e.value).replace(str(secret), "") and "KEY" not in str(e.value)


def test_a_source_library_sees_only_its_project(sandboxed, data, project, make, tmp_path):
    secret = data / "projects/q/variables/v.env"
    secret.parent.mkdir(parents=True)
    secret.touch()
    draft = make("f", requirements=OFFLINE)
    make("g")
    env = tmp_path / "env"
    (env / "q/ready").mkdir(parents=True)
    folders = [str(folder) for folder in (data / "projects", project / "functions", env, env / "p")]
    code = f"""
        seen = {{"folders": [os.listdir(folder) for folder in {folders}], "secret": os.path.exists({str(secret)!r})}}
        try:
            Path({str(draft)!r}, "handler.py").write_text("")
        except OSError as e:
            seen["draft"] = str(e)
    """
    add_source(draft, code)
    seen = ask(asyncio.run(prepare(env, draft)), "mylib.seen")
    assert "Read-only" in seen["draft"] and seen["secret"] is False
    assert seen["folders"] == [["p"], ["f"], ["p"], ["build"]]


def test_an_installation_does_not_get_the_variables_of_the_service(make, tmp_path, monkeypatch):
    kept = {"LANG": "C.UTF-8", "UV_CONCURRENT_BUILDS": "3", "SSL_CERT_DIR": "/etc/ssl/certs", "https_proxy": "http://x", "NO_PROXY": "y"}
    for name, value in (kept | {"PASSWORD": "the secret", "UVX": "z", "HOME": "/elsewhere"}).items():
        monkeypatch.setenv(name, value)
    draft = make("f", requirements=OFFLINE)
    add_source(draft, "seen = dict(os.environ)")
    seen = ask(asyncio.run(prepare(tmp_path / "env", draft)), "mylib.seen")
    assert kept.items() <= seen.items() and not {"PASSWORD", "UVX"} & seen.keys() and seen["HOME"] != "/elsewhere"
    assert Path(seen["UV_CACHE_DIR"]) == (tmp_path / "env/p/build/cache").resolve()


# what the code of a library does to the environment `copy`, which is being prepared in `build`
RUINED = {
    "link": "copy.rename(build / 'other'); copy.symlink_to(build / 'other')",
    "file": "shutil.rmtree(copy); copy.touch()",
    "deleted": "shutil.rmtree(copy)",
    "without python": "shutil.rmtree(copy / 'bin')",
    "closed": "(copy / 'x/y').mkdir(parents=True); (copy / 'x').chmod(0); copy.chmod(0o500)",
}


@pytest.mark.parametrize("code", RUINED.values(), ids=RUINED)
def test_an_installation_that_replaces_its_environment(sandboxed, make, add_wheel, tmp_path, code):
    draft, home = make("f", requirements=OFFLINE), tmp_path / "env/p"
    add_source(draft, f"build = Path({str(home / 'build')!r}); [copy] = build.glob('.tmp-*'); {code}")
    with pytest.raises(EngineError) as e:
        asyncio.run(prepare(tmp_path / "env", draft))
    if "symlink" in code or "chmod" in code:  # otherwise it is uv that says what is missing
        assert e.value.message == t("libraries.replaced")
    assert list((home / "ready").iterdir()) == [] and {item.name for item in (home / "build").iterdir()} <= {"cache", "other"}
    (draft / "wheels/mylib-1.0.tar.gz").unlink()
    add_wheel(draft, "mylib")
    assert asyncio.run(prepare(tmp_path / "env", draft)).exists()  # it does not spoil the next one


def test_first_moved_then_checked(make, add_wheel, tmp_path, monkeypatch):
    """The code of a library that is still running puts a link in place of the environment an instant before the move."""
    draft, rename = make("f", requirements=OFFLINE), Path.rename
    add_wheel(draft, "mylib")

    def swapped(self, target):
        if self.parent.name == "build":
            self.symlink_to(rename(self, self.with_name("other")))
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", swapped)
    with pytest.raises(EngineError) as e:
        asyncio.run(prepare(tmp_path / "env", draft))
    assert e.value.message == t("libraries.replaced") and list((tmp_path / "env/p/ready").iterdir()) == []


@pytest.mark.parametrize("operation", [_unlock, _delete])
def test_a_link_in_place_of_a_folder(tmp_path, monkeypatch, operation):
    (tmp_path / "folder/inside").mkdir(parents=True)
    (tmp_path / "folder").chmod(0o750)
    (tmp_path / "link").symlink_to(tmp_path / "folder")
    if operation is _delete:  # which finds it only after having looked
        monkeypatch.setattr(Path, "is_dir", lambda self, follow_symlinks: True)
    operation(tmp_path / "link")
    assert (tmp_path / "folder").stat().st_mode & 0o777 == 0o750 and os.listdir(tmp_path / "folder") == ["inside"]


def test_an_installation_that_closes_its_folder(sandboxed, data, make, add_wheel, tmp_path):
    draft, build = make("f", requirements=OFFLINE), tmp_path / "env/p/build"
    add_source(draft, f"Path({str(build)!r}).chmod(0)")
    with pytest.raises(EngineError):
        asyncio.run(prepare(tmp_path / "env", draft))
    (draft / "wheels/mylib-1.0.tar.gz").unlink()
    add_wheel(draft, "mylib")
    asyncio.run(clean(data, tmp_path / "env"))
    assert asyncio.run(prepare(tmp_path / "env", draft)).exists()


def test_two_first_calls_together(make, add_wheel, tmp_path):
    draft = make("f", requirements=OFFLINE)
    add_wheel(draft, "mylib", code="x = 1")

    async def twice():
        return await asyncio.gather(prepare(tmp_path / "env", draft), prepare(tmp_path / "env", draft))

    one, two = asyncio.run(twice())
    assert one == two and ask(one, "mylib.x") == 1
    home = tmp_path / "env/p"
    assert [item.name for item in (home / "ready").iterdir()] == [environment_name(draft)]
    assert [item.name for item in (home / "build").iterdir()] == ["cache"]
