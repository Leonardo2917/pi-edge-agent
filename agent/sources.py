"""Data sources. Each source returns a flat dict of readings.

`system` reads real health metrics of the device straight from /proc and
/sys (no extra libraries), so it works on any Raspberry Pi model.
`simulated` produces fake environment readings for demos.

To add your own sensor, write a class with `name` and `read()` and register
it in SOURCES.
"""

from __future__ import annotations

import math
import os
import random
import time
from typing import Protocol


class Source(Protocol):
    name: str

    def read(self) -> dict: ...


def _read(path: str) -> str | None:
    try:
        with open(path, encoding="ascii") as f:
            return f.read().strip()
    except OSError:
        return None


class SystemSource:
    """CPU temperature and load, memory, disk, uptime and Pi throttling flags."""

    name = "system"

    THERMAL = "/sys/class/thermal/thermal_zone0/temp"
    THROTTLED = "/sys/devices/platform/soc/soc:firmware/get_throttled"

    def __init__(self, proc: str = "/proc", disk_path: str = "/"):
        self.proc = proc
        self.disk_path = disk_path
        self._last_cpu: tuple[int, int] | None = None

    def _cpu_pct(self) -> float | None:
        line = (_read(f"{self.proc}/stat") or "").splitlines()[:1]
        if not line or not line[0].startswith("cpu "):
            return None
        values = [int(v) for v in line[0].split()[1:]]
        idle = values[3] + (values[4] if len(values) > 4 else 0)  # idle + iowait
        total = sum(values)
        prev, self._last_cpu = self._last_cpu, (idle, total)
        if prev is None or total == prev[1]:
            return None  # need two samples to compute usage
        return round(100 * (1 - (idle - prev[0]) / (total - prev[1])), 1)

    def _mem_used_pct(self) -> float | None:
        info: dict[str, int] = {}
        for line in (_read(f"{self.proc}/meminfo") or "").splitlines():
            key, _, rest = line.partition(":")
            if rest:
                info[key] = int(rest.split()[0])
        if "MemTotal" not in info or "MemAvailable" not in info:
            return None
        return round(100 * (1 - info["MemAvailable"] / info["MemTotal"]), 1)

    def _disk_used_pct(self) -> float | None:
        try:
            st = os.statvfs(self.disk_path)
        except OSError:
            return None
        total = st.f_blocks * st.f_frsize
        free = st.f_bavail * st.f_frsize
        return round(100 * (1 - free / total), 1) if total else None

    def read(self) -> dict:
        temp = _read(self.THERMAL)
        uptime = _read(f"{self.proc}/uptime")
        throttled = _read(self.THROTTLED)
        try:
            load_1m = round(os.getloadavg()[0], 2)
        except OSError:
            load_1m = None
        return {
            "cpu_temp_c": round(int(temp) / 1000, 1) if temp and temp.isdigit() else None,
            "cpu_pct": self._cpu_pct(),
            "load_1m": load_1m,
            "mem_used_pct": self._mem_used_pct(),
            "disk_used_pct": self._disk_used_pct(),
            "uptime_s": int(float(uptime.split()[0])) if uptime else None,
            # Raspberry Pi firmware flags: under-voltage, throttling... 0 means healthy
            "throttled": int(throttled, 16) if throttled else None,
        }


class SimulatedSource:
    """Fake temperature and humidity with a slow daily cycle and some noise."""

    name = "simulated"

    def __init__(self, seed: int | None = None):
        self.rng = random.Random(seed)

    def read(self) -> dict:
        cycle = math.sin(2 * math.pi * (time.time() % 86400) / 86400)
        return {
            "temperature_c": round(22 + 5 * cycle + self.rng.gauss(0, 0.3), 2),
            "humidity_pct": round(55 - 10 * cycle + self.rng.gauss(0, 1), 1),
        }


SOURCES = {
    "system": SystemSource,
    "simulated": SimulatedSource,
}


def build(names: tuple[str, ...]) -> list[Source]:
    return [SOURCES[n]() for n in names]
