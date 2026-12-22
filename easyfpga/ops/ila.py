"""On-chip logic analyzer (ILA): insert probes without touching RTL, capture real waveforms as data.  MIT License."""
from __future__ import annotations

import csv
import re
from pathlib import Path

from .core import E, ToolError, tpath, tq
from .project import _add_to_project
from .xdc import _xdc_path

DEBUG_XDC = "ef_debug.xdc"
CORE = "u_ila_0"


def _resolve_net(name: str) -> list[str]:
    """Bits of a net/bus in the open netlist, LSB first."""
    r = E.tcl(f"set o [get_nets -quiet {tq(name)}]\n"
              f"if {{![llength $o]}} {{set o [get_nets -quiet {tq(name + '[*]')}]}}\n"
              "join [lsort -dictionary $o] \\n", 60)
    return [x for x in r.splitlines() if x]


def _similar(name: str) -> list[str]:
    leaf = re.sub(r"\[.*$", "", name.split("/")[-1])
    r = E.tcl(f"join [lrange [lsort -dictionary [get_nets -quiet -hierarchical -filter {tq(f'NAME =~ *{leaf}*')}]] 0 11] \\n", 120)
    return [x for x in r.splitlines() if x]


def ila_insert(nets: list[str], clock: str = "", depth: int = 1024) -> dict:
    """Add an ILA (on-chip logic analyzer) that samples the given nets - no RTL change. Needs a completed synthesis.
    nets: hierarchical net or bus names of the synthesized netlist, e.g. ["i_uart_rx/state_cur", "i_uart_rx/rx_data"].
    clock: sampling clock net (default: the clock of the register driving the first probe). depth: 1024..131072 samples
    (costs block RAM). Writes constrs/ef_debug.xdc (implementation only, synthesis stays valid); then run
    run_implementation, program the device (the .ltx probe file is loaded automatically) and call ila_capture.
    Signals optimized away need (* mark_debug = "true" *) in the RTL. ila_remove takes the probes out again."""
    if depth not in {1 << k for k in range(10, 18)}:
        raise ToolError("depth must be a power of two from 1024 to 131072")
    if not nets:
        raise ToolError("no nets given")
    E.ensure_design("synth")
    probes, missing = [], {}
    for n in nets:
        bits = _resolve_net(n)
        if bits:
            probes.append((n, bits))
        else:
            missing[n] = _similar(n)
    if missing:
        raise ToolError(f"not in the synthesized netlist (renamed or optimized away): {missing}. Use one of the similar "
                        "names, or add (* mark_debug = \"true\" *) to the signal and re-run synthesis.")
    if not clock:
        clock = E.tcl(f"set c [get_cells -quiet -of_objects [get_pins -quiet -leaf -of_objects [get_nets {tq(probes[0][1][0])}] "
                      "-filter {DIRECTION == OUT}]]\n"
                      "lindex [get_nets -quiet -segments -top_net_of_hierarchical_group -of_objects "
                      "[get_pins -quiet -of_objects $c -filter {IS_CLOCK}]] 0", 60)
        if not clock:
            raise ToolError("the first probe is not driven by a register: pass clock=<net>, e.g. 'clk_IBUF_BUFG'")
    elif not _resolve_net(clock):
        raise ToolError(f"clock net '{clock}' not found; similar: {_similar(clock)}")
    period = E.tcl(f"get_property PERIOD [lindex [get_clocks -quiet -of_objects [get_nets {tq(clock)}]] 0]", 60)
    L = ["# ILA inserted by easy-fpga (ila_insert / ila_remove). Implementation only.",
         f"create_debug_core {CORE} ila",
         f"set_property ALL_PROBE_SAME_MU true [get_debug_cores {CORE}]",
         f"set_property ALL_PROBE_SAME_MU_CNT 1 [get_debug_cores {CORE}]",
         f"set_property C_ADV_TRIGGER false [get_debug_cores {CORE}]",
         f"set_property C_DATA_DEPTH {depth} [get_debug_cores {CORE}]",
         f"set_property C_EN_STRG_QUAL false [get_debug_cores {CORE}]",
         f"set_property C_INPUT_PIPE_STAGES 1 [get_debug_cores {CORE}]",
         f"set_property C_TRIGIN_EN false [get_debug_cores {CORE}]",
         f"set_property C_TRIGOUT_EN false [get_debug_cores {CORE}]",
         f"set_property port_width 1 [get_debug_ports {CORE}/clk]",
         f"connect_debug_port {CORE}/clk [get_nets [list {{{clock}}}]]"]
    for i, (_, bits) in enumerate(probes):
        if i:
            L.append(f"create_debug_port {CORE} probe")
        L += [f"set_property PROBE_TYPE DATA_AND_TRIGGER [get_debug_ports {CORE}/probe{i}]",
              f"set_property port_width {len(bits)} [get_debug_ports {CORE}/probe{i}]",
              f"connect_debug_port {CORE}/probe{i} [get_nets [list {' '.join('{%s}' % b for b in bits)}]]"]
    hz = round(1e9 / float(period)) if period else 100000000
    L += [f"set_property C_CLK_INPUT_FREQ_HZ {hz} [get_debug_cores dbg_hub]",
          "set_property C_ENABLE_CLK_DIVIDER false [get_debug_cores dbg_hub]",
          "set_property C_USER_SCAN_CHAIN 1 [get_debug_cores dbg_hub]",
          f"connect_debug_port dbg_hub/clk [get_nets [list {{{clock}}}]]"]
    f = _xdc_path(DEBUG_XDC)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("\n".join(L) + "\n", encoding="utf-8", newline="\n")
    keep = E.tcl("get_property TARGET_CONSTRS_FILE [current_fileset -constrset]", 60)
    _add_to_project([f], "constrs_1")
    E.mut(f"set_property USED_IN {{implementation}} [get_files {tpath(f)}]", "ILA constraints: implementation only")
    if keep:
        E.tcl(f"set_property target_constrs_file {tpath(keep)} [current_fileset -constrset]", 60)
    width = sum(len(b) for _, b in probes)
    return {"file": str(f), "clock": clock, "sample_rate_mhz": round(hz / 1e6, 3), "depth": depth,
            "window_us": round(depth / (hz / 1e6), 2), "probes": [{"net": n, "width": len(b)} for n, b in probes],
            "est_bram36": max(1, -(-width * depth // 36864)),
            "next": "run_implementation -> hw_program(confirm=True) -> ila_capture"}


def ila_remove() -> dict:
    """Remove the probes added by ila_insert (rebuild with run_implementation afterwards)."""
    f = _xdc_path(DEBUG_XDC)
    if not f.exists():
        return {"removed": False, "note": "no ILA was inserted by easy-fpga"}
    E.mut(f"remove_files -quiet -fileset constrs_1 {tpath(f)}", "remove ILA constraints")
    f.unlink()
    return {"removed": True, "next": "run_implementation to rebuild without the ILA"}


def parse_ila_csv(text: str, limit: int = 400) -> dict:
    """write_hw_ila_data CSV -> per-signal value changes [[sample, value], ...] (compact and lossless)."""
    rows = list(csv.reader(text.splitlines()))
    if len(rows) < 3:
        return {"samples": 0, "signals": {}}
    head, radix, data = rows[0], rows[1], rows[2:]
    trig = next((i for i, h in enumerate(head) if h.strip().upper() == "TRIGGER"), None)
    out: dict = {"samples": len(data), "trigger_sample": None, "signals": {}}
    if trig is not None:
        out["trigger_sample"] = next((i for i, r in enumerate(data) if r[trig].strip() == "1"), None)
    for c, name in enumerate(head):
        if name.startswith("Sample in ") or c == trig:
            continue
        changes, last = [], None
        for i, r in enumerate(data):
            if r[c] != last:
                last = r[c]
                changes.append([i, last])
        out["signals"][name] = {"radix": radix[c].split("-")[-1].strip().lower() if c < len(radix) else "",
                                "changes": changes[:limit], **({"more_changes": len(changes) - limit} if len(changes) > limit else {})}
    return out


def _compare(width: int, v) -> str:
    s = str(v).strip().lower()
    if s in ("rise", "fall", "edge"):
        return "eq1'b" + {"rise": "R", "fall": "F", "edge": "B"}[s]
    if re.match(r"(eq|neq|gt|lt|gteq|lteq)\d+'[bhu]", s):
        return str(v)
    return f"eq{width}'h{int(s, 0):X}"


def _captured(status) -> bool:
    """CORE_STATUS after waiting: FULL = buffer filled (not uploaded yet), IDLE = done; else it still waits for the trigger."""
    return str(status).strip().upper() in ("FULL", "IDLE")


def ila_capture(trigger: dict | None = None, position: int = 0, timeout_s: int = 20, ltx: str = "", target: str = "") -> dict:
    """Arm the ILA in the running FPGA and return the captured waveform as value changes per signal. Read-only for the
    design. trigger: {probe: value} (all must match) with value a number, "rise", "fall", "edge" or a Vivado compare
    string like "neq8'h00"; omit it to capture immediately. position = samples kept before the trigger. If the trigger
    does not fire within timeout_s the verdict is "no-trigger" - itself useful evidence. The CSV is kept on disk."""
    if not ltx:
        d = Path(E.tcl("get_property DIRECTORY [current_run -implementation]", 60))
        found = sorted(d.glob("*.ltx"), key=lambda f: f.stat().st_mtime, reverse=True)
        if not found:
            raise ToolError("no .ltx probe file in the implementation run: ila_insert -> run_implementation -> hw_program first")
        ltx = str(found[0])
    csv_file = E.ef_dir() / "ila" / "capture.csv"
    csv_file.parent.mkdir(parents=True, exist_ok=True)
    E.tcl(f"set ::ef_t [::ef::hw_open {tq(target or '*')}]\n"
          "set d \"\"; foreach c [get_hw_devices] {if {![string match -nocase *dap* [get_property PART $c]]} {set d $c; break}}\n"
          "if {$d eq \"\"} {error \"no FPGA on the JTAG chain\"}\n"
          "current_hw_device $d\n"
          f"set_property PROBES.FILE {tpath(ltx)} $d\nset_property FULL_PROBES.FILE {tpath(ltx)} $d\nrefresh_hw_device $d\n"
          "set ::ef_ila [lindex [get_hw_ilas -quiet -of_objects $d] 0]\n"
          "if {$::ef_ila eq \"\"} {error \"the running design has no ILA (or its clock is stopped): program the new bitstream\"}", 240)
    try:
        probes = E.q("set o {}; foreach p [get_hw_probes -of_objects $::ef_ila] {lappend o [::ef::jobj name [::ef::jstr $p] "
                     "width [::ef::jnum [get_property WIDTH $p]]]}; ::ef::jarr $o", 60)
        E.tcl("foreach p [get_hw_probes -of_objects $::ef_ila] {catch {reset_property TRIGGER_COMPARE_VALUE $p}}\n"
              f"set_property CONTROL.TRIGGER_POSITION {int(position)} $::ef_ila", 60)
        for name, v in (trigger or {}).items():
            hit = [p for p in probes if p["name"] == name] or [p for p in probes if p["name"].endswith(name)]
            if len(hit) != 1:
                raise ToolError(f"trigger probe '{name}' matches {len(hit)} probes; available: {[p['name'] for p in probes]}")
            E.tcl(f"set_property TRIGGER_COMPARE_VALUE {tq(_compare(int(hit[0]['width']), v))} "
                  f"[get_hw_probes {tq(hit[0]['name'])} -of_objects $::ef_ila]", 60)
        E.tcl("run_hw_ila $::ef_ila" + ("" if trigger else " -trigger_now"), 60)
        r = E.S.eval(f"wait_on_hw_ila -timeout {timeout_s / 60:.3f} $::ef_ila\n"
                     "get_property STATUS.CORE_STATUS $::ef_ila", timeout_s + 60, check=False)
        if not r.get("ok") or not _captured(r.get("result")):
            E.S.eval("catch {reset_hw_ila $::ef_ila}", 60, check=False)
            return {"verdict": "no-trigger", "waited_s": timeout_s, "trigger": trigger, "status": r.get("result"),
                    "probes": probes}
        E.tcl(f"write_hw_ila_data -force -csv_file {tpath(csv_file)} [upload_hw_ila_data $::ef_ila]", 120)
        return {"verdict": "captured", "csv": str(csv_file), **parse_ila_csv(csv_file.read_text(errors="replace"))}
    finally:
        E.S.eval("catch {close_hw_target $::ef_t}", 60, check=False)
