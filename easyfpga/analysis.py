"""Report parsing + timing diagnosis engine.  MIT License.

Turns Vivado text reports into structured data and turns failing timing
paths into ranked, concrete fix suggestions (the part most AI FPGA tools
leave to the model's guesswork).
"""
from __future__ import annotations

import re

NUM = r"-?\d+(?:\.\d+)?"


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


# ----------------------------------------------------------------- tables
def parse_pipe_tables(text: str) -> list[dict]:
    """Parse Vivado '| a | b |' tables -> [{title, headers, rows:[{hdr: val}]}]."""
    tables, cur, title, last_text = [], None, "", ""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("|") and s.endswith("|"):
            cells = [c.strip() for c in s.strip("|").split("|")]
            if cur is None:
                cur = {"title": last_text, "headers": cells, "rows": []}
            else:
                row = dict(zip(cur["headers"], cells))
                cur["rows"].append(row)
        elif s.startswith("+") and set(s) <= set("+-="):
            continue
        else:
            if cur is not None:
                tables.append(cur)
                cur = None
            if s and not set(s) <= set("-="):
                last_text = s
    if cur is not None:
        tables.append(cur)
    return tables


def parse_utilization(text: str) -> dict:
    keys = {
        "Slice LUTs": "LUT", "CLB LUTs": "LUT", "LUT as Logic": "LUT_logic", "LUT as Memory": "LUT_mem",
        "Slice Registers": "FF", "CLB Registers": "FF", "Register as Flip Flop": "FF_flop",
        "Block RAM Tile": "BRAM", "DSPs": "DSP", "Bonded IOB": "IO", "BUFGCTRL": "BUFG",
        "MMCME2_ADV": "MMCM", "PLLE2_ADV": "PLL", "MMCM": "MMCM", "PLL": "PLL", "URAM": "URAM",
        "F7 Muxes": "F7MUX", "CARRY4": "CARRY4", "CARRY8": "CARRY8", "Slice": "SLICE",
    }
    out = {}
    for t in parse_pipe_tables(text):
        if "Used" not in t["headers"]:
            continue
        name_col = t["headers"][0]
        for r in t["rows"]:
            name = r.get(name_col, "").split("*")[0].strip()
            key = keys.get(name)
            if not key or key in out:
                continue
            used = _f(r.get("Used"))
            avail = _f(r.get("Available"))
            util = _f(r.get("Util%"))
            if used is None:
                continue
            out[key] = {"used": used, "available": avail, "util_pct": util, "name": name}
    return out


def parse_hier_utilization(text: str, limit: int = 40) -> list[dict]:
    for t in parse_pipe_tables(text):
        h = t["headers"]
        if h and h[0].strip() == "Instance":
            rows = []
            for r in t["rows"][:limit]:
                rows.append({k.strip(): v for k, v in r.items()})
            return rows
    return []


def parse_power(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        m = re.match(r"\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|", line.strip())
        if not m:
            continue
        k, v = m.group(1), m.group(2)
        for want, key in (("Total On-Chip Power (W)", "total_w"), ("Dynamic (W)", "dynamic_w"),
                          ("Device Static (W)", "static_w"), ("Junction Temperature (C)", "junction_c"),
                          ("Confidence Level", "confidence")):
            if k == want and key not in out:
                out[key] = _f(v) if key != "confidence" else v
    return out


# ----------------------------------------------------------------- timing summary
TIMING_COLS = {
    "WNS(ns)": "WNS", "TNS(ns)": "TNS", "TNS Failing Endpoints": "TNS_failing", "TNS Total Endpoints": "TNS_total",
    "WHS(ns)": "WHS", "THS(ns)": "THS", "THS Failing Endpoints": "THS_failing", "THS Total Endpoints": "THS_total",
    "WPWS(ns)": "WPWS", "TPWS(ns)": "TPWS", "TPWS Failing Endpoints": "TPWS_failing",
    "TPWS Total Endpoints": "TPWS_total",
}


def _timing_section(lines: list[str], title: str) -> list[tuple[list[str], dict]]:
    """Rows of one '| <title>' section of report_timing_summary as (names, {column: value}).
    Numbers are right-aligned under their header, so columns are matched by end position: blank cells
    (e.g. a clock that only has a pulse-width check) do not shift the values."""
    rows, cols, inside = [], [], False
    for l in lines:
        s = l.strip()
        if s.startswith("| "):
            if set(s) <= set("|- "):
                continue
            if inside:
                break
            inside = s[2:].strip() == title
            continue
        if not inside or not s or set(s) <= set("- "):
            continue
        if "WNS(ns)" in l:
            cols = [(m.end(), TIMING_COLS[m.group(0)]) for m in re.finditer(r"\S+(?: \S+)*", l)
                    if m.group(0) in TIMING_COLS]
            continue
        names, vals = [], {}
        for m in re.finditer(r"\S+", l):
            key = next((k for e, k in cols if abs(e - m.end()) <= 1), None)
            if key and re.fullmatch(NUM + r"|NA|-?inf", m.group(0)):
                vals[key] = _f(m.group(0))
            else:
                names.append(m.group(0))
        if vals and names:
            rows.append((names, vals))
    return rows


def parse_timing_summary(text: str) -> dict:
    """Design totals, per-clock / inter-clock / path-group tables and check_timing findings. Ports that already
    have a false-path exception are listed under "waived", not under "check_timing" (they are not a problem)."""
    out: dict = {"design": {}, "clocks": [], "inter_clocks": [], "path_groups": [], "check_timing": [], "waived": []}
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if "WNS(ns)" in line and "TNS(ns)" in line and not out["design"]:
            for j in range(i + 1, min(i + 5, len(lines))):
                vals = lines[j].split()
                if vals and re.fullmatch(NUM + "|NA|inf", vals[0]):
                    out["design"] = {k: _f(v) for k, v in zip(TIMING_COLS.values(), vals)}
                    break
    for names, vals in _timing_section(lines, "Intra Clock Table"):
        out["clocks"].append({"clock": names[0], **vals})
    for names, vals in _timing_section(lines, "Inter Clock Table"):
        out["inter_clocks"].append({"from": names[0], "to": names[-1], **vals})
    for names, vals in _timing_section(lines, "Other Path Groups Table"):
        out["path_groups"].append({"group": names[0], "from": names[1] if len(names) > 1 else "",
                                   "to": names[2] if len(names) > 2 else "", **vals})
    for m in re.finditer(r"^\s*There (?:are|is) (\d+) (.+?)\.?[ \t]*(?:\((HIGH|MEDIUM|LOW)\))?[ \t]*$", text, re.M):
        if int(m.group(1)):
            item = {"count": int(m.group(1)), "issue": m.group(2).strip()}
            out["waived" if "false path constraint" in item["issue"] else "check_timing"].append(item)
    d = out["design"]
    if d:
        out["setup_met"] = d.get("WNS") is None or d["WNS"] >= 0
        out["hold_met"] = d.get("WHS") is None or d["WHS"] >= 0
        out["pulse_width_met"] = d.get("WPWS") is None or d["WPWS"] >= 0
        out["all_met"] = out["setup_met"] and out["hold_met"] and out["pulse_width_met"]
    return out


def parse_path_summary(summary: str) -> dict:
    p: dict = {}
    m = re.search(r"Slack(?:\s*\((\w+)\))?\s*:\s*(" + NUM + r")", summary)
    if m:
        p["met"] = (m.group(1) or "").upper() != "VIOLATED"
        p["slack"] = float(m.group(2))
    m = re.search(r"Data Path Delay:\s*(" + NUM + r")ns\s*\(logic (" + NUM + r")ns \((" + NUM + r")%\)\s*route ("
                  + NUM + r")ns \((" + NUM + r")%\)\)", summary)
    if m:
        p.update(datapath=float(m.group(1)), logic_delay=float(m.group(2)), logic_pct=round(float(m.group(3))),
                 route_delay=float(m.group(4)), route_pct=round(float(m.group(5))))
    m = re.search(r"Logic Levels:\s*(\d+)\s*(\(([^)]*)\))?", summary)
    if m:
        p["logic_levels"] = int(m.group(1))
        p["level_cells"] = m.group(3) or ""
    m = re.search(r"Clock Path Skew:\s*(" + NUM + ")", summary)
    if m:
        p["skew"] = float(m.group(1))
    m = re.search(r"Requirement:\s*(" + NUM + ")", summary)
    if m:
        p["requirement"] = float(m.group(1))
    m = re.search(r"Source:\s*(\S+)", summary)
    if m:
        p["source"] = m.group(1)
    m = re.search(r"Destination:\s*(\S+)", summary)
    if m:
        p["destination"] = m.group(1)
    m = re.search(r"Path Group:\s*(\S+)", summary)
    if m:
        p["group"] = m.group(1)
    m = re.search(r"Timing Exception:\s*(.+)", summary)
    if m:
        p["exception"] = m.group(1).strip()
    return p


# ----------------------------------------------------------------- diagnosis
def diagnose_path(raw: dict, delay_type: str = "max") -> dict:
    """raw = one element of ::ef::q_paths.  Returns facts + ranked advice."""
    props = raw.get("props", {})
    s = parse_path_summary(raw.get("summary", ""))
    slack = s.get("slack", _f(props.get("SLACK")))
    sclk, eclk = props.get("STARTPOINT_CLOCK", ""), props.get("ENDPOINT_CLOCK", "")
    spin, epin = props.get("STARTPOINT_PIN", ""), props.get("ENDPOINT_PIN", "")
    levels = s.get("logic_levels", _f(props.get("LOGIC_LEVELS")) or 0)
    req = s.get("requirement", _f(props.get("REQUIREMENT")))
    cells = raw.get("cell_types", {})
    fanout = raw.get("max_fanout", 0)
    facts = {
        "slack_ns": slack, "requirement_ns": req, "from": spin or s.get("source"), "to": epin or s.get("destination"),
        "start_clock": sclk, "end_clock": eclk, "logic_levels": levels,
        "logic_pct": s.get("logic_pct"), "route_pct": s.get("route_pct"), "skew_ns": s.get("skew"),
        "max_fanout": fanout, "max_fanout_net": raw.get("max_fanout_net"), "cell_types": cells,
        "level_cells": s.get("level_cells", ""), "exception": s.get("exception", props.get("EXCEPTION", "")),
    }
    advice: list[dict] = []

    def add(score, cat, text, xdc=None):
        a = {"score": score, "category": cat, "advice": text}
        if xdc:
            a["xdc"] = xdc
        advice.append(a)

    if slack is not None and slack >= 0:
        return {"facts": facts, "violated": False, "advice": []}

    is_io = (not spin or "/" not in spin) or (not epin or "/" not in epin)
    if delay_type == "min":
        if sclk and eclk and sclk != eclk:
            add(90, "hold-cdc", f"Hold violation between {sclk} -> {eclk}. If the clocks are asynchronous this path "
                "should not be timed: add set_clock_groups -asynchronous (after verifying a synchronizer exists).")
        add(70, "hold", "Hold violations on a post-route design usually come from large clock skew. Check that the "
            "clock uses a global buffer (BUFG) and is not generated by logic. On a post-synthesis design hold is "
            "expected to be fixed by the router - re-check after implementation.")
        if s.get("skew") is not None and abs(s["skew"]) > 0.5:
            add(85, "skew", f"Clock skew is {s['skew']} ns - excessive. Look for clocks driven from LUTs/fabric "
                "or regional buffers crossing regions.")
        return {"facts": facts, "violated": True, "advice": sorted(advice, key=lambda a: -a["score"])}

    if sclk and eclk and sclk != eclk:
        add(95, "cdc", f"Path crosses clock domains {sclk} -> {eclk}. If the clocks are unrelated it must not be "
            "timed as synchronous: verify a 2-FF synchronizer / async FIFO exists, then declare the clocks "
            "asynchronous.", xdc=f"set_clock_groups -asynchronous -group [get_clocks -include_generated_clocks {{{sclk}}}] "
            f"-group [get_clocks -include_generated_clocks {{{eclk}}}]")
    if is_io:
        add(80, "io", "Path starts/ends at a top-level port. Check set_input_delay/set_output_delay values match "
            "the board/peripheral datasheet, and pack the boundary register into the IOB.",
            xdc="set_property IOB TRUE [get_ports <port>]   ;# or register the signal right at the port")
    dsp = sum(v for k, v in cells.items() if k.startswith("DSP"))
    bram = sum(v for k, v in cells.items() if k.startswith("RAMB"))
    if dsp:
        add(85, "dsp", "Path goes through a DSP48. Enable its internal pipeline registers (AREG/BREG/MREG/PREG): add "
            "1-3 register stages around the multiplier in RTL so synthesis can absorb them into the DSP.")
    if bram:
        add(80, "bram", "Path goes through a block RAM output. Enable the BRAM output register (DOA_REG/DOB_REG = 1, "
            "i.e. one extra read-latency cycle) or register the RAM output before using it.")
    budget = None
    if req:
        budget = max(1, int(req / 0.55))  # ~0.5-0.6 ns per LUT+net level on 7-series
    lp = s.get("logic_pct") or 0
    rp = s.get("route_pct") or 0
    if levels and budget and levels > budget * 0.6 or lp >= 45:
        add(90, "logic-depth", f"Logic depth is {levels} levels ({s.get('level_cells','')})"
            + (f" with {lp}% of the delay in logic" if s.get("logic_pct") is not None else "")
            + f" for a {req} ns requirement. Insert a pipeline register in the middle of this "
            "combinational cone, split wide adders/comparators, or precompute values one cycle earlier. "
            "Synthesis option '-retiming' (synth_design) can also move registers automatically.")
    if fanout and fanout >= 40:
        add(85 if rp >= 50 else 70, "fanout", f"Net {raw.get('max_fanout_net')} has fanout {fanout}. Duplicate the "
            "driver register or limit fanout so placement can localize loads.",
            xdc=f"set_property MAX_FANOUT 32 [get_cells -of_objects [get_pins -leaf -filter {{DIRECTION==OUT}} "
            f"-of_objects [get_nets {{{raw.get('max_fanout_net')}}}]]]")
    if rp >= 60 and (not fanout or fanout < 40):
        add(75, "routing", f"Route delay dominates ({rp}%). Try a timing-driven implementation strategy "
            "(Performance_Explore / Performance_ExtraTimingOpt), phys_opt_design -directive AggressiveExplore, "
            "or floorplan the related logic into a pblock. Use strategy_explore to compare strategies in parallel.")
    if s.get("skew") is not None and s["skew"] < -0.4:
        add(70, "skew", f"Negative clock skew {s['skew']} ns eats the budget. Avoid clock gating in fabric and "
            "make sure the clock comes from a BUFG/MMCM output.")
    if req and req < 2.0:
        add(60, "requirement", f"Requirement is only {req} ns. If this is a multi-cycle operation by design, "
            "declare it (set_multicycle_path), otherwise reduce the clock frequency.")
    if not advice:
        add(50, "general", "Re-run implementation with Performance_Explore strategy and review the detailed path report.")
    return {"facts": facts, "violated": True, "advice": sorted(advice, key=lambda a: -a["score"])}


# ----------------------------------------------------------------- messages
MSG_RE = re.compile(r"^(ERROR|CRITICAL WARNING|WARNING|INFO): \[([^\]]+)\] (.*)$")


def failure_lines(log: str, limit: int = 8) -> list[str]:
    """Last log lines that are not INFO/progress. Tcl-level failures inside Vivado (e.g. an unreadable installation file)
    are printed without an ERROR tag, so parse_messages cannot see them."""
    skip = ("INFO:", "Command:", "Starting ", "Attempting ", "Using part", "Top:", "Time (s)", "---")
    return [x.strip()[:400] for x in log.splitlines() if x.strip() and not x.strip().startswith(skip)][-limit:]


def parse_messages(text: str, severities=("ERROR", "CRITICAL WARNING"), limit=60) -> list[dict]:
    seen, out = set(), []
    for line in text.splitlines():
        m = MSG_RE.match(line.strip())
        if not m or m.group(1) not in severities:
            continue
        key = (m.group(2), m.group(3)[:160])
        if key in seen:
            continue
        seen.add(key)
        msg = m.group(3)
        loc = re.search(r"\[([A-Za-z]:)?([^\[\]:]+):(\d+)\]\s*$", msg)
        item = {"severity": m.group(1), "id": m.group(2), "text": msg[:600]}
        if loc:
            item["file"] = (loc.group(1) or "") + loc.group(2)
            item["line"] = int(loc.group(3))
        out.append(item)
        if len(out) >= limit:
            break
    return out


def parse_drc(text: str, limit=60) -> list[dict]:
    out = []
    for m in re.finditer(r"^(\S+-\d+)#(\d+)\s+(Critical Warning|Error|Warning|Advisory)\s*\n(.+?)\n(.+?)(?:\n\n|\Z)",
                         text, re.M | re.S):
        out.append({"rule": m.group(1), "severity": m.group(3), "title": m.group(4).strip(),
                    "detail": re.sub(r"\s+", " ", m.group(5).split("Related violations:")[0]).strip()[:500]})
        if len(out) >= limit:
            break
    return out
