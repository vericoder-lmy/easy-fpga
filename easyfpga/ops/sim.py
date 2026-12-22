"""Simulation (xsim) and hardware programming.  MIT License."""
from __future__ import annotations

import json
from pathlib import Path

from .. import coverage as cov
from .. import hdl
from .core import E, ToolError, tq, tpath
from .project import _resolve, _user_hdl

DATA_EXT = {".mem", ".hex", ".coe", ".dat", ".txt", ".mif"}


def sim_run(top: str, files: list[str] | None = None, runtime: str = "all", timeout_s: int = 300,
            mode: str = "auto", generics: dict | None = None, wave: bool = False, coverage: bool = False) -> dict:
    """Run a testbench and return a verdict (pass/fail/timeout/compile-error) plus the testbench's own output
    lines ($display / report). Convention: print 'PASS' / 'FAIL' (or use $error/$fatal/assert) so the verdict is
    automatic. mode: standalone (fast xvlog/xelab/xsim on HDL files, killable by timeout), project (Vivado-generated
    scripts, needed when the design instantiates IP cores), auto (project if the project has IP/BD, else standalone).
    files: explicit file list for standalone mode (default = project synthesis + simulation sources).
    runtime: 'all' (until $finish) or e.g. '10us'. wave=True dumps a VCD.
    coverage=True also reports what the test did NOT exercise: design modules that are never instantiated below the
    testbench and signals that never toggled - a PASS says nothing about those."""
    if files:
        fl = [str(_resolve(f)) for f in files]
        hdl_files = [f for f in fl if Path(f).suffix.lower() not in DATA_EXT]
        data = [f for f in fl if Path(f).suffix.lower() in DATA_EXT]
        res = hdl.simulate(E.viv, hdl_files, top, _workdir(top), runtime, timeout_s, generics=generics, wave=wave,
                           unisim=_needs_unisim(hdl_files), data_files=data)
        res["mode"] = "standalone"
        return res
    p = E.require_project()
    has_ip = bool(p.get("ips")) or bool(p.get("block_designs"))
    srcs = _user_hdl("get_files -quiet -compile_order sources -used_in synthesis")
    sims = _user_hdl("get_files -quiet -compile_order sources -used_in simulation -of_objects [get_filesets sim_1]")
    fl = list(dict.fromkeys(srcs + sims))
    if not fl:
        raise ToolError("no HDL sources in the project")
    if mode == "project":
        return _with_coverage(_sim_project(top, runtime, timeout_s, generics), fl, p, top, coverage)
    data = [f["path"] for fs in p["filesets"] for f in fs["files"] if Path(f["path"]).suffix.lower() in DATA_EXT]
    res = hdl.simulate(E.viv, fl, top, _workdir(top), runtime, timeout_s, generics=generics, wave=wave,
                       unisim=_needs_unisim(fl), data_files=data, saif=coverage)
    res["mode"] = "standalone"
    # the testbench hierarchy instantiates IP / block-design modules -> use Vivado's generated scripts
    if mode == "auto" and has_ip and res.get("stage") == "elaborate" and not res.get("ok"):
        txt = json.dumps(res.get("errors", []))
        if "not found" in txt or "10-2063" in txt or "unresolved" in txt.lower():
            res = _sim_project(top, runtime, timeout_s, generics)
            res["mode"] = "project (IP models)"
    return _with_coverage(res, fl, p, top, coverage)


def _with_coverage(res: dict, files: list[str], p: dict, tb: str, wanted: bool) -> dict:
    saif = res.pop("saif", None)
    if wanted and res.get("stage") == "simulate":
        top = next((fs["top"] for fs in p["filesets"] if fs["name"] == "sources_1"), "")
        try:
            res["coverage"] = cov.analyse(files, top, tb, Path(saif) if saif else None)
        except Exception as e:  # noqa - coverage must never spoil a verdict
            res["coverage"] = {"note": f"not available: {e}"}
    return res


def _workdir(top: str) -> Path:
    try:
        return E.ef_dir() / "sim" / top
    except ToolError:
        from ..locator import ef_home
        return ef_home() / "sim" / top


def _needs_unisim(files) -> bool:
    prims = ("IBUF", "OBUF", "BUFG", "MMCME2", "PLLE2", "IDDR", "ODDR", "IDELAYE2", "OSERDESE2", "ISERDESE2",
             "RAMB36E1", "RAMB18E1", "DSP48E1", "SRL16E", "FDRE", "LUT6", "xpm_")
    for f in files:
        try:
            txt = Path(f).read_text(errors="ignore")
        except OSError:
            continue
        if any(p in txt for p in prims):
            return True
    return False


def _sim_project(top: str, runtime: str, timeout_s: int, generics: dict | None) -> dict:
    rt = "all" if runtime in ("", "all", None) else runtime
    script = (f"set_property top {tq(top)} [get_filesets sim_1]\n"
              f"set_property top_lib xil_defaultlib [get_filesets sim_1]\n"
              f"set_property -name {{xsim.simulate.runtime}} -value {tq(rt)} -objects [get_filesets sim_1]\n")
    if generics:
        g = " ".join(f"{k}={v}" for k, v in generics.items())
        script += f"set_property generic {tq(g)} [get_filesets sim_1]\n"
    script += "launch_simulation -simset sim_1 -mode behavioral -scripts_only\n"
    E.mut(script, f"sim scripts for {top}", 1800)
    p = E.require_project()
    sim_dir = Path(p["directory"]) / f"{p['name']}.sim" / "sim_1" / "behav" / "xsim"
    res = hdl.run_generated_scripts(sim_dir, timeout_s, E.viv)
    res["mode"] = "project"
    return res


# ===================================================================== hardware
def hw_targets() -> dict:
    """Connect to the local hw_server and list JTAG targets and FPGA devices (boards plugged in via USB)."""
    script = ("::ef::hw_connect\n"
              "set o {}\n"
              "foreach t [get_hw_targets -quiet] {\n"
              "  set devs {}\n"
              "  set was_open [expr {[get_property IS_OPENED $t] == 1}]\n"
              "  set err {}\n"
              "  if {$was_open || ![catch {::ef::hw_open $t} err]} {\n"
              "    set err {}\n"
              "    foreach d [get_hw_devices -quiet] {lappend devs [::ef::jstr \"$d [::ef::gp PART $d]\"]}\n"
              "    if {!$was_open} {catch {close_hw_target $t}}\n  }\n"
              "  lappend o [::ef::jobj target [::ef::jstr $t] devices [::ef::jarr $devs] error [::ef::jstr $err]]\n}\n"
              "::ef::jarr $o")
    targets = E.q(script, 180)
    return {"targets": targets, "note": "" if targets else "No JTAG target found: check the USB cable / board power / drivers."}


def hw_program(bitstream: str = "", confirm: bool = False, target: str = "", device_index: int = -1) -> dict:
    """Program the FPGA over JTAG (volatile, lost at power-off). Requires confirm=True because it changes real
    hardware. bitstream defaults to the newest .bit of the active implementation run; a matching .ltx debug
    probe file is loaded automatically. device_index=-1 auto-selects the first programmable FPGA device
    (skipping Zynq arm_dap)."""
    if not confirm:
        raise ToolError("Programming hardware needs explicit confirmation: call again with confirm=True "
                        "after the user agreed.")
    if not bitstream:
        d = Path(E.tcl("get_property DIRECTORY [current_run -implementation]", 60))
        bits = sorted(d.glob("*.bit"), key=lambda f: f.stat().st_mtime, reverse=True)
        if not bits:
            raise ToolError("no bitstream found; run run_implementation first")
        bitstream = str(bits[0])
    ltx = Path(bitstream).with_suffix(".ltx")
    pick_dev = (
        "set d \"\"\n"
        "foreach cand [get_hw_devices] {\n"
        "  if {![string match -nocase *dap* [get_property PART $cand]]} {set d $cand; break}\n"
        "}\n"
        "if {$d eq \"\"} {set d [lindex [get_hw_devices] 0]}\n"
        if int(device_index) < 0 else
        f"set d [lindex [get_hw_devices] {int(device_index)}]\n"
    )
    script = (f"set t [::ef::hw_open {tq(target or '*')}]\n"
              + pick_dev +
              "current_hw_device $d\n"
              f"set_property PROGRAM.FILE {tpath(bitstream)} $d\n"
              # without probes: forget the file of an earlier ILA build, Vivado would fail on it once it is deleted
              + "".join(f"set_property {k} {tpath(ltx) if ltx.exists() else '{}'} $d\n" for k in ("PROBES.FILE", "FULL_PROBES.FILE"))
              + "program_hw_devices $d\nrefresh_hw_device $d\n"
              + "set done \"?\"\ncatch {set done [get_property REGISTER.CONFIG_STATUS.BIT14_DONE_PIN $d]}\n"
              + "catch {close_hw_target $t}\n"
              + "set r \"$d [get_property PART $d] DONE=$done\"")
    r = E.S.eval(script, 600, check=False)
    return {"ok": r.get("ok"), "result": r.get("result"), "bitstream": bitstream, "messages": r.get("messages", [])[-10:]}
