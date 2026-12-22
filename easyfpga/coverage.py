"""What did the testbench NOT exercise?  MIT License.

A PASS only covers what the testbench touches. Two cheap, licence-free measurements expose the rest:
  * modules that are part of the design but never instantiated below the testbench (source-level hierarchy);
  * signals that never changed during the simulation (toggle counts from the xsim SAIF dump).
"""
from __future__ import annotations

import re
from pathlib import Path

VLOG = {".v", ".sv"}
VHDL = {".vhd", ".vhdl"}
_VLOG_JUNK = re.compile(r'"(?:\\.|[^"\\\n])*"|//[^\n]*|/\*.*?\*/|\(\*(?!\s*\)).*?\*\)', re.S)


def _balanced(s: str, i: int) -> int:
    """Index just after the ')' matching the '(' at s[i]; -1 if unbalanced."""
    depth = 0
    for j in range(i, len(s)):
        if s[j] == "(":
            depth += 1
        elif s[j] == ")":
            depth -= 1
            if not depth:
                return j + 1
    return -1


def _skip_ws(s: str, i: int) -> int:
    while i < len(s) and s[i].isspace():
        i += 1
    return i


def _vlog_instances(body: str, names: set[str]) -> dict[str, str]:
    """{instance name: module} for `mod #(...) inst [range] ( ... )` where mod is a known module."""
    out = {}
    for m in re.finditer(r"[A-Za-z_]\w*", body):
        if m.group(0) not in names:
            continue
        i = _skip_ws(body, m.end())
        if i < len(body) and body[i] == "#":
            i = _skip_ws(body, i + 1)
            if i >= len(body) or body[i] != "(":
                continue
            i = _balanced(body, i)
            if i < 0:
                continue
            i = _skip_ws(body, i)
        k = re.compile(r"([A-Za-z_]\w*)\s*(?:\[[^\]]*\]\s*)?\(").match(body, i)
        if k:
            out[k.group(1)] = m.group(0)
    return out


def _vlog_constants(body: str) -> set[str]:
    """Parameters, localparams and loop variables: they are in the SAIF dump but are not signals."""
    seg = []
    i = _skip_ws(body, 0)
    if i < len(body) and body[i] == "#":
        i = _skip_ws(body, i + 1)
        seg.append(body[i:_balanced(body, i)] if i < len(body) and body[i] == "(" else "")
    seg += re.findall(r"\b(?:parameter|localparam)\b([^;]*);", body)
    out = set(re.findall(r"([A-Za-z_]\w*)\s*(?:\[[^\]]*\]\s*)?(?<![<>=!])=(?!=)", " ".join(seg)))
    for names in re.findall(r"\b(?:integer|genvar|int)\s+([\w\s,]+)[;=]", body):
        out |= set(re.findall(r"[A-Za-z_]\w*", names))
    return out


def module_graph(files) -> dict[str, dict]:
    """{module: {"file": path, "insts": {instance: child module}, "consts": {...}}} for Verilog/SV/VHDL files."""
    bodies, vhdl = {}, {}
    for f in files:
        ext = Path(f).suffix.lower()
        if ext not in VLOG | VHDL:
            continue
        try:
            txt = Path(f).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if ext in VLOG:
            txt = _VLOG_JUNK.sub(" ", txt)
            for m in re.finditer(r"\bmodule\s+(?:automatic\s+|static\s+)?([A-Za-z_]\w*)(.*?)\bendmodule\b", txt, re.S):
                bodies[m.group(1)] = (str(f), m.group(2))
        else:
            txt = re.sub(r"--[^\n]*", " ", txt).lower()
            for m in re.finditer(r"\bentity\s+(\w+)\s+is\b", txt):
                vhdl.setdefault(m.group(1), (str(f), ""))
            for m in re.finditer(r"\barchitecture\s+\w+\s+of\s+(\w+)\s+is\b(.*?)(?=\barchitecture\s+\w+\s+of\b|\Z)", txt, re.S):
                vhdl[m.group(1)] = (vhdl.get(m.group(1), (str(f),))[0], m.group(2))
    names = set(bodies) | set(vhdl)
    graph = {n: {"file": f, "insts": _vlog_instances(b, names - {n}), "consts": _vlog_constants(b)}
             for n, (f, b) in bodies.items()}
    inst = re.compile(r"(\w+)\s*:\s*(?:entity\s+(?:\w+\.)?(\w+)|(?:component\s+)?(\w+)\s+(?:generic|port)\s+map)")
    for n, (f, b) in vhdl.items():
        graph[n] = {"file": f, "insts": {i: c or d for i, c, d in inst.findall(b) if (c or d) in names},
                    "consts": set(re.findall(r"\bconstant\s+(\w+)", b))}
    return graph


def reachable(graph: dict, top: str) -> set[str]:
    seen, todo = set(), [top]
    while todo:
        n = todo.pop()
        if n in graph and n not in seen:
            seen.add(n)
            todo += graph[n]["insts"].values()
    return seen


def toggles(saif: Path, graph: dict, tb: str) -> dict[str, dict[str, bool]]:
    """{module: {signal: changed at least once in any instance}} from a SAIF file written by xsim."""
    out: dict[str, dict[str, bool]] = {}
    stack: list = []      # module owning each open INSTANCE; None for other parentheses
    sig = re.compile(r"\s*\((\S+)\s+\(T0 .*\(TC\s+(\d+)\)")
    with open(saif, encoding="utf-8", errors="replace") as fp:
        for line in fp:
            s = line.strip()
            if s.startswith("(INSTANCE"):
                name = s.split()[-1].replace("\\", "")
                parent = next((m for m in reversed(stack) if m), None)
                if parent is None:
                    stack.append(tb)
                else:  # generate blocks, functions and named blocks are not modules: they belong to their parent
                    leaf = re.sub(r"\[\d+\]$", "", re.split(r"[./]", name)[-1])
                    stack.append(graph.get(parent, {"insts": {}})["insts"].get(leaf, parent))
                continue
            m = sig.match(line)
            if m:
                owner = next((x for x in reversed(stack) if x), None)
                if owner:
                    base = re.sub(r"(\[\d+\])+$", "", m.group(1).replace("\\", ""))
                    d = out.setdefault(owner, {})
                    d[base] = d.get(base, False) or int(m.group(2)) > 0
                continue
            if s == ")":
                if stack:
                    stack.pop()
            elif s.startswith("(") and s.count("(") > s.count(")"):
                stack.append(None)
    return out


def analyse(files, design_top: str, tb: str, saif: Path | None = None, limit: int = 25) -> dict:
    """Coverage summary of testbench `tb` for the design below `design_top`."""
    graph = module_graph(files)
    design, simulated = reachable(graph, design_top), reachable(graph, tb)
    if not design or not simulated:
        return {"note": "module hierarchy could not be read from the sources"}
    missed = sorted(design - simulated - {design_top}) + ([design_top] if design_top not in simulated else [])
    out = {"design_modules": len(design), "simulated_modules": len(design & simulated),
           "never_simulated": [{"module": m, "file": graph[m]["file"]} for m in missed]}
    if saif and Path(saif).exists():
        t = {m: {k: v for k, v in s.items() if k not in graph[m]["consts"]}
             for m, s in toggles(Path(saif), graph, tb).items() if m in design}
        total = sum(len(s) for s in t.values())
        hit = sum(sum(s.values()) for s in t.values())
        out["signals"] = total
        out["signal_toggle_pct"] = round(100.0 * hit / total, 1) if total else None
        out["never_toggled"] = [{"module": m, "signals": dead[:limit], **({"more": len(dead) - limit} if len(dead) > limit else {})}
                                for m, s in sorted(t.items()) if (dead := sorted(k for k, v in s.items() if not v))]
    return out
