import asyncio
import re
import shutil
import subprocess

import pytest

from litefunc.environments import prepare, publish_draft, unpinned
from litefunc.functions import publish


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


def test_broken_draft_is_not_published(make, project, environments):
    make("f", yaml="timeout: 0")
    with pytest.raises(ValueError, match="timeout"):
        asyncio.run(publish_draft(environments, project, "f"))
    assert not (project / "functions/f/versions").exists()
