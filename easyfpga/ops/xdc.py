"""Constraint management: idempotent, generated, audited XDC.  MIT License.

Every constraint written by easy-fpga lives in a marked block
    # >>> ef:<id>
    ...
    # <<< ef:<id>
so setting the same pin/clock again REPLACES it instead of duplicating it,
and hand-written lines outside the blocks are never touched.
"""
from __future__ import annotations

import re
from pathlib import Path

from .core import E, ToolError, tq
from .project import _add_to_project, _resolve

BLOCK_RE = re.compile(r"# >>> ef:(?P<id>[^\n]+)\n(?P<body>.*?)# <<< ef:(?P=id)\n", re.S)


def _ports(expr: str) -> str:
    """'led[0]' -> [get_ports {led[0]}]; 'led[*]' / 'a b' -> [get_ports {...}]; pass-through if already Tcl."""
    expr = expr.strip()
    if expr.startswith("["):
        return expr
    return f"[get_ports {{{expr}}}]"


def _obj(expr: str, default: str = "cells") -> str:
    expr = expr.strip()
    if expr.startswith("["):
        return expr
    kind = {"cells": "get_cells", "pins": "get_pins", "ports": "get_ports", "clocks": "get_clocks"}[default]
    return f"[{kind} {{{expr}}}]"


def render(c: dict) -> tuple[str, str]:
    """Return (block_id, xdc_text) for one constraint spec."""
    k = c.get("kind")
    if k == "clock":
        if c.get("freq_mhz"):
            period = round(1000.0 / float(c["freq_mhz"]), 3)
        else:
            period = float(c["period_ns"])
        name = c.get("name") or re.sub(r"\W", "_", c["port"])
        wf = f" -waveform {{{c['waveform']}}}" if c.get("waveform") else ""
        return f"clock:{c['port']}", f"create_clock -period {period:.3f} -name {name}{wf} {_ports(c['port'])}"
    if k == "generated_clock":
        opts = ""
        for key, flag in (("divide_by", "-divide_by"), ("multiply_by", "-multiply_by")):
            if c.get(key):
                opts += f" {flag} {int(c[key])}"
        return (f"gclock:{c['name']}", f"create_generated_clock -name {c['name']} -source {_obj(c['source'], 'pins')}"
                f"{opts} {_obj(c['target'], 'pins')}")
    if k == "pin":
        props = {"PACKAGE_PIN": c["pin"], "IOSTANDARD": c.get("iostandard", "LVCMOS33")}
        for key, prop in (("pull", None), ("slew", "SLEW"), ("drive", "DRIVE"), ("diff_term", "DIFF_TERM")):
            if c.get(key):
                if key == "pull":
                    props[{"up": "PULLUP", "down": "PULLDOWN", "keeper": "KEEPER"}[c["pull"].lower()]] = "TRUE"
                else:
                    props[prop] = str(c[key]).upper()
        d = " ".join(f"{a} {b}" for a, b in props.items())
        return f"pin:{c['port']}", f"set_property -dict {{{d}}} {_ports(c['port'])}"
    if k == "iostandard":
        return f"iostd:{c['port']}", f"set_property IOSTANDARD {c['iostandard']} {_ports(c['port'])}"
    if k in ("input_delay", "output_delay"):
        cmd = "set_input_delay" if k == "input_delay" else "set_output_delay"
        clk = c["clock"]
        lines = [f"{cmd} -clock [get_clocks {{{clk}}}] -max {float(c['max']):.3f} {_ports(c['ports'])}"]
        if c.get("min") is not None:
            lines.append(f"{cmd} -clock [get_clocks {{{clk}}}] -min -add_delay {float(c['min']):.3f} {_ports(c['ports'])}")
        return f"{k}:{c['ports']}", "\n".join(lines)
    if k == "false_path":
        parts = []
        for key in ("from", "through", "to"):
            if c.get(key):
                parts.append(f"-{key} {_obj(c[key], c.get(key + '_type', 'cells'))}")
        if not parts:
            raise ToolError("false_path needs from/to/through")
        return f"fp:{c.get('id') or '|'.join(str(c.get(x, '')) for x in ('from', 'through', 'to'))}", \
            "set_false_path " + " ".join(parts)
    if k == "async_clocks":
        groups = " ".join(f"-group [get_clocks -include_generated_clocks {{{g}}}]" for g in c["clocks"])
        return f"async:{'|'.join(c['clocks'])}", f"set_clock_groups -asynchronous {groups}"
    if k == "multicycle":
        parts = []
        for key in ("from", "to"):
            if c.get(key):
                parts.append(f"-{key} {_obj(c[key], c.get(key + '_type', 'cells'))}")
        s = int(c.get("setup", 2))
        lines = [f"set_multicycle_path -setup {s} " + " ".join(parts),
                 f"set_multicycle_path -hold {int(c.get('hold', s - 1))} " + " ".join(parts)]
        return f"mcp:{c.get('from')}|{c.get('to')}", "\n".join(lines)
    if k == "max_delay":
        parts = [f"-{x} {_obj(c[x], c.get(x + '_type', 'cells'))}" for x in ("from", "to") if c.get(x)]
        dp = " -datapath_only" if c.get("datapath_only", True) else ""
        return f"maxd:{c.get('from')}|{c.get('to')}", f"set_max_delay{dp} {float(c['ns']):.3f} " + " ".join(parts)
    if k == "bitstream":
        lines = [f"set_property CFGBVS {c.get('cfgbvs', 'VCCO')} [current_design]",
                 f"set_property CONFIG_VOLTAGE {c.get('config_voltage', '3.3')} [current_design]"]
        if c.get("compress", True):
            lines.append("set_property BITSTREAM.GENERAL.COMPRESS TRUE [current_design]")
        if c.get("spi_buswidth"):
            lines.append(f"set_property BITSTREAM.CONFIG.SPI_BUSWIDTH {int(c['spi_buswidth'])} [current_design]")
        return "bitstream", "\n".join(lines)
    if k == "property":
        return f"prop:{c['property']}:{c['objects']}", f"set_property {c['property']} {c['value']} {c['objects']}"
    if k == "raw":
        if not c.get("id"):
            raise ToolError("raw constraints need an 'id' so they can be replaced later")
        return f"raw:{c['id']}", c["text"].strip()
    raise ToolError(f"unknown constraint kind '{k}'")


KINDS_DOC = """Constraint kinds (each dict needs 'kind'):
 clock          {port, freq_mhz | period_ns, name?, waveform?}
 generated_clock{name, source (pin), target (pin), divide_by?, multiply_by?}
 pin            {port: 'led[0]', pin: 'H5', iostandard='LVCMOS33', pull? up|down, slew? fast|slow, drive?}
 iostandard     {port: 'led[*]', iostandard}
 input_delay    {ports, clock, max, min?}        output_delay {ports, clock, max, min?}
 false_path     {from?, through?, to?, from_type? cells|pins|ports|clocks}
 async_clocks   {clocks: ['clkA', 'clkB']}       -> set_clock_groups -asynchronous
 multicycle     {from?, to?, setup=2, hold=setup-1}
 max_delay      {from?, to?, ns, datapath_only=True}
 bitstream      {cfgbvs='VCCO', config_voltage='3.3', compress=True, spi_buswidth?}
 property       {property, value, objects (Tcl expression)}
 raw            {id, text}  (arbitrary XDC, replaceable by id)"""


def _xdc_path(file: str) -> Path:
    p = Path(file)
    if not p.is_absolute() and len(p.parts) == 1:
        p = Path("constrs") / p
    return _resolve(str(p))


def xdc_set(constraints: list[dict], file: str = "easyfpga.xdc") -> dict:
    """Add or REPLACE constraints in an XDC file (idempotent upsert by pin/clock/port id) and add the file to
    constrs_1. Example: [{"kind":"clock","port":"clk","freq_mhz":100},
    {"kind":"pin","port":"led[0]","pin":"H5"}, {"kind":"bitstream"}].
    Kinds: clock, generated_clock, pin, iostandard, input_delay, output_delay, false_path, async_clocks,
    multicycle, max_delay, bitstream, property, raw (see the easy-fpga skill for fields)."""
    E.require_project()
    path = _xdc_path(file)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = path.read_text(encoding="utf-8") if path.exists() else \
        "# Constraints managed by easy-fpga. Blocks between '# >>> ef:' markers are regenerated;\n" \
        "# lines outside the markers are yours and are never modified.\n"
    blocks = {m.group("id"): m for m in BLOCK_RE.finditer(text)}
    changed, added = [], []
    for c in constraints:
        bid, body = render(c)
        block = f"# >>> ef:{bid}\n{body}\n# <<< ef:{bid}\n"
        if bid in blocks:
            text = BLOCK_RE.sub(lambda m: block if m.group("id") == bid else m.group(0), text)
            changed.append(bid)
        else:
            if not text.endswith("\n"):
                text += "\n"
            text += block
            added.append(bid)
        blocks = {m.group("id"): m for m in BLOCK_RE.finditer(text)}
    path.write_text(text, encoding="utf-8", newline="\n")
    _add_to_project([path], "constrs_1")
    out = {"file": str(path), "added": added, "replaced": changed}
    warn = _check_ports(constraints)
    if warn:
        out["warnings"] = warn
    return out


def _check_ports(constraints: list[dict]) -> list[str]:
    """If a design is open, verify that referenced ports exist."""
    try:
        if not E.tcl("current_design -quiet", 30):
            return []
        ports = set(E.tcl("get_ports -quiet", 60).split())
    except Exception:
        return []
    warn = []
    for c in constraints:
        for key in ("port", "ports"):
            v = c.get(key)
            if not v or v.startswith("[") or "*" in v:
                continue
            for name in v.split():
                if name not in ports:
                    warn.append(f"port '{name}' not found in the open design")
    return warn


def xdc_remove(ids: list[str], file: str = "easyfpga.xdc") -> dict:
    """Remove easy-fpga managed blocks by id (e.g. 'pin:led[0]', 'clock:clk')."""
    path = _xdc_path(file)
    text = path.read_text(encoding="utf-8")
    removed = []
    for bid in ids:
        new = BLOCK_RE.sub(lambda m: "" if m.group("id") == bid else m.group(0), text)
        if new != text:
            removed.append(bid)
        text = new
    path.write_text(text, encoding="utf-8", newline="\n")
    return {"removed": removed}


def xdc_show(file: str = "easyfpga.xdc") -> dict:
    """Show an XDC file with its managed block ids."""
    path = _xdc_path(file)
    if not path.exists():
        raise ToolError(f"{path} not found")
    text = path.read_text(encoding="utf-8")
    return {"file": str(path), "blocks": [m.group("id") for m in BLOCK_RE.finditer(text)], "text": text}


def pin_lookup(pins: list[str] | None = None, bank: int | None = None, clock_capable_only: bool = False,
               limit: int = 80) -> dict:
    """Look up package pins of the project part: bank, I/O type, clock-capable (MRCC/SRCC), differential pair.
    Filter by pin names or bank. Needs an open design (opens synthesis/RTL automatically)."""
    try:
        E.ensure_design("current")
    except ToolError:
        try:
            E.ensure_design("synth")
        except ToolError:
            E.ensure_design("rtl")
    sel = f"[get_package_pins -quiet {{{' '.join(pins)}}}]" if pins else "[get_package_pins -quiet]"
    flt = []
    if bank is not None:
        flt.append(f"BANK == {int(bank)}")
    if clock_capable_only:
        flt.append("IS_CLK_CAPABLE == 1")
    if flt and not pins:
        sel = f"[get_package_pins -quiet -filter {{{' && '.join(flt)}}}]"
    script = (f"set o {{}}; set n 0; foreach p {sel} {{ lappend o [::ef::jobj pin [::ef::jstr $p]"
              f" bank [::ef::jstr [::ef::gp BANK $p]] clock_capable [::ef::jstr [::ef::gp IS_CLK_CAPABLE $p]]"
              f" is_general_io [::ef::jstr [::ef::gp IS_GENERAL_PURPOSE $p]] diff_pair [::ef::jstr [::ef::gp DIFF_PAIR_PIN $p]]"
              f" site [::ef::jstr [::ef::gp SITE $p]] port [::ef::jstr [get_ports -quiet -of_objects $p]]];"
              f" if {{[incr n] >= {int(limit)}}} break }}; ::ef::jarr $o")
    return {"pins": E.q(script, 120)}
