"""Offline tests of easyfpga/sysmem.py: python tests/test_sysmem.py"""
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from easyfpga import sysmem as s  # noqa: E402


def test_jobs():
    assert [s.fit_jobs(8, f) for f in (None, 40000, 9000, 3000, 0)] == [8, 8, 3, 1, 1]
    assert s.fit_jobs(2, 40000) == 2
    assert [s.fit_threads(8, f) for f in (None, 40000, 7000, 1000)] == [8, 8, 5, 2]


def test_explain_real_messages():
    real = ["ERROR: [Common 17-217] Failed to load feature 'core'.",
            "ERROR: [Chipscope 16-331] dcp file did not get generated for instname : dbg_hub ",
            "Abnormal program termination (UNKNOWN)"]
    for t in real:
        r = s.explain(t, [], 1500, ["vmmemWSL (pid 1) 8.6 GB"])
        assert "ran out of memory" in r["likely_cause"] and r["largest_processes"]
    assert "unknown" in s.explain(real[0], [], 30000)["likely_cause"]      # never blame memory without a measurement
    assert "likely_cause" not in s.explain(real[0], [], None)
    assert s.explain("ERROR: [Synth 8-439] module 'x' not found", [], 1000) is None   # a design error stays a design error


def test_crash_files():
    d, t = Path(tempfile.mkdtemp()), time.time()
    x = d / ".Xil/Vivado-1/dc_drv.0/dc"
    x.mkdir(parents=True)
    old = d / "hs_err_pid1.log"
    old.write_text("")
    os.utime(old, (t - 999, t - 999))
    (x / "hs_err_pid2.dmp").write_text("")
    assert [f.name for f in s.crash_files(d, t - 5)] == ["hs_err_pid2.dmp"]
    assert s.crash_files(d / "missing", 0) == []


def test_hang_and_pids():
    d, now = Path(tempfile.mkdtemp()), time.time()
    c = d / "hs_err_pid3.log"
    c.write_text("")
    assert not s.hung(d, [], now + 999) and not s.hung(d, [c], now + 60) and s.hung(d, [c], now + 999)
    xml = '<ProcessHandle Version="1" Minor="0">\n    <Process Command="vivado.bat" Owner="x" Host="Y" Pid="%d">\n'
    for step, pid in (("init_design", 11), ("opt_design", 12), ("vivado", 12)):
        (d / f".{step}.begin.rst").write_text(xml % pid)
    (d / ".init_design.end.rst").write_text("")
    assert s.step_pids(d) == [12]


def test_memory():
    m = s.memory()
    assert 0 < m["free_mb"] <= m["total_mb"]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
