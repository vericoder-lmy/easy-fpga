"""Engine: shared state + helpers used by every tool.  MIT License."""
from __future__ import annotations

import datetime as _dt
import os
import re
import time
from pathlib import Path

from .. import locator, sysmem
from ..bridge import Session, TclError, tlist, tpath, tq, TCL_DIR


class ToolError(RuntimeError):
    """Error with an actionable message for the AI."""


IMPL_STEPS = ["opt_design", "power_opt_design", "place_design", "post_place_power_opt_design",
              "phys_opt_design", "route_design", "post_route_phys_opt_design", "write_bitstream"]


def now() -> str:
    return _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class Engine:
    def __init__(self):
        self.S = Session()
        self._viv = None
        self._proj_cache: dict | None = None

    # ------------------------------------------------------------ basics
    @property
    def viv(self) -> dict:
        if self._viv is None:
            self._viv = locator.find()
        return self._viv

    def tcl(self, script: str, timeout: float | None = 600) -> str:
        return self.S.tcl(script, timeout)

    def q(self, script: str, timeout: float | None = 600):
        return self.S.q(script, timeout)

    def project(self, refresh: bool = True) -> dict:
        if refresh or self._proj_cache is None:
            p = self.q("::ef::q_project", 120)
            self._proj_cache = p
            if p.get("open"):
                self.S.last_project = str(Path(p["directory"]) / f"{p['name']}.xpr")
        return self._proj_cache

    def require_project(self) -> dict:
        p = self.project()
        if not p.get("open"):
            raise ToolError("No Vivado project is open. Call project_create or project_open first.")
        return p

    def proj_dir(self) -> Path:
        return Path(self.require_project()["directory"])

    def ef_dir(self) -> Path:
        d = self.proj_dir() / ".easyfpga"
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ------------------------------------------------------------ journal
    def journal(self, script: str, note: str = "") -> None:
        """Append a mutating command to <project>/.easyfpga/journal.tcl (audit trail)."""
        try:
            # ask Vivado: a cached project may be the previous one (project_create / open_project just ran)
            cur = self.tcl("if {[current_project -quiet] ne {}} {get_property DIRECTORY [current_project]}", 60)
            if not cur:
                return
            d = Path(cur) / ".easyfpga"
            d.mkdir(parents=True, exist_ok=True)
            f = d / "journal.tcl"
            if not f.exists():
                f.write_text(
                    "# easy-fpga journal: every project-changing command issued by the AI, in order.\n"
                    "# Audit trail, not a standalone build script: HDL/XDC contents are not included and\n"
                    "# launch_runs returns before the run has finished.\n"
                    f"source {tpath(TCL_DIR / 'ef_server.tcl')}\n"
                    f"source {tpath(TCL_DIR / 'ef_lib.tcl')}\n", encoding="utf-8")
            with f.open("a", encoding="utf-8") as fp:
                fp.write(f"\n# [{now()}] {note}\n{script.strip()}\n")
        except Exception:
            pass

    def mut(self, script: str, note: str = "", timeout: float | None = 600) -> dict:
        res = self.S.eval(script, timeout)
        self.journal(script, note)
        self._proj_cache = None
        return res

    # ------------------------------------------------------------ designs
    def close_designs(self) -> None:
        self.tcl("foreach d [get_designs -quiet] {catch {current_design $d; close_design}}", 300)

    def run(self, name: str) -> dict | None:
        r = self.q(f"::ef::q_runs {tlist([name])}", 60)
        return r[0] if r else None

    def run_done_ok(self, run: dict | None, step: str | None = None) -> bool:
        if not run:
            return False
        st = run.get("STATUS", "")
        if "ERROR" in st.upper():
            return False
        m = re.match(r"(\w+) Complete[!,]", st)  # also "route_design Complete, Failed Timing!"
        if not m:
            return False
        if step and m.group(1) in IMPL_STEPS and step in IMPL_STEPS:
            return IMPL_STEPS.index(m.group(1)) >= IMPL_STEPS.index(step)
        return True

    def ensure_design(self, which: str = "auto") -> str:
        """Make sure a design is open and current.  which = auto|impl|synth|rtl|current|<run name>."""
        self.require_project()
        cur = self.tcl("current_design -quiet", 60)
        if which == "current":
            if not cur:
                raise ToolError("No design is open. Use design='synth' or design='impl'.")
            return cur
        if which == "auto":
            impl = self.run("impl_1")
            if self.run_done_ok(impl, "route_design"):
                which = "impl_1"
            elif self.run_done_ok(self.run("synth_1")):
                which = "synth_1"
            else:
                raise ToolError("Neither implementation nor synthesis has completed. Run run_synthesis first.")
        which = {"impl": "impl_1", "synth": "synth_1"}.get(which, which)
        if which == "rtl":
            if "rtl" not in [d for d in self.tcl("get_designs -quiet", 60).split()]:
                self.mut("synth_design -rtl -rtl_skip_mlo -name rtl", "elaborate RTL", 900)
            else:
                self.tcl("current_design rtl", 60)
            return "rtl"
        designs = self.tcl("get_designs -quiet", 60).split()
        if which in designs:
            self.tcl(f"current_design {tq(which)}", 60)
            return which
        run = self.run(which)
        if not run:
            raise ToolError(f"Run {which} does not exist.")
        if not self.run_done_ok(run):
            raise ToolError(f"Run {which} is not complete (status: {run.get('STATUS')}).")
        self.tcl(f"open_run {tq(which)} -name {tq(which)}", 900)
        return which

    # ------------------------------------------------------------ files
    def project_sources(self, filesets=("sources_1", "constrs_1")) -> list[str]:
        p = self.require_project()
        out = []
        for fs in p.get("filesets", []):
            if fs["name"] in filesets:
                out += [f["path"] for f in fs["files"]]
        return out

    def hdl_sources(self, fileset: str = "sources_1") -> list[str]:
        exts = (".v", ".sv", ".vhd", ".vhdl", ".vh", ".svh")
        return [f for f in self.project_sources((fileset,)) if f.lower().endswith(exts)]

    @staticmethod
    def newest_mtime(paths) -> float:
        m = 0.0
        for p in paths:
            try:
                m = max(m, os.path.getmtime(p))
            except OSError:
                pass
        return m

    def threads(self, parallel: int = 1) -> str:
        """Tcl line that lets runs use the CPU: Vivado on Windows defaults to 2 worker threads (8 is its useful
        maximum); launched runs inherit the session's value. Never lowers a higher value the user has set."""
        n = sysmem.fit_threads(max(2, min(8, (os.cpu_count() or 4) // max(1, parallel))), sysmem.memory().get("free_mb"))
        return f"if {{[get_param general.maxThreads] < {n}}} {{set_param general.maxThreads {n}}}\n"

    def jobs(self, jobs: int = 0) -> int:
        """Parallel Vivado processes: as asked, else what CPU and free memory allow."""
        if jobs and jobs > 0:
            return jobs
        return sysmem.fit_jobs(max(2, min(8, (os.cpu_count() or 4) // 2)), sysmem.memory().get("free_mb"))


E = Engine()

__all__ = ["E", "Engine", "ToolError", "TclError", "tq", "tpath", "tlist", "IMPL_STEPS", "now", "locator"]
