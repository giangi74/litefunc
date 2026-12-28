import os
import platform
import subprocess
import sys

import pytest

# each test has a process of its own: a filter cannot be taken off


def run(code, *arguments, **variables):
    env = {name: value for name, value in os.environ.items() if name != "LITEFUNC_FILTERS"} | variables
    return subprocess.run([sys.executable, "-c", code, *arguments], env=env, capture_output=True, text=True, timeout=60)


@pytest.mark.skipif(not os.environ.get("LITEFUNC_FILTERS"), reason="the filters are built with the image")
def test_the_service_gives_up_what_docker_forbids():
    keyctl = {"aarch64": 219, "x86_64": 250}[platform.machine()]
    code = f"""
import ctypes, errno, re
from pathlib import Path
from litefunc.sandbox import confine

def filters():
    return int(re.search(r"Seccomp_filters:\\s+(\\d+)", Path("/proc/self/status").read_text()).group(1))

libc = ctypes.CDLL(None, use_errno=True)
before = filters()
confine()
assert libc.syscall({keyctl}, 0, -3, 0) == -1 and ctypes.get_errno() == errno.EPERM, ctypes.get_errno()
assert libc.unshare(0x10000000) == 0, ctypes.get_errno()  # CLONE_NEWUSER, which bubblewrap needs
assert filters() == before + 1
"""
    done = run(code, LITEFUNC_FILTERS=os.environ["LITEFUNC_FILTERS"])
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize("content", [None, b"", b"1234567"], ids=["missing", "empty", "cut"])
def test_it_does_not_start_without_its_filter(tmp_path, content):
    filters, data = tmp_path / "filters", tmp_path / "data"
    filters.mkdir()
    if content is not None:
        (filters / "service.bpf").write_bytes(content)
    code = "from litefunc import main; main()"
    done = run(code, "token", "create", "x", LITEFUNC_FILTERS=str(filters), LITEFUNC_DATA=str(data), LANG="it_IT.UTF-8", LC_ALL="")
    assert done.returncode == 1 and "filtro" in done.stderr and "Traceback" not in done.stderr, done.stderr
    assert not (data / "tokens.json").exists()


def test_outside_docker_there_is_no_filter():
    code = """
from pathlib import Path
from litefunc import sandbox

def state():
    status = Path("/proc/self/status")
    return [line for line in status.read_text().splitlines() if line.startswith(("Seccomp", "NoNewPrivs"))] if status.exists() else []

before = state()
sandbox.confine()
assert sandbox.FILTERS is None and state() == before
"""
    done = run(code)
    assert done.returncode == 0, done.stderr
