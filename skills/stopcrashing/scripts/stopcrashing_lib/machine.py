"""Reads what the machine is doing: memory, swap, disk, heat and processes.

macOS and Linux only. No third-party packages.
"""

import ctypes
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Set, Tuple

GB = 1024 ** 3
IS_MAC = sys.platform == "darwin"

OK, TIGHT, CRITICAL = "ok", "tight", "critical"


class Unreadable(OSError):
    """The system did not answer, which can happen when it is badly overloaded."""


@dataclass
class Proc:
    pid: int
    ppid: int
    pgid: int
    start: str  # opaque; tells a live process from a reused pid
    stopped: bool
    mem: int  # bytes
    cpu_seconds: float
    name: str
    cores: float = 0.0  # filled in by measure_cores


@dataclass
class Sample:
    time: float
    total: int
    available: int
    swap_used: int
    swap_room: int  # how much more the system could swap out
    disk_free: int
    disk_total: int
    cores: int
    pressure: str = OK  # the operating system's own opinion of memory
    heat: str = OK
    procs: Dict[int, Proc] = field(default_factory=dict)

    @property
    def level(self) -> str:
        return self.judge()[0]

    @property
    def problem(self) -> str:
        """What is wrong: "memory", "disk", "heat", or "" when nothing is."""
        return self.judge()[1]

    def judge(self) -> Tuple[str, str]:
        disk_stop = min(2 * GB, self.disk_total * 0.02)
        disk_low = min(5 * GB, self.disk_total * 0.05)
        if self.pressure == CRITICAL:
            return CRITICAL, "memory"
        if self.disk_free < disk_stop:
            return CRITICAL, "disk"
        if self.heat == CRITICAL:
            return CRITICAL, "heat"
        if self.pressure == TIGHT:
            return TIGHT, "memory"
        if self.disk_free < disk_low:
            return TIGHT, "disk"
        if self.heat == TIGHT:
            return TIGHT, "heat"
        return OK, ""


def read(path: str) -> str:
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def output(*argv: str) -> str:
    try:
        return subprocess.run(
            argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=20,
            env={**os.environ, "LC_ALL": "C"},
        ).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired):
        return ""


def take_sample() -> Sample:
    return _mac_sample() if IS_MAC else _linux_sample()


def boot_time() -> float:
    if IS_MAC:
        match = re.search(r"sec = (\d+)", output("sysctl", "-n", "kern.boottime"))
    else:
        match = re.search(r"^btime (\d+)", read("/proc/stat"), re.M)
    return float(match.group(1)) if match else 0.0


# --- macOS -----------------------------------------------------------------


class _RusageInfo(ctypes.Structure):
    # rusage_info_v4 from <sys/resource.h>: a 16-byte uuid, then 64-bit counters.
    # Counter 7 is ri_phys_footprint. The tail is padding.
    _fields_ = [("uuid", ctypes.c_uint8 * 16), ("counters", ctypes.c_uint64 * 48)]


_libproc = None


def _mac_footprint(pid: int) -> Optional[int]:
    """The "Memory" number from Activity Monitor.

    Resident size leaves out compressed and swapped pages, which on a busy Mac
    can be most of a process. Only works for the user's own processes.
    """
    global _libproc
    if _libproc is None:
        _libproc = ctypes.CDLL("/usr/lib/libproc.dylib")
    info = _RusageInfo()
    if _libproc.proc_pid_rusage(pid, 4, ctypes.byref(info)) != 0:
        return None
    return info.counters[7]


def _mac_sample() -> Sample:
    stats = output("vm_stat")
    page = int((re.search(r"page size of (\d+)", stats) or [0, 16384])[1])
    pages = {k: int(v) for k, v in re.findall(r'^"?([^":]+)"?:\s+(\d+)\.', stats, re.M)}

    names = ["hw.memsize", "kern.memorystatus_vm_pressure_level", "vm.swapusage"]
    values = output("sysctl", "-n", *names).splitlines()
    if not pages or len(values) < 3:
        raise Unreadable("macOS did not answer in time")
    total, os_level, swap = int(values[0]), int(values[1]), values[2]
    swap_mb = dict(re.findall(r"(\w+) = ([\d.]+)M", swap))
    swap_used = int(float(swap_mb.get("used", 0)) * 1024 ** 2)
    swap_free = int(float(swap_mb.get("free", 0)) * 1024 ** 2)

    # Same sum Activity Monitor shows as "Memory Used".
    used = page * (
        pages.get("Anonymous pages", 0)
        - pages.get("Pages purgeable", 0)
        + pages.get("Pages wired down", 0)
        + pages.get("Pages occupied by compressor", 0)
    )
    available = max(0, total - used)

    # 1 normal, 2 warning, 4 critical.
    pressure = CRITICAL if os_level >= 4 else TIGHT if os_level >= 2 else OK
    if pressure == OK and available < total * 0.04:
        pressure = TIGHT

    # 0 nominal, 1 moderate, 2 heavy, 3 trapping, 4 sleeping.
    words = output("notifyutil", "-g", "com.apple.system.thermalpressurelevel").split()
    heat_level = int(words[-1]) if words and words[-1].isdigit() else 0
    heat = CRITICAL if heat_level >= 3 else TIGHT if heat_level == 2 else OK

    # Swap files live on the data volume and grow until the disk is full.
    data = "/System/Volumes/Data"
    disk = shutil.disk_usage(data if os.path.isdir(data) else "/")
    return Sample(
        time=time.time(), total=total, available=available,
        swap_used=swap_used, swap_room=swap_free + disk.free,
        disk_free=disk.free, disk_total=disk.total,
        cores=os.cpu_count() or 1, pressure=pressure, heat=heat, procs=_mac_procs(),
    )


def _mac_procs() -> Dict[int, Proc]:
    procs = {}
    rows = output("ps", "-axo", "pid=,ppid=,pgid=,stat=,rss=,time=,lstart=,comm=")
    for row in rows.splitlines():
        parts = row.split(None, 11)
        if len(parts) < 12:
            continue
        pid = int(parts[0])
        mem = _mac_footprint(pid)
        procs[pid] = Proc(
            pid=pid, ppid=int(parts[1]), pgid=int(parts[2]), start=" ".join(parts[6:11]),
            stopped=parts[3].startswith("T"),
            mem=int(parts[4]) * 1024 if mem is None else mem,
            cpu_seconds=_clock_seconds(parts[5]), name=parts[11].strip(),
        )
    return procs


def _clock_seconds(text: str) -> float:
    """ps prints CPU time as [[dd-]hh:]mm:ss.cc."""
    days, _, clock = text.rpartition("-")
    seconds = 0.0
    for part in clock.split(":"):
        seconds = seconds * 60 + float(part)
    return seconds + int(days or 0) * 86400


# --- Linux -----------------------------------------------------------------


def _linux_sample() -> Sample:
    info = {k: int(v) * 1024 for k, v in re.findall(r"^(\w+):\s+(\d+) kB", read("/proc/meminfo"), re.M)}
    total, available = info["MemTotal"], info.get("MemAvailable", info["MemFree"])
    swap_room = info.get("SwapFree", 0)
    swap_used = info.get("SwapTotal", 0) - swap_room
    cores = len(os.sched_getaffinity(0))

    # Inside a container the limit that kills you is the cgroup's, not the host's.
    group = "/sys/fs/cgroup"
    limit = read(f"{group}/memory.max").strip()
    if limit.isdigit() and int(limit) < total:
        total = int(limit)
        cache = re.search(r"^inactive_file (\d+)", read(f"{group}/memory.stat"), re.M)
        used = int(read(f"{group}/memory.current") or 0) - (int(cache.group(1)) if cache else 0)
        available = max(0, min(available, total - used))
        swap_limit = read(f"{group}/memory.swap.max").strip()
        if swap_limit.isdigit():
            swap_used = int(read(f"{group}/memory.swap.current") or 0)
            swap_room = min(swap_room, max(0, int(swap_limit) - swap_used))
    quota = read(f"{group}/cpu.max").split()
    if len(quota) == 2 and quota[0].isdigit():
        cores = max(1, min(cores, round(int(quota[0]) / int(quota[1]))))

    # PSI: the share of the last 10 seconds that work was stalled waiting for memory.
    psi = read(f"{group}/memory.pressure") or read("/proc/pressure/memory")
    stall = {k: float(v) for k, v in re.findall(r"^(some|full) avg10=([\d.]+)", psi, re.M)}
    pressure = OK
    if available < total * 0.06 or stall.get("full", 0) > 25:
        pressure = CRITICAL
    elif available < total * 0.10 or stall.get("some", 0) > 20:
        pressure = TIGHT

    disk = shutil.disk_usage(os.path.expanduser("~"))
    return Sample(
        time=time.time(), total=total, available=available,
        swap_used=swap_used, swap_room=swap_room,
        disk_free=disk.free, disk_total=disk.total,
        cores=cores, pressure=pressure, procs=_linux_procs(),
    )


def _linux_procs() -> Dict[int, Proc]:
    ticks, page = os.sysconf("SC_CLK_TCK"), os.sysconf("SC_PAGE_SIZE")
    procs = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        # The name is in parentheses and may itself contain spaces or parentheses.
        head, _, tail = read(f"/proc/{entry}/stat").rpartition(")")
        fields, statm = tail.split(), read(f"/proc/{entry}/statm").split()
        if len(fields) < 20 or len(statm) < 3:
            continue
        procs[int(entry)] = Proc(
            pid=int(entry), ppid=int(fields[1]), pgid=int(fields[2]), start=fields[19],
            stopped=fields[0] == "T",
            mem=(int(statm[1]) - int(statm[2])) * page,  # shared pages would count many times
            cpu_seconds=(int(fields[11]) + int(fields[12])) / ticks,
            name=head.partition("(")[2],
        )
    return procs


def process_start(pid: int) -> str:
    """The same start marker a Proc has, for a single process."""
    if IS_MAC:
        return " ".join(output("ps", "-o", "lstart=", "-p", str(pid)).split())
    fields = read(f"/proc/{pid}/stat").rpartition(")")[2].split()
    return fields[19] if len(fields) > 19 else ""


def is_gone(pid: int, start: str) -> bool:
    """Ask about one process directly. Says no when it cannot tell."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        pass
    now = process_start(pid)
    return bool(now) and now != start


# --- Processes -------------------------------------------------------------


def measure_cores(sample: Sample, before: Dict[int, float], before_time: float) -> None:
    """Work out how many cores each process used since an earlier reading."""
    elapsed = max(0.1, sample.time - before_time)
    for proc in sample.procs.values():
        used = proc.cpu_seconds - before.get(proc.pid, 0.0)
        if used < -1:  # the pid was reused, so this process started from zero
            used = proc.cpu_seconds
        used = max(0.0, used)  # an idle process can differ by a rounding error
        proc.cores = used / elapsed
    # Readings are not perfectly simultaneous, so the sum can come out above what exists.
    excess = sum(p.cores for p in sample.procs.values()) / sample.cores
    if excess > 1:
        for proc in sample.procs.values():
            proc.cores /= excess


def family(procs: Dict[int, Proc], root: int) -> List[Proc]:
    """A process, everything it started, and everything in their process groups."""
    if root not in procs:
        members: Set[int] = {p.pid for p in procs.values() if p.pgid == root}
    else:
        members = {root}
    groups = {root}
    grew = True
    while grew:
        grew = False
        for proc in procs.values():
            if proc.pid in members:
                continue
            if proc.ppid in members or proc.pgid in groups:
                members.add(proc.pid)
                if proc.pgid == proc.pid:
                    groups.add(proc.pid)
                grew = True
    return [procs[pid] for pid in members]


def app_name(path: str) -> str:
    """A name a person would recognize for a process."""
    if "Virtualization.VirtualMachine" in path:
        return "Virtual machine (Docker or similar)"
    match = re.search(r"/([^/]+)\.app/", path)
    if match:
        return match.group(1)
    return os.path.basename(path) or path


def by_app(procs: Iterable[Proc]) -> List[Tuple[str, int, float]]:
    """(app, bytes, cores), biggest memory first."""
    totals: Dict[str, List[float]] = {}
    for proc in procs:
        entry = totals.setdefault(app_name(proc.name), [0, 0.0])
        entry[0] += proc.mem
        entry[1] += proc.cores
    rows = [(name, int(mem), cores) for name, (mem, cores) in totals.items()]
    return sorted(rows, key=lambda row: -row[1])
