"""CPU load, temperature and memory over time, for the charts on the settings screen.

A background task calls ``sample()`` every few seconds; the last 24 hours stay
in memory (a restart of the backend starts a new history). ``series()`` hands
out a time range, averaged down to a few hundred points for drawing.
"""

from __future__ import annotations

import math
import time
from collections import deque
from pathlib import Path

INTERVAL_S = 5
KEEP_S = 24 * 3600
MAX_POINTS = 360


def parse_cpu(text: str) -> tuple[int, int] | None:
    """First line of /proc/stat → (busy, total) jiffies, summed over all cores."""
    for line in text.splitlines():
        parts = line.split()
        if parts and parts[0] == "cpu":
            values = [int(v) for v in parts[1:9]]  # user nice system idle iowait irq softirq steal
            idle = values[3] + values[4]
            return sum(values) - idle, sum(values)
    return None


def parse_mem_percent(text: str) -> float | None:
    """/proc/meminfo → used memory in % (MemTotal − MemAvailable)."""
    mem = {}
    for line in text.splitlines():
        key, _, value = line.partition(":")
        if value.split():
            mem[key] = int(value.split()[0])
    total, available = mem.get("MemTotal"), mem.get("MemAvailable")
    if not total or available is None:
        return None
    return round((total - available) * 100 / total, 1)


def _read(path: Path) -> str | None:
    try:
        return path.read_text()
    except OSError:
        return None


class SystemHistory:
    def __init__(
        self,
        interval: float = INTERVAL_S,
        keep: float = KEEP_S,
        proc: Path = Path("/proc"),
        thermal: Path = Path("/sys/class/thermal/thermal_zone0/temp"),
    ):
        self.interval = interval
        self.samples: deque[tuple[float, float | None, float | None, float | None]] = deque(
            maxlen=int(keep // interval) + 1
        )
        self.proc = proc
        self.thermal = thermal
        self._cpu: tuple[int, int] | None = None

    def sample(self, now: float | None = None) -> None:
        """Read the current values and remember them (CPU % needs the previous reading)."""
        now = time.time() if now is None else now
        cpu = None
        counters = parse_cpu(_read(self.proc / "stat") or "")
        if counters and self._cpu:
            busy, total = counters[0] - self._cpu[0], counters[1] - self._cpu[1]
            if total > 0:
                cpu = round(max(0.0, min(100.0, busy * 100 / total)), 1)
        self._cpu = counters or self._cpu
        raw = (_read(self.thermal) or "").strip()
        temp = round(int(raw) / 1000, 1) if raw.isdigit() else None
        mem = parse_mem_percent(_read(self.proc / "meminfo") or "")
        self.samples.append((now, cpu, temp, mem))

    def latest_cpu(self) -> float | None:
        """CPU load in % (0–100, all cores together) from the last sample."""
        return self.samples[-1][1] if self.samples else None

    def series(self, seconds: float, now: float | None = None, max_points: int = MAX_POINTS) -> dict:
        """Samples of the last ``seconds``, averaged in groups to at most ``max_points``."""
        now = time.time() if now is None else now
        recent = [s for s in self.samples if s[0] >= now - seconds]
        group = max(1, math.ceil(seconds / self.interval / max_points))
        # groups on fixed time slots, so the chart does not jitter between refreshes
        step = self.interval * group
        chunks: dict[int, list] = {}
        for s in recent:
            chunks.setdefault(int(s[0] // step), []).append(s)
        points = []
        for chunk in chunks.values():
            row = [round(chunk[-1][0], 1)]
            for col in (1, 2, 3):
                values = [s[col] for s in chunk if s[col] is not None]
                row.append(round(sum(values) / len(values), 1) if values else None)
            points.append(row)
        return {
            "seconds": seconds,
            "now": round(now, 1),
            "step": step,
            "fields": ["t", "cpu", "temp", "mem"],
            "points": points,
        }
