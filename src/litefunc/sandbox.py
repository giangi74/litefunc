import ctypes
import errno
import os
from functools import cache
from pathlib import Path

from litefunc.i18n import t

FILTERS = Path(os.environ["LITEFUNC_FILTERS"]) if os.environ.get("LITEFUNC_FILTERS") else None  # only in the image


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
        raise SystemExit(t("cli.no_filter", reason=e.strerror)) from None
