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
    """Bytes taken on disk. The libraries are links to the files of uv's cache: each file counts once."""
    files = {}
    for path in paths:
        for file in [path] if path.is_file() else (Path(folder, name) for folder, _, names in os.walk(path) for name in names):
            try:
                found = file.lstat()
            except FileNotFoundError:  # deleted in the meantime
                continue
            files[found.st_dev, found.st_ino] = found.st_blocks * 512
    return sum(files.values())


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

    def _memory_limit(self) -> int:
        limit = (CGROUP / "memory.max").read_text().strip()
        return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") if limit == "max" else int(limit)

    def live(self) -> dict:
        return {
            "available": self.available,
            "samples": list(self.samples),
            "cores": self._cores() if self.available else None,
            "memory_limit": self._memory_limit() if self.available else None,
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
            existing = next(p for p in (paths[0], *paths[0].absolute().parents) if p.exists())
            disk = shutil.disk_usage(existing)  # with Docker, data and libraries are on different disks
            found.append({"name": name, "used": _size(*paths), "free": disk.free, "total": disk.total})
        return found
