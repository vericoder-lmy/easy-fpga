"""System memory: size parallel jobs to it, notice crashed Vivado child processes, explain the failure.  MIT License.

Vivado starts child processes (runs, IP and debug-core synthesis). With too little memory left they die while starting
and Vivado reports something unrelated, e.g. "Failed to load feature 'core'" - or waits forever for the dead child."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

PER_JOB_MB = 2000    # one Vivado process on a small/medium device
RESERVE_MB = 2000    # left for everything else on the machine
LOW_MB = 4000        # below this, child processes have been seen to crash at start-up
MIN_MB = 1500        # below this, starting Vivado would endanger the other programs too
ILA_MB = 7000        # building debug cores: its Vivado processes peaked at 5.9 GB together (2022.1, one thread)
HANG_S = 180         # a crashed child and no file written for this long: the run waits for a dead process

CRASH_TEXT = re.compile(r"Failed to load feature|Abnormal program termination|std::bad_alloc|out of memory|"
                        r"dcp file did not get generated|insufficient memory", re.I)


def memory() -> dict:
    """Memory that can still be allocated (Windows: commit = RAM + page file) and the total, in MB. {} if unknown."""
    if os.name == "nt":
        import ctypes

        class Status(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
                (n, ctypes.c_ulonglong) for n in ("TotalPhys", "AvailPhys", "TotalPageFile", "AvailPageFile",
                                                  "TotalVirtual", "AvailVirtual", "AvailExtendedVirtual")]
        s = Status()
        s.dwLength = ctypes.sizeof(s)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
            return {}
        return {"free_mb": s.AvailPageFile >> 20, "total_mb": s.TotalPageFile >> 20}
    try:
        kb = {k: int(v.split()[0]) for k, v in (x.split(":", 1) for x in Path("/proc/meminfo").read_text().splitlines())}
        return {"free_mb": (kb["MemAvailable"] + kb["SwapFree"]) >> 10, "total_mb": (kb["MemTotal"] + kb["SwapTotal"]) >> 10}
    except (OSError, KeyError, ValueError, IndexError):
        return {}


def fit_jobs(want: int, free_mb: int | None) -> int:
    """Parallel Vivado processes that fit in the free memory (at least 1, never more than wanted)."""
    if free_mb is None:
        return want
    return max(1, min(want, (free_mb - RESERVE_MB) // PER_JOB_MB))


def fit_threads(want: int, free_mb: int | None) -> int:
    """Vivado worker threads: synthesis starts helper processes for them, so they cost memory as well as CPU."""
    if free_mb is None:
        return want
    return max(2, min(want, (free_mb - RESERVE_MB) // 1000))


def top_consumers(n: int = 3) -> list[str]:
    """Processes that hold the most memory, e.g. ['vmmemWSL (pid 4044) 8.6 GB']. Slow (about 1 s): only after a failure."""
    if os.name != "nt":
        return []
    ps = (f"Get-Process | Sort-Object PagedMemorySize64 -Descending | Select-Object -First {n} | "
          "ForEach-Object { '{0} (pid {1}) {2:N1} GB' -f $_.Name,$_.Id,($_.PagedMemorySize64/1GB) }")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, errors="replace",
                           timeout=20, creationflags=0x08000000)
        return [x.strip() for x in r.stdout.splitlines() if x.strip()]
    except (OSError, subprocess.SubprocessError):
        return []


def crash_files(run_dir: Path, since: float) -> list[Path]:
    """hs_err_pid* files written by crashed Vivado processes below run_dir (including .Xil) after the time 'since'."""
    out = []
    for f in Path(run_dir).rglob("hs_err_pid*"):
        try:
            if f.stat().st_mtime >= since:
                out.append(f)
        except OSError:  # deleted by Vivado meanwhile
            pass
    return sorted(out)


def explain(text: str, crashes: list, min_free_mb: int | None, consumers: list[str] | None = None) -> dict | None:
    """Why did the run fail, in terms of processes and memory? None when nothing points to a crashed process.
    States low memory as the likely cause only if it was measured during the run."""
    m = CRASH_TEXT.search(text)
    if not crashes and not m:
        return None
    out: dict = {"what": "a Vivado child process crashed or could not start; this is not an error in the design",
                 "evidence": [str(f) for f in crashes][:4] or [m.group(0)]}
    if min_free_mb is None:
        return out
    out["min_free_memory_mb"] = min_free_mb
    if min_free_mb < LOW_MB:
        out["likely_cause"] = f"the computer ran out of memory (only {min_free_mb} MB could still be allocated)"
        out["fix"] = "close programs that hold a lot of memory or enlarge the page file, then run the same step again"
        if consumers:
            out["largest_processes"] = consumers
    else:
        out["likely_cause"] = "unknown: memory was not short during the run"
    return out


def hung(run_dir: Path, crashes: list, now: float) -> bool:
    """A child crashed and nothing below run_dir has been written since: the run will not end by itself."""
    if not crashes:
        return False
    newest = 0.0
    for f in Path(run_dir).rglob("*"):
        try:
            newest = max(newest, f.stat().st_mtime)
        except OSError:
            pass
    return now - newest > HANG_S


def step_pids(run_dir: Path) -> list[int]:
    """PIDs of the run steps in progress: Vivado writes .<step>.begin.rst with the pid, then .end.rst or .error.rst."""
    out = []
    for f in sorted(Path(run_dir).glob(".*.begin.rst")):
        step = f.name[:-len(".begin.rst")]
        if any((f.parent / (step + x)).exists() for x in (".end.rst", ".error.rst")):
            continue
        m = re.search(r'Pid="(\d+)"', f.read_text(errors="replace"))
        if m and int(m.group(1)) not in out:
            out.append(int(m.group(1)))
    return out


def stop_steps(run_dir: Path) -> list[int]:
    """Kill the process trees of the run steps in progress in run_dir. Vivado then marks the run as failed."""
    done = []
    for pid in step_pids(run_dir):
        if os.name != "nt":
            try:
                os.kill(pid, 15)
                done.append(pid)
            except OSError:
                pass
            continue
        q = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True, errors="replace")
        if re.search(rf'"(vivado|cmd)\.exe","{pid}"', q.stdout, re.I):   # not a recycled pid
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
            done.append(pid)
    return done
