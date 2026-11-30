"""CPU load, temperature and memory over time, for the charts on the settings screen.

A background task calls ``sample()`` every few seconds. Every sample is appended
to a CSV file (``t,cpu,temp,mem``; empty = unknown), so the history survives
restarts. Samples older than ``keep`` (one week) are dropped: in memory and, about
once an hour, by rewriting the file. ``series()`` hands out a time range,
averaged down to a few hundred points for drawing.
"""

from __future__ import annotations

import logging
import math
import os
import threading
import time
from array import array
from bisect import bisect_left
from pathlib import Path

log = logging.getLogger(__name__)

HISTORY_FILE = "system-history.csv"  # next to the photos folder (/var/lib/photobox)
INTERVAL_S = 5
KEEP_S = 7 * 24 * 3600
PRUNE_EVERY_S = 3600  # rewrite the file when this much is overdue
MAX_POINTS = 360
NAN = float("nan")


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


def _cell(value: float | None) -> str:
    return "" if value is None else f"{value:.1f}"


def _value(cell: str) -> float:
    return float(cell) if cell else NAN


class SystemHistory:
    def __init__(
        self,
        file: Path | None = None,
        interval: float = INTERVAL_S,
        keep: float = KEEP_S,
        proc: Path = Path("/proc"),
        thermal: Path = Path("/sys/class/thermal/thermal_zone0/temp"),
    ):
        self.file = file
        self.interval = interval
        self.keep = keep
        self.proc = proc
        self.thermal = thermal
        # one array per column (compact: a week of samples is ~2.5 MB); NaN = unknown
        self.t = array("d")
        self.values = (array("f"), array("f"), array("f"))  # cpu %, temp °C, mem %
        self._lock = threading.Lock()  # sample() runs in a worker thread
        self._cpu: tuple[int, int] | None = None

    # ------------------------------------------------------------ storage

    def load(self, now: float | None = None) -> None:
        """Read the file from earlier runs (only the last ``keep`` seconds)."""
        if not self.file:
            return
        now = time.time() if now is None else now
        text = _read(self.file) or ""
        with self._lock:
            for line in text.splitlines():
                cells = line.split(",")
                try:
                    if len(cells) != 4:
                        raise ValueError
                    t = float(cells[0])
                    row = [_value(c) for c in cells[1:]]
                except ValueError:
                    continue  # a broken line (e.g. power cut while writing)
                if now - self.keep <= t <= now and (not self.t or t > self.t[-1]):
                    self.t.append(t)
                    for column, v in zip(self.values, row):
                        column.append(v)
        log.info("System history: %d samples loaded from %s", len(self.t), self.file)
        self._rewrite()

    def _rewrite(self) -> None:
        """Write the file anew with what is in memory (drops old and broken lines)."""
        if not self.file:
            return
        with self._lock:
            lines = [
                ",".join([f"{t:.1f}"] + [_cell(None if math.isnan(c[i]) else c[i]) for c in self.values])
                for i, t in enumerate(self.t)
            ]
        tmp = self.file.with_name(f".{self.file.name}.tmp")
        try:
            tmp.write_text("".join(line + "\n" for line in lines))
            os.replace(tmp, self.file)
        except OSError as err:
            log.error("Could not write %s: %s", self.file, err)

    def _append(self, t: float, row: tuple[float | None, ...]) -> None:
        if not self.file:
            return
        try:
            with self.file.open("a") as f:
                f.write(",".join([f"{t:.1f}"] + [_cell(v) for v in row]) + "\n")
        except OSError as err:
            log.error("Could not write %s: %s", self.file, err)

    def _prune(self, now: float) -> None:
        """Drop samples older than ``keep``; rewrite the file about once an hour."""
        with self._lock:
            if not self.t or self.t[0] >= now - self.keep - PRUNE_EVERY_S:
                return
            cut = bisect_left(self.t, now - self.keep)
            del self.t[:cut]
            for column in self.values:
                del column[:cut]
        self._rewrite()

    # ------------------------------------------------------------ sampling

    def sample(self, now: float | None = None) -> None:
        """Read the current values, remember and store them (CPU % needs the previous reading)."""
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
        row = (cpu, temp, mem)

        with self._lock:
            # the clock went back (no time from the internet yet): forget the "future"
            clock_back = bool(self.t) and now <= self.t[-1]
            if clock_back:
                cut = bisect_left(self.t, now)
                del self.t[cut:]
                for column in self.values:
                    del column[cut:]
            self.t.append(now)
            for column, v in zip(self.values, row):
                column.append(NAN if v is None else v)
        if clock_back:
            self._rewrite()
        else:
            self._append(now, row)
        self._prune(now)

    def latest_cpu(self) -> float | None:
        """CPU load in % (0–100, all cores together) from the last sample."""
        with self._lock:
            if not self.t or math.isnan(self.values[0][-1]):
                return None
            return round(self.values[0][-1], 1)

    def series(self, seconds: float, now: float | None = None, max_points: int = MAX_POINTS) -> dict:
        """Samples of the last ``seconds``, averaged in groups to at most ``max_points``."""
        now = time.time() if now is None else now
        group = max(1, math.ceil(seconds / self.interval / max_points))
        # groups on fixed time slots, so the chart does not jitter between refreshes
        step = self.interval * group
        with self._lock:
            start = bisect_left(self.t, now - seconds)
            times = self.t[start:]
            columns = [column[start:] for column in self.values]
        # one pass: sums and counts per time slot (NaN != NaN skips unknown values)
        points = []
        slot = None
        last = 0.0
        sums = [0.0, 0.0, 0.0]
        counts = [0, 0, 0]

        def flush():
            points.append([round(last, 1)] + [round(sums[k] / counts[k], 1) if counts[k] else None for k in range(3)])

        for t, a, b, c in zip(times, *columns):
            s = int(t // step)
            if s != slot:
                if slot is not None:
                    flush()
                slot, sums, counts = s, [0.0, 0.0, 0.0], [0, 0, 0]
            last = t
            if a == a:
                sums[0] += a
                counts[0] += 1
            if b == b:
                sums[1] += b
                counts[1] += 1
            if c == c:
                sums[2] += c
                counts[2] += 1
        if slot is not None:
            flush()
        return {
            "seconds": seconds,
            "now": round(now, 1),
            "step": step,
            "fields": ["t", "cpu", "temp", "mem"],
            "points": points,
        }
