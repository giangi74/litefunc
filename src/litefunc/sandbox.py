import ctypes
import errno
import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path

from litefunc.i18n import DEFAULT, LANGUAGES, t

FILTERS = Path(os.environ["LITEFUNC_FILTERS"]) if os.environ.get("LITEFUNC_FILTERS") else None  # only in the image
UBUNTU = Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns")  # at 1, Ubuntu forbids the box
TIME_LIMIT = 30  # seconds for the check of the box, which takes a few milliseconds

BOX = """
--unshare-user --unshare-all --share-net --die-with-parent --new-session --clearenv
--ro-bind /usr /usr --ro-bind /etc /etc --symlink usr/lib /lib --symlink usr/lib64 /lib64 --symlink usr/bin /bin --symlink usr/sbin /sbin
--ro-bind /proc /proc --dev /dev --size 67108864 --tmpfs /dev/shm --remount-ro /dev
""".split()


class _Program(ctypes.Structure):  # struct sock_fprog
    _fields_ = [("length", ctypes.c_ushort), ("instructions", ctypes.c_void_p)]


@cache
def confine() -> None:
    """Puts the service, and all that it starts, under the filter that Docker was told not to apply. SystemExit if it cannot."""
    if FILTERS is None:
        return
    try:
        code = (FILTERS / "service.bpf").read_bytes()
        if not code or len(code) % 8:  # 8 bytes each instruction
            raise OSError(errno.EINVAL, os.strerror(errno.EINVAL))
        buffer = ctypes.create_string_buffer(code, len(code))
        program = _Program(len(code) // 8, ctypes.addressof(buffer))
        libc = ctypes.CDLL(None, use_errno=True)
        # PR_SET_NO_NEW_PRIVS, without which only root may set a filter; then PR_SET_SECCOMP, SECCOMP_MODE_FILTER
        if libc.prctl(38, 1, 0, 0, 0) or libc.prctl(22, 2, ctypes.byref(program), 0, 0):
            raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))
    except OSError as e:
        raise SystemExit(t("cli.no_filter", reason=e)) from None


@dataclass(frozen=True)
class Isolation:
    active: bool
    reason: str | None = None  # "outside", "ubuntu" or "refused"
    detail: str = ""  # what bwrap said when it refused, or what went wrong with the check


def isolation(engine: Isolation | None = None) -> Isolation:
    """
    Whether the box works on this server, in the language of whoever asks. If it does not for the engine, which leaves
    its own answer on the disk, that comes first.
    """
    found = check() if engine is None or engine.active else engine
    return replace(found, detail=t(found.detail)) if found.detail in LANGUAGES[DEFAULT] else found


@cache
def check() -> Isolation:
    """Runs once. A command in the box must read a file, and not find another one that exists. `detail` can be the key of a text."""
    if FILTERS is None or not shutil.which("bwrap"):
        return Isolation(False, "outside")
    try:
        with tempfile.TemporaryDirectory() as name:
            allowed, other, temporary = folders = [Path(name).resolve() / n for n in ("allowed", "other", "tmp")]
            for folder in folders:
                folder.mkdir()
                (folder / "x").touch()
            check = ["/bin/sh", "-c", 'cat "$0" && [ ! -e "$1" ]', str(allowed / "x"), str(other / "x")]
            with _box(check, read=[allowed], write=[], temporary=temporary, folder=allowed, env={}) as (command, options):
                done = subprocess.run(command, **options, capture_output=True, stdin=subprocess.DEVNULL, timeout=TIME_LIMIT)
        if done.returncode == 0:
            return Isolation(True)
        # bwrap always says why it fails: 1 without a word means that the other file was there
        detail = "isolation.visible" if done.returncode == 1 and not done.stderr else done.stderr.decode(errors="replace")
    except subprocess.TimeoutExpired:
        detail = "isolation.timeout"
    except OSError as e:
        detail = str(e)
    try:
        ubuntu = UBUNTU.read_text().strip() == "1"
    except OSError:  # not Ubuntu
        ubuntu = False
    return Isolation(False, "ubuntu" if ubuntu else "refused", detail.rstrip()[:500])


@contextmanager
def boxed(
    command: list[str], *, read: Iterable[Path], write: Iterable[Path], temporary: Path, folder: Path, env: dict[str, str]
) -> Iterator[tuple[list[str], dict]]:
    """What to run, and the options for subprocess (env, cwd, pass_fds). Without isolation, the command as it is.

    The paths are absolute. The process must be started inside the `with`, and only once: it reads files that close at the end.
    """
    if isolation().active:
        with _box(command, read=read, write=write, temporary=temporary, folder=folder, env=env) as started:
            yield started
    else:
        yield command, {"env": {"HOME": str(temporary), "TMPDIR": str(temporary)} | env, "cwd": folder, "pass_fds": ()}


@contextmanager
def _box(
    command: list[str], *, read: Iterable[Path], write: Iterable[Path], temporary: Path, folder: Path, env: dict[str, str]
) -> Iterator[tuple[list[str], dict]]:
    # each folder covers what is already there: /tmp goes first, or it would hide those that are in it,
    # and the read-only ones go last, to stay such also inside one that can be written
    arguments = [*BOX, "--bind", temporary, "/tmp"]
    for path in write:
        arguments += ["--bind", path, path]
    for path in read:
        arguments += ["--ro-bind", path, path]
    arguments += ["--remount-ro", "/"]
    for name, value in ({"HOME": "/tmp", "TMPDIR": "/tmp"} | env).items():
        arguments += ["--setenv", name, value]
    encoded = [os.fsencode(argument) for argument in [*arguments, "--chdir", folder]]
    if any(b"\0" in argument for argument in encoded):  # what follows it would be another option, such as one more folder
        raise ValueError("embedded null byte")
    # in memory, and not among the arguments of the command, which every process can read
    with open(os.memfd_create("box"), "wb") as options, (FILTERS / "function.bpf").open("rb") as code:
        options.write(b"".join(argument + b"\0" for argument in encoded))
        options.seek(0)
        files = (options.fileno(), code.fileno())
        # the variables of the function do not touch bwrap, which is still outside: LD_PRELOAD would run code there
        outside = {"env": {"PATH": os.environ.get("PATH", os.defpath)}, "cwd": "/", "pass_fds": files}
        yield ["bwrap", "--args", str(files[0]), "--seccomp", str(files[1]), *command], outside
