"""CPU, memory and disk used by the service, including the functions it runs."""

import asyncio
import os
import shutil
import time
from collections import deque
from pathlib import Path

CGROUP = Path("/sys/fs/cgroup")  # here Linux counts what a container uses, processes already ended included
EVERY = 10  # seconds between two samples
KEPT = 360  # one hour


def _values(file: Path) -> dict[str, int]:
    return {key: int(value) for key, value in (line.split() for line in file.read_text().splitlines())}


def _size(*paths: Path) -> int:
    """Bytes taken on disk, without following links. The libraries share the files of uv's cache: each file counts once."""
    files = {}
    for path in paths:
        single = path.is_symlink() or path.is_file()  # os.walk would follow a link, if it starts from there
        # "" is the folder itself, which on Linux takes some room too
        for file in [path] if single else (Path(folder, name) for folder, _, names in os.walk(path) for name in ("", *names)):
            try:
                found = file.lstat()
            except OSError:  # deleted in the meantime, or closed by the code of a library
                continue
            files[found.st_dev, found.st_ino] = found.st_blocks * 512
    return sum(files.values())


def _existing(path: Path) -> Path:
    """The folder itself, or the closest one above it: it is on the disk where the folder will be."""
    return next(p for p in (path, *path.absolute().parents) if p.exists())


def _device(path: Path) -> int:
    """Which disk the folder is on."""
    return os.stat(path).st_dev


class Monitor:
    def __init__(self, data: Path, environments: Path):
        self.data, self.environments = data, environments
        # shortcut: in memory, so the hour starts again with the service; for longer periods, use a database
        self.samples = deque(maxlen=KEPT)
        self.available = (CGROUP / "memory.current").exists()
        self._previous = None  # when the CPU was read and how much had been used, in seconds

    def sample(self) -> None:
        if not self.available:
            return
        now, used = time.monotonic(), _values(CGROUP / "cpu.stat")["usage_usec"] / 1_000_000
        if self._previous:
            before, used_before = self._previous
            cpu = (used - used_before) / (now - before) / self._cores() * 100
            # like «docker stats»: without the file cache, which Linux gives back when it is needed
            memory = int((CGROUP / "memory.current").read_text()) - _values(CGROUP / "memory.stat")["inactive_file"]
            self.samples.append({"time": time.time(), "cpu": round(cpu, 1), "memory": max(memory, 0)})
        self._previous = now, used

    async def run(self) -> None:
        while True:
            self.sample()
            await asyncio.sleep(EVERY)

    def _cores(self) -> float:
        quota, period = (CGROUP / "cpu.max").read_text().split()
        return os.process_cpu_count() if quota == "max" else int(quota) / int(period)

    def memory_limit(self) -> int:
        limit = (CGROUP / "memory.max").read_text().strip()
        return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") if limit == "max" else int(limit)

    def live(self) -> dict:
        return {
            "available": self.available,
            "samples": list(self.samples),
            "cores": self._cores() if self.available else None,
            "memory_limit": self.memory_limit() if self.available else None,
        }

    def disk(self) -> list[dict]:
        """Slow with many libraries: it goes through every file."""
        parts = {
            "functions": [self.data / "projects", self.data / "deployments"],
            "log": [self.data / "calls.db"],
            "libraries": [self.environments],
        }
        found = []
        for name, paths in parts.items():
            disk = shutil.disk_usage(_existing(paths[0]))  # with Docker, data and libraries are on different disks
            used = _size(*(path.resolve() for path in paths))  # they can be links to another disk
            found.append({"name": name, "used": used, "free": disk.free, "total": disk.total})
        return found

    def free(self) -> list[dict]:
        """The room left on the disks, without going through the files. The libraries only if their disk is another one."""
        data, libraries = _existing(self.data), _existing(self.environments)
        disks = {"data": data} | ({"libraries": libraries} if _device(libraries) != _device(data) else {})
        found = []
        for name, folder in disks.items():
            disk = shutil.disk_usage(folder)
            found.append({"name": name, "free": disk.free, "total": disk.total})
        return found
