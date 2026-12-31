import errno
import os
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from functools import cache
from pathlib import Path

import pytest

from litefunc import sandbox
from litefunc.i18n import LANGUAGES, language

linux = pytest.mark.skipif(sys.platform != "linux", reason="Linux only")


def run(code, *arguments, **variables):
    """In a process of its own: a filter cannot be taken off."""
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


def test_the_box_works_under_the_filter_of_the_service(sandboxed):
    code = """
from litefunc import sandbox
sandbox.confine()
assert sandbox.isolation().active, sandbox.isolation()
"""
    done = run(code, LITEFUNC_FILTERS=os.environ["LITEFUNC_FILTERS"])
    assert done.returncode == 0, done.stderr


# 8 null bytes are an instruction, but not a filter: the kernel refuses it
@pytest.mark.parametrize("content", [None, b"", b"1234567", pytest.param(bytes(8), marks=linux)], ids=["missing", "empty", "cut", "refused"])
def test_it_does_not_start_without_its_filter(tmp_path, content):
    filters, data = tmp_path / "filters", tmp_path / "data"
    filters.mkdir()
    if content is not None:
        (filters / "service.bpf").write_bytes(content)
    code = "from litefunc import main; main()"
    done = run(code, "token", "create", "x", LITEFUNC_FILTERS=str(filters), LITEFUNC_DATA=str(data), LANG="it_IT.UTF-8", LC_ALL="")
    assert done.returncode == 1 and "filtro" in done.stderr and "Traceback" not in done.stderr, done.stderr
    assert content is not None or str(filters / "service.bpf") in done.stderr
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


SYSCALLS = {"aarch64": {"clone": 220}, "x86_64": {"clone": 56, "x32 unshare": 0x40000000 + 272}}.get(platform.machine(), {})
NEW_USER = 0x10000000  # CLONE_NEWUSER

# Python statements, with the names that `attempt` gives them
FORBIDDEN = {
    "read": "secret.read_text()",
    "truncate": "os.truncate(secret, 0)",
    "unlink": "secret.unlink()",
    "chmod": "secret.chmod(0o777)",
    "list": "os.listdir(secret.parent)",
    "write next to the code": "Path('x').write_text('')",
    "environ of a process": "Path(f'/proc/{victim}/environ').read_bytes()",
    "mem of a process": "open(f'/proc/{victim}/mem', 'rb')",
    "cwd of a process": "os.listdir(f'/proc/{victim}/cwd')",
    "file open in a process": "open(f'/proc/{victim}/fd/{descriptor}')",
    "kill": "os.kill(victim, signal.SIGKILL)",
    "prlimit": "resource.prlimit(victim, resource.RLIMIT_NOFILE, (9, 9))",
    "unshare": f"call(libc.unshare, {NEW_USER})",
    "clone": f"call(libc.syscall, {SYSCALLS.get('clone')}, {NEW_USER} | signal.SIGCHLD, 0, 0, 0, 0)",
}
YAMA = Path("/proc/sys/kernel/yama/ptrace_scope")  # above 0, as on Ubuntu, Linux refuses the memory of the others even without the box
# outside the box only root can do these
FORBIDDEN_ANYWAY = {
    "write in /": "Path('/x').write_text('')",
    "write in /usr": "Path('/usr/x').write_text('')",
    "write in /dev": "Path('/dev/x').write_text('')",
    "mount": "call(libc.mount, b'none', b'/tmp', b'tmpfs', 0, None)",
}


@pytest.fixture
def folders(tmp_path):
    """What a function sees, with its code inside a folder that it can write."""
    for name in ("exchange/code", "tmp"):
        (tmp_path / name).mkdir(parents=True)
    (tmp_path / "exchange/code/handler.py").write_text("the code")
    return tmp_path


def box(folders, env=None):
    code = folders / "exchange/code"
    paths = {"read": [Path(sys.prefix), code], "write": [folders / "exchange"], "temporary": folders / "tmp", "folder": code}
    return lambda *command: sandbox.boxed([*command], **paths, env=env or {})


def run_boxed(folders, *command, env=None):
    with box(folders, env)(*command) as (inside, options):
        return subprocess.run(inside, **options, capture_output=True, text=True, timeout=60)


@pytest.fixture
def secret(sandboxed):
    """A file of another project. Not in /tmp, which the box covers with its own even if it shows all the rest."""
    with tempfile.TemporaryDirectory(dir="/environments") as folder:
        file = Path(folder) / "v.env"
        file.write_text("the secret")
        yield file


@pytest.fixture
def victim(secret):
    """A process of the other project, with a secret in its variables and in a file that it keeps open."""
    with secret.open() as file:
        options = {"env": {"KEY": "the secret"}, "cwd": secret.parent, "pass_fds": [file.fileno()]}
        with subprocess.Popen([shutil.which("sleep"), "60"], **options) as process:
            process.descriptor = file.fileno()
            yield process
            process.kill()


def attempt(statement, secret, victim):
    """The code that tries a statement, and says whether it was refused."""
    return f"""
import ctypes, os, resource, signal
from pathlib import Path

libc = ctypes.CDLL(None, use_errno=True)
secret, victim, descriptor = Path({str(secret)!r}), {victim.pid}, {victim.descriptor}

def call(function, *arguments):
    if function(*arguments) == -1:
        raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))

try:
    {statement}
except OSError as e:
    print("refused", e)
else:
    print("done")
"""


@pytest.mark.parametrize("statement", [*FORBIDDEN.values(), *FORBIDDEN_ANYWAY.values()], ids=[*FORBIDDEN, *FORBIDDEN_ANYWAY])
def test_forbidden(statement, folders, secret, victim):
    code = attempt(statement, secret, victim)
    done = run_boxed(folders, sys.executable, "-c", code)
    assert done.stdout.startswith("refused"), done
    assert secret.read_text() == "the secret" and victim.poll() is None
    refused_anyway = statement == FORBIDDEN["mem of a process"] and YAMA.exists() and YAMA.read_text().strip() != "0"
    if statement in FORBIDDEN.values() and not refused_anyway:  # without the box it is possible, or the test would prove nothing
        done = subprocess.run([sys.executable, "-c", code], cwd=folders / "exchange/code", capture_output=True, text=True, timeout=60)
        assert "done" in done.stdout, done


def test_the_box_shows_nothing_else(sandboxed, folders):
    expected = {"bin", "dev", "etc", "lib", "lib64", "proc", "sbin", "tmp", "usr", Path(sys.prefix).parts[1], folders.parts[1]}
    done = run_boxed(folders, sys.executable, "-c", "import os; print(*os.listdir('/'))")
    assert set(done.stdout.split()) == expected, done


def test_a_session_of_its_own(sandboxed, folders):
    done = run_boxed(folders, sys.executable, "-c", "import os; print(os.getsid(0))")
    assert done.stdout == "1\n", done  # 0 is a session outside the box: its terminal would be open to the function


@pytest.mark.skipif("x32 unshare" not in SYSCALLS, reason="a format of Intel and AMD")
def test_x32_calls_are_refused(folders, secret, victim):
    code = attempt(f"call(libc.syscall, {SYSCALLS.get('x32 unshare')}, {NEW_USER})", secret, victim)
    done = run_boxed(folders, sys.executable, "-c", code)
    # by the filter: a kernel without this format refuses too, but with ENOSYS
    assert done.stdout.startswith(f"refused [Errno {errno.EPERM}]") or done.returncode == 128 + signal.SIGSYS, done


def test_allowed(sandboxed, folders):
    code = f"""
import multiprocessing, os, sqlite3, ssl, subprocess, sys, tempfile
from pathlib import Path
from zoneinfo import ZoneInfo

assert Path("handler.py").read_text() == Path({str(folders / "exchange/code/handler.py")!r}).read_text() == "the code"
Path({str(folders / "exchange/result")!r}).write_text("the result")
Path("/tmp/x").write_text("temporary")
assert tempfile.gettempdir() == os.path.expanduser("~") == "/tmp"
subprocess.run([sys.executable, "-c", ""], check=True)
for method in ("fork", "spawn"):
    with multiprocessing.get_context(method).Pool(2) as pool:
        assert pool.map(abs, [-1, -2]) == [1, 2]
with sqlite3.connect("/tmp/data.db") as db:
    db.execute("CREATE TABLE t (x)")
ZoneInfo("Europe/Rome")
assert ssl.create_default_context().get_ca_certs()
"""
    # not the environment of the service: it looks for /app/src, which is not in the box, and from Python 3.15 it says so
    done = run_boxed(folders, os.path.realpath(sys.executable), "-c", code)
    assert done.returncode == 0 and not done.stderr, done.stderr
    assert (folders / "exchange/result").read_text() == "the result" and (folders / "tmp/x").read_text() == "temporary"


@pytest.mark.parametrize("killed", [False, True])
def test_nothing_is_left_running(killed, sandboxed, folders):
    marker = str(folders)  # among the arguments of the child, to find it from outside

    def left():
        found = []
        for file in Path("/proc").glob("[0-9]*/cmdline"):
            try:
                found += [file] if marker.encode() in file.read_bytes().split(b"\0") else []
            except OSError:  # it has just ended
                pass
        return found

    child = [sys.executable, "-c", "import time; time.sleep(60)", marker]
    code = f"""
import subprocess
subprocess.Popen({child}, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print("started", flush=True)
input()
"""
    with box(folders)(sys.executable, "-c", code) as (command, options):
        with subprocess.Popen(command, **options, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
            assert process.stdout.readline() == b"started\n" and left()
            process.kill() if killed else process.communicate(b"\n")
    end = time.monotonic() + 1
    while left() and time.monotonic() < end:
        time.sleep(0.02)
    assert not left()


def test_shared_memory_has_a_limit(sandboxed, folders):
    code = "import sys; open('/dev/shm/x', 'wb').write(bytes(int(sys.argv[1]) << 20))"
    assert run_boxed(folders, sys.executable, "-c", code, "60").returncode == 0
    assert f"[Errno {errno.ENOSPC}]" in run_boxed(folders, sys.executable, "-c", code, "80").stderr


def test_the_variables_are_only_inside(sandboxed, folders, monkeypatch):
    monkeypatch.setenv("OF_THE_SERVICE", "x")
    env = {"PATH": os.environ["PATH"], "KEY": "the value", "HOME": "/elsewhere"}
    with box(folders, env)("env") as (command, options):
        assert "the value" not in f"{command}{options}" and options["env"] == {"PATH": os.environ["PATH"]}
    said = dict(line.split("=", 1) for line in run_boxed(folders, "env", env=env).stdout.splitlines())
    assert said == env | {"TMPDIR": "/tmp", "PWD": str(folders / "exchange/code")}


def test_preload_acts_only_inside(sandboxed, folders):
    done = run_boxed(folders, "true", env={"PATH": os.environ["PATH"], "LD_PRELOAD": "/missing.so"})
    assert done.returncode == 0 and done.stderr.count("/missing.so") == 1, done.stderr  # `true` complains, bwrap does not


@pytest.mark.parametrize("env", [{"K": "x\0--ro-bind\0/data\0/data"}, {"K\0--ro-bind\0/data\0/data": "x"}], ids=["value", "name"])
def test_a_null_character_is_refused(sandboxed, folders, env):
    with pytest.raises(ValueError, match="null byte"):
        run_boxed(folders, "true", env=env)


def test_the_files_are_closed(sandboxed, folders):
    before = os.listdir("/proc/self/fd")
    with box(folders)("true") as (_, options):
        assert len(options["pass_fds"]) == 2
    with pytest.raises(RuntimeError), box(folders)("true"):
        raise RuntimeError
    assert os.listdir("/proc/self/fd") == before


def test_without_isolation_the_command_stays_as_it_is(folders, monkeypatch):
    monkeypatch.setattr(sandbox, "isolation", lambda: sandbox.Isolation(False, "outside"))
    with box(folders, {"KEY": "x"})("true") as (command, options):
        temporary = str(folders / "tmp")
        assert command == ["true"] and options["env"] == {"HOME": temporary, "TMPDIR": temporary, "KEY": "x"}
    code = "import os; print(os.environ['HOME'], os.path.samefile('.', os.environ['CODE']))"
    done = run_boxed(folders, sys.executable, "-c", code, env={"HOME": "/elsewhere", "CODE": str(folders / "exchange/code")})
    assert done.stdout == "/elsewhere True\n", done.stderr


@pytest.fixture
def bwrap(tmp_path, monkeypatch):
    """Puts a script in place of bwrap, with a filter that nobody reads. The check runs every time."""
    monkeypatch.setattr(sandbox, "check", sandbox.check.__wrapped__)
    monkeypatch.setattr(sandbox, "FILTERS", tmp_path)
    monkeypatch.setattr(sandbox, "UBUNTU", tmp_path / "ubuntu")
    (tmp_path / "function.bpf").touch()
    (tmp_path / "bin").mkdir()
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:/usr/bin:/bin")

    def write(script):
        (tmp_path / "bin/bwrap").write_text(f"#!/bin/sh\n{script}\n")
        (tmp_path / "bin/bwrap").chmod(0o755)

    return write


def test_outside_the_image(tmp_path, monkeypatch, bwrap):
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    assert sandbox.isolation() == sandbox.Isolation(False, "outside")
    bwrap("exit 1")
    monkeypatch.setattr(sandbox, "FILTERS", None)
    assert sandbox.isolation() == sandbox.Isolation(False, "outside")


@linux
def test_reasons(tmp_path, monkeypatch, bwrap):
    bwrap("echo 'bwrap: not allowed' >&2; exit 1")
    assert sandbox.isolation() == sandbox.Isolation(False, "refused", "bwrap: not allowed")
    (tmp_path / "ubuntu").write_text("0\n")
    assert sandbox.isolation().reason == "refused"
    (tmp_path / "ubuntu").write_text("1\n")
    assert sandbox.isolation() == sandbox.Isolation(False, "ubuntu", "bwrap: not allowed")
    (tmp_path / "ubuntu").unlink()
    bwrap("yes | head -c 1000000 >&2; exit 1")
    assert len(sandbox.isolation().detail) < 1000
    bwrap("kill -9 $$")
    assert sandbox.isolation() == sandbox.Isolation(False, "refused")
    (tmp_path / "function.bpf").unlink()
    assert "function.bpf" in sandbox.isolation().detail
    (tmp_path / "function.bpf").touch()
    monkeypatch.setattr(sandbox, "TIME_LIMIT", 0.2)
    check = sandbox.check
    for script, key in {"exec sleep 60": "isolation.timeout", 'shift 4; exec "$@"': "isolation.visible"}.items():  # the last hides nothing
        bwrap(script)
        monkeypatch.setattr(sandbox, "check", cache(check))  # it runs once, for readers of every language
        for code in LANGUAGES:
            language.set(code)
            assert sandbox.isolation() == sandbox.Isolation(False, "refused", LANGUAGES[code][key])
