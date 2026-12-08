"""Cheap resource metrics read from /proc and /sys (no psutil)."""

from __future__ import annotations

import glob
import os
import resource
import time


class Ewma:
    def __init__(self, alpha: float = 0.2):
        self.alpha = alpha
        self.value: float | None = None

    def add(self, x: float) -> None:
        self.value = x if self.value is None else self.value + self.alpha * (x - self.value)

    def get(self, default: float = 0.0) -> float:
        return default if self.value is None else self.value


class RateCounter:
    """Events per second over the last window."""

    def __init__(self):
        self.count = 0
        self.bytes = 0
        self.t0 = time.monotonic()
        self.rate = 0.0
        self.bps = 0.0

    def add(self, nbytes: int = 0) -> None:
        self.count += 1
        self.bytes += nbytes

    def roll(self) -> None:
        now = time.monotonic()
        dt = max(1e-3, now - self.t0)
        self.rate = self.count / dt
        self.bps = self.bytes * 8 / dt
        self.count = self.bytes = 0
        self.t0 = now


class SystemMetrics:
    def __init__(self):
        self._proc_t = time.monotonic()
        self._proc_cpu = self._self_cpu()
        self._stat = self._read_stat()
        self.thermal = sorted(glob.glob("/sys/class/thermal/thermal_zone*/temp"))
        self.battery = sorted(glob.glob("/sys/class/power_supply/*/capacity"))

    @staticmethod
    def _self_cpu() -> float:
        r = resource.getrusage(resource.RUSAGE_SELF)
        return r.ru_utime + r.ru_stime

    @staticmethod
    def _read_stat():
        try:
            with open("/proc/stat") as f:
                parts = f.readline().split()[1:]
            vals = [int(x) for x in parts]
            idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
            return sum(vals), idle
        except OSError:
            return None

    @staticmethod
    def _read_first(path: str) -> str | None:
        try:
            with open(path) as f:
                return f.read().strip()
        except OSError:
            return None

    def sample(self) -> dict:
        now = time.monotonic()
        cpu = self._self_cpu()
        dt = max(1e-3, now - self._proc_t)
        ncpu = os.cpu_count() or 1
        out = {
            # % of ONE core (100 = one core fully busy)
            "server_cpu": round((cpu - self._proc_cpu) / dt * 100.0, 1),
            "ncpu": ncpu,
        }
        self._proc_t, self._proc_cpu = now, cpu
        st = self._read_stat()
        if st and self._stat:
            dtot, didle = st[0] - self._stat[0], st[1] - self._stat[1]
            out["system_cpu"] = round(100.0 * (1 - didle / dtot), 1) if dtot > 0 else 0.0
        self._stat = st
        try:
            out["load"] = round(os.getloadavg()[0], 2)
        except OSError:
            pass
        temps = []
        for p in self.thermal:
            v = self._read_first(p)
            if v and v.lstrip("-").isdigit():
                temps.append(int(v) / 1000.0)
        if temps:
            out["temp_c"] = round(max(temps), 1)
        for p in self.battery:
            v = self._read_first(p)
            if v and v.isdigit():
                out["battery"] = int(v)
                break
        statm = self._read_first("/proc/self/statm")
        if statm:
            out["rss_mb"] = round(int(statm.split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1048576, 1)
        mem = self._read_first("/proc/meminfo")
        if mem:
            for line in mem.splitlines():
                if line.startswith("MemAvailable:"):
                    out["mem_avail_mb"] = int(line.split()[1]) // 1024
                    break
        return out
