"""Timing analysis, utilization, power, DRC, constraint audit.  MIT License."""
from __future__ import annotations

import re

from .. import analysis as A
from .core import E, ToolError, tlist, tq


def _design(design: str) -> str:
    return E.ensure_design(design)


def timing_summary(design: str = "auto") -> dict:
    """Timing summary as data: WNS/TNS/WHS/THS/WPWS with failing endpoint counts, per-clock table,
    clock definitions (period/frequency/source/root) and check_timing problems (unconstrained endpoints,
    missing input/output delays, no clock ...). design: auto (impl if routed else synth) | synth | impl | <run>."""
    d = _design(design)
    txt = E.tcl("report_timing_summary -no_header -no_detailed_paths -return_string", 900)
    out = A.parse_timing_summary(txt)
    out["design"] = {"name": d, **out["design"]}
    clocks = E.q("::ef::q_clocks", 120)
    for c in clocks:
        if isinstance(c.get("period"), (int, float)) and c["period"]:
            c["freq_mhz"] = round(1000.0 / c["period"], 3)
    out["clock_defs"] = clocks
    return out


def timing_paths(n: int = 10, delay_type: str = "max", design: str = "auto", from_: str = "", to: str = "",
                 clock: str = "", only_violated: bool = False, detail: int = 1) -> dict:
    """Worst timing paths WITH DIAGNOSIS: for each path the slack, logic levels, logic-vs-route delay %, clock
    skew, max fanout net, primitive types on the path, and ranked fix advice (pipelining, fanout, DSP/BRAM
    registers, CDC constraints, IOB packing, strategies) with ready-to-use XDC where applicable.
    delay_type: max (setup) | min (hold). from_/to: cell/pin/port patterns. clock: restrict to a clock group.
    detail: number of paths that also get the full Vivado path report."""
    d = _design(design)
    opts = []
    if from_:
        opts += ["-from", from_]
    if to:
        opts += ["-to", to]
    if clock:
        opts += ["-group", clock]
    if only_violated:
        opts += ["-slack_lesser_than", "0"]
    raw = E.q(f"::ef::q_paths {int(n)} 1 {tq(delay_type)} {tlist(opts)} {int(detail)}", 900)
    paths = []
    for i, r in enumerate(raw):
        dg = A.diagnose_path(r, delay_type)
        item = {"rank": i + 1, **dg["facts"], "violated": dg["violated"], "advice": dg["advice"]}
        if r.get("report"):
            item["report"] = r["report"][:6000]
        paths.append(item)
    viol = [p for p in paths if p["violated"]]
    out = {"design": d, "delay_type": delay_type, "paths": paths, "violated_count": len(viol)}
    if viol:
        cats: dict[str, int] = {}
        for p in viol:
            if p["advice"]:
                cats[p["advice"][0]["category"]] = cats.get(p["advice"][0]["category"], 0) + 1
        out["dominant_problem"] = max(cats, key=cats.get) if cats else None
    return out


def utilization(design: str = "auto", hierarchical: bool = False) -> dict:
    """Resource utilization as numbers (LUT, FF, BRAM, DSP, IO, BUFG, MMCM/PLL: used/available/%).
    hierarchical=True adds a per-instance breakdown."""
    d = _design(design)
    txt = E.tcl("report_utilization -return_string", 600)
    out = {"design": d, "summary": A.parse_utilization(txt)}
    if hierarchical:
        h = E.tcl("report_utilization -hierarchical -hierarchical_depth 3 -return_string", 600)
        out["hierarchy"] = A.parse_hier_utilization(h)
    hot = [f"{k} {v['util_pct']}%" for k, v in out["summary"].items() if (v.get("util_pct") or 0) >= 80]
    if hot:
        out["warning"] = "High utilization (routing/timing risk): " + ", ".join(hot)
    return out


def power_report(design: str = "auto") -> dict:
    """Estimated power: total/dynamic/static W, junction temperature, confidence."""
    d = _design(design)
    return {"design": d, **A.parse_power(E.tcl("report_power -return_string", 900))}


def drc_report(design: str = "auto", checks: str = "") -> dict:
    """Design rule checks (structured). checks: optional rule list, e.g. 'NSTD-1 UCIO-1'."""
    d = _design(design)
    c = f" -checks {{{checks}}}" if checks else ""
    txt = E.tcl(f"report_drc{c} -return_string", 900)
    return {"design": d, "violations": A.parse_drc(txt)}


def methodology_report(design: str = "auto") -> dict:
    """UltraFast methodology checks (timing constraints quality, clocking, CDC hints), structured."""
    d = _design(design)
    txt = E.tcl("report_methodology -return_string", 1800)
    return {"design": d, "violations": A.parse_drc(txt)}


def cdc_report(design: str = "auto") -> dict:
    """Clock-domain crossing analysis: every pair of clocks with timed paths between them, whether the clocks
    are related (same root) and the exact XDC to declare unrelated clocks asynchronous, plus report_cdc summary."""
    d = _design(design)
    pairs = E.q("::ef::q_clock_pairs", 900)
    unsafe = [p for p in pairs if not p["related"] and "False" not in p.get("exception", "")
              and "Clock Group" not in p.get("exception", "")]
    sugg = []
    seen = set()
    for p in unsafe:
        k = tuple(sorted((p["from_root"], p["to_root"])))
        if k in seen:
            continue
        seen.add(k)
        sugg.append(f"set_clock_groups -asynchronous -group [get_clocks -include_generated_clocks {{{k[0]}}}] "
                    f"-group [get_clocks -include_generated_clocks {{{k[1]}}}]")
    cdc_txt = ""
    try:
        cdc_txt = E.tcl("report_cdc -return_string", 900)
    except Exception as e:  # noqa
        cdc_txt = f"report_cdc unavailable: {e}"
    summary = [l.strip() for l in cdc_txt.splitlines() if re.match(r"^\s*\|?\s*(Critical|Warning|Info)\s*\|", l)][:20]
    return {"design": d, "clock_pairs": pairs, "unsafe_unrelated_crossings": unsafe,
            "suggested_xdc": sugg, "report_cdc_summary": summary,
            "note": "Only declare clocks asynchronous after confirming every crossing uses a synchronizer / async FIFO."}


XDC_MSG_HINTS = {
    "Vivado 12-584": ("error", "XDC references a port/cell/pin that does not exist (typo or renamed signal): the "
                               "constraint is silently ignored. Use elaborate_design for exact names."),
    "Vivado 12-180": ("error", "XDC object query returned nothing - constraint ignored."),
    "Common 17-55": ("error", "set_property got an empty object list - the constraint did nothing."),
    "Constraints 18-1056": ("warning", "Two create_clock on the same source: the later one overrides the first. "
                                       "Typical cause: create_clock on a port that already gets a clock from an IP "
                                       "(clk_wiz). Remove the duplicate (xdc_remove)."),
    "Constraints 18-1055": ("warning", "Clock redefined on the same source."),
    "Timing 38-282": ("error", "The design failed to meet timing requirements (see timing_paths)."),
}


def _xdc_log_issues() -> list[dict]:
    """Constraint problems Vivado only reports in run logs (ignored XDC lines, overridden clocks...)."""
    from pathlib import Path
    from ..analysis import parse_messages
    out, seen = [], set()
    for run in ("synth_1", "impl_1"):
        r = E.run(run)
        if not r or not r.get("DIRECTORY"):
            continue
        log = Path(r["DIRECTORY"]) / "runme.log"
        if not log.exists():
            continue
        for m in parse_messages(log.read_text(errors="replace"), ("CRITICAL WARNING", "ERROR"), 200):
            hint = XDC_MSG_HINTS.get(m["id"])
            if not hint or (m["id"], m["text"][:120]) in seen:
                continue
            seen.add((m["id"], m["text"][:120]))
            item = {"severity": hint[0], "issue": f"[{m['id']}] {m['text'][:300]}", "fix": hint[1], "run": run}
            if m.get("file"):
                item["where"] = f"{m['file']}:{m.get('line')}"
            out.append(item)
    return out


REVIEW_HINTS = {
    "LUTAR-1": "A LUT with 2+ inputs drives an asynchronous set/clear pin and can glitch into a false reset. Feed the "
               "reset synchronizer from a single source or a registered signal, and merge the other sources synchronously.",
    "ZPS7-1": "Zynq design without the PS7 block: fine for JTAG download, but it cannot boot from QSPI/SD. To keep the "
              "design after power-off, add the PS7 (block design) and build FSBL + BOOT.BIN.",
    "RTSTAT-10": "These nets are driven but nobody reads them: remove them, or connect them (register map, ILA).",
    "Synth 8-6895": "A stale incremental-synthesis checkpoint is attached to synth_1 (e.g. the top was renamed); it is ignored.",
}


def run_review(limit: int = 40, live: str = "") -> list[dict]:
    """What a finished build still wants a human/AI to look at: critical warnings of synth_1/impl_1 plus the DRC and
    methodology reports the implementation run already wrote (nothing is re-run). Grouped by rule.
    live: name of an open design (quick build) to check directly instead."""
    from pathlib import Path
    groups: dict[tuple, dict] = {}

    def add(source, rule, severity, detail, extra=None):
        g = groups.setdefault((source, rule), {"source": source, "rule": rule, "severity": severity, "count": 0,
                                               "detail": detail, **(extra or {})})
        g["count"] += 1
        if rule in REVIEW_HINTS:
            g["advice"] = REVIEW_HINTS[rule]

    if live:
        for source, rep_ in (("drc", drc_report(live)), ("methodology", methodology_report(live))):
            for v in rep_["violations"]:
                if v["severity"] != "Advisory":
                    add(source, v["rule"], v["severity"], f"{v['title']}: {v['detail']}")
    for name in () if live else ("synth_1", "impl_1"):
        r = E.run(name)
        d = Path((r or {}).get("DIRECTORY") or ".")
        if not r or not (d / "runme.log").exists():
            continue
        for m in A.parse_messages((d / "runme.log").read_text(errors="replace"), ("CRITICAL WARNING",), 200):
            add(name, m["id"], "Critical Warning", m["text"], {k: m[k] for k in ("file", "line") if k in m})
        if name != "impl_1":
            continue
        meth = {f for f in d.glob("*_methodology_drc_routed.rpt")}
        for source, files in (("drc", set(d.glob("*_drc_routed.rpt")) - meth), ("methodology", meth)):
            for f in sorted(files, key=lambda f: f.stat().st_mtime)[-1:]:
                for v in A.parse_drc(f.read_text(errors="replace"), 400):
                    if v["severity"] != "Advisory":
                        add(source, v["rule"], v["severity"], f"{v['title']}: {v['detail']}")
    order = {"Error": 0, "Critical Warning": 1, "Warning": 2}
    return sorted(groups.values(), key=lambda g: order.get(g["severity"], 3))[:limit]


def constraints_audit(design: str = "auto") -> dict:
    """One-shot constraint quality gate. Finds: top-level ports without PACKAGE_PIN or IOSTANDARD (these make
    write_bitstream fail), duplicate pin assignments, unconstrained clocks / endpoints, missing I/O delays,
    unsafe clock-domain crossings. Every issue comes with a fix and, when possible, the XDC to apply via xdc_set."""
    d = _design(design)
    issues = []
    ports = E.q("::ef::q_ports", 300)
    pins: dict[str, list[str]] = {}
    no_pin, no_std = [], []
    for p in ports:
        if p["pin"]:
            pins.setdefault(p["pin"], []).append(p["name"])
        else:
            no_pin.append(p["name"])
        if not p["iostd"] or p["iostd"] == "DEFAULT":
            no_std.append(p["name"])
    if no_pin:
        issues.append({"severity": "error", "issue": f"{len(no_pin)} port(s) have no PACKAGE_PIN (UCIO-1 blocks bitstream)",
                       "ports": no_pin[:60], "fix": "xdc_set pin constraints, e.g. {'kind':'pin','port':'%s','pin':'<PIN>'}" % no_pin[0]})
    if no_std:
        issues.append({"severity": "error", "issue": f"{len(no_std)} port(s) have no IOSTANDARD (NSTD-1 blocks bitstream)",
                       "ports": no_std[:60], "fix": "add iostandard in the pin constraint (default LVCMOS33)"})
    for pin, names in pins.items():
        if len(names) > 1:
            issues.append({"severity": "error", "issue": f"pin {pin} assigned to several ports", "ports": names})
    ts = A.parse_timing_summary(E.tcl("report_timing_summary -no_header -no_detailed_paths -return_string", 900))
    for ct in ts["check_timing"]:
        txt = ct["issue"]
        sev = "warning"
        fix = None
        if "no clock" in txt or "unconstrained internal endpoints" in txt:
            sev = "error"
            fix = "create_clock on the clock input port (xdc_set kind=clock); IP-generated clocks are automatic"
        elif "no input delay" in txt:
            fix = "set_input_delay for synchronous inputs, or set_false_path -from for async inputs (buttons, switches)"
        elif "no output delay" in txt:
            fix = "set_output_delay for synchronous outputs, or set_false_path -to for LEDs / slow outputs"
        elif "generated clocks that are not connected" in txt or "combinational loop" in txt:
            sev = "error"
        issues.append({"severity": sev, "issue": f"{ct['count']} {txt}", **({"fix": fix} if fix else {})})
    clocks = E.q("::ef::q_clocks", 120)
    if not clocks:
        issues.append({"severity": "error", "issue": "design has no clocks defined",
                       "fix": "xdc_set [{'kind':'clock','port':'<clk port>','freq_mhz':100}]"})
    try:
        pairs = E.q("::ef::q_clock_pairs", 900)
        for p in pairs:
            if not p["related"] and "False" not in p.get("exception", "") and "Clock Group" not in p.get("exception", ""):
                issues.append({"severity": "warning", "issue": f"timed crossing between unrelated clocks {p['from']} -> {p['to']}",
                               "fix": "verify synchronizers, then xdc_set kind=async_clocks",
                               "xdc": f"set_clock_groups -asynchronous -group [get_clocks -include_generated_clocks {{{p['from_root']}}}] "
                                      f"-group [get_clocks -include_generated_clocks {{{p['to_root']}}}]"})
    except Exception:
        pass
    issues += _xdc_log_issues()
    errors = sum(1 for i in issues if i["severity"] == "error")
    return {"design": d, "ok_for_bitstream": not any("PACKAGE_PIN" in i["issue"] or "IOSTANDARD" in i["issue"]
                                                     or "several ports" in i["issue"] for i in issues),
            "errors": errors, "warnings": len(issues) - errors, "issues": issues, "waived": ts["waived"],
            "ports": ports, "clocks": [{"name": c["name"], "period": c["period"], "source": c["source"]} for c in clocks]}
