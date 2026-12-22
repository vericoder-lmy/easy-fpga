"""Board profiles: pins, clocks and I/O standards as data, so package pins are never guessed.  MIT License."""
from __future__ import annotations

import csv
import json
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from .. import locator
from .core import E, ToolError

BUILTIN = Path(__file__).resolve().parent.parent / "boards"
PIN_RE = re.compile(r"[A-Z]{1,2}\d{1,2}")


def _user_dir() -> Path:
    return locator.ef_home() / "boards"


def _load(name: str) -> dict:
    key = name.strip().lower()
    for d in (_user_dir(), BUILTIN):  # a user profile overrides the built-in one
        f = d / f"{key}.json"
        if f.exists():
            b = json.loads(f.read_text(encoding="utf-8"))
            b["file"] = str(f)
            return b
    raise ToolError(f"unknown board '{name}'. Available: {[b['name'] for b in board_list()['boards']]}. "
                    "Create one with board_import from the vendor's pin table or master XDC.")


def _signals(b: dict) -> dict[str, dict]:
    """Every signal name of the board (native names, aliases, add-on module signals) -> pin data."""
    out = {k: {**v, "signal": k} for k, v in b["pins"].items()}
    for ex, table in b.get("expansions", {}).items():
        for sig, native in table.get("signals", {}).items():
            out[f"{ex}.{sig}"] = {**b["pins"][native], "signal": native}
    for alias, native in b.get("aliases", {}).items():
        out.setdefault(alias, {**b["pins"][native], "signal": native})
    return out


# ===================================================================== tools
def board_list() -> dict:
    """List known boards (name, part, number of pins). Use a board name with project_create(board=...) and
    board_apply so that package pins come from data instead of guesses."""
    seen = {}
    for d in (_user_dir(), BUILTIN):
        for f in sorted(d.glob("*.json")) if d.exists() else []:
            try:
                b = json.loads(f.read_text(encoding="utf-8"))
                seen.setdefault(b["name"], {"name": b["name"], "title": b.get("title", ""), "part": b["part"],
                                            "pins": len(b["pins"]), "file": str(f)})
            except Exception as e:  # noqa
                seen.setdefault(f.stem, {"name": f.stem, "error": str(e), "file": str(f)})
    return {"boards": list(seen.values())}


def board_info(board: str, search: str = "") -> dict:
    """Pins of a board: signal -> package pin, I/O standard, clock frequency, notes. search filters by signal, pin or
    note (e.g. 'uart', 'GPIO0', 'T19'). Add-on modules are listed as <expansion>.<signal>."""
    b = _load(board)
    sig = _signals(b)
    if search:
        q = search.lower()
        sig = {k: v for k, v in sig.items() if q in k.lower() or q == v["pin"].lower() or q in v.get("note", "").lower()
               or q in v["signal"].lower()}
    return {**{k: b.get(k) for k in ("name", "title", "part", "iostandard", "notes", "source")},
            "expansions": {k: v.get("note", "") for k, v in b.get("expansions", {}).items()},
            **({"ps": {k: v for k, v in b["ps"].items() if k != "config"}} if b.get("ps") else {}), "signals": sig}


def board_apply(board: str, ports: dict, file: str = "easyfpga.xdc", bitstream: bool = True) -> dict:
    """Constrain top-level ports from the board profile. ports maps YOUR port to a board signal:
    {"clk": "PL_GCLK", "led0": "FPGA_LED0", "rx": {"signal": "GPIO0_35", "pull": "up"}, "gpio[0]": "GPIO1_0"}.
    Writes pin + IOSTANDARD (and create_clock for clock signals, and CFGBVS/CONFIG_VOLTAGE) with xdc_set. Refuses
    unknown signals, a pin used twice, and a project whose part differs from the board."""
    from .xdc import xdc_set
    b = _load(board)
    p = E.require_project()
    if p.get("part", "").lower() != b["part"].lower():
        raise ToolError(f"project part is {p.get('part')} but board {b['name']} carries {b['part']}")
    sig = _signals(b)
    low = {k.lower(): k for k in sig}
    cons, used, problems, mapped = [], {}, [], {}
    for port, want in ports.items():
        w = dict(want) if isinstance(want, dict) else {"signal": want}
        key = low.get(str(w.pop("signal", "")).lower())
        if not key:
            name = str(want if not isinstance(want, dict) else want.get("signal"))
            near = [k for k in sig if name.lower() in k.lower()][:8]
            problems.append(f"{port}: no signal '{name}' on {b['name']}" + (f" (similar: {near})" if near else ""))
            continue
        s = sig[key]
        if s["pin"] in used:
            problems.append(f"{port}: pin {s['pin']} is already used by {used[s['pin']]}")
            continue
        used[s["pin"]] = port
        mapped[port] = f"{s['signal']} ({s['pin']})"
        cons.append({"kind": "pin", "port": port, "pin": s["pin"],
                     "iostandard": s.get("iostandard", b.get("iostandard", "LVCMOS33")),
                     **({"pull": s["pull"]} if s.get("pull") else {}), **w})
        if s.get("freq_mhz"):
            cons.append({"kind": "clock", "port": port, "freq_mhz": s["freq_mhz"]})
    if problems:
        raise ToolError("nothing was written: " + "; ".join(problems))
    if bitstream:
        cons.append({"kind": "bitstream", "config_voltage": b.get("config_voltage", "3.3"), "cfgbvs": b.get("cfgbvs", "VCCO")})
    r = xdc_set(cons, file)
    r["mapped"] = mapped
    notes = {port: sig[low[str(w["signal"] if isinstance(w, dict) else w).lower()]].get("note") for port, w in ports.items()}
    r["notes"] = {k: v for k, v in notes.items() if v}
    return r


def _xlsx_rows(path: Path) -> list[list[str]]:
    """Rows of the first worksheet (standard library only)."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(path) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ElementTree.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", ns):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{ns['m']}}}t")))
        rows = []
        for r in ElementTree.fromstring(z.read("xl/worksheets/sheet1.xml")).findall(".//m:row", ns):
            cells = []
            for c in r.findall("m:c", ns):
                v = c.find("m:v", ns)
                if v is not None and v.text:
                    cells.append(shared[int(v.text)] if c.get("t") == "s" else v.text)
            rows.append(cells)
        return rows


def board_import(name: str, source: str, part: str, title: str = "", clocks: dict | None = None,
                 iostandard: str = "LVCMOS33") -> dict:
    """Create a board profile from the vendor's pin table: .xlsx / .csv (any row with a package pin such as 'T19' next
    to a signal name) or a master .xdc. clocks: {"signal": freq_mhz} for the oscillator inputs. Saved in the user
    profile folder; review it with board_info and check notes/voltages against the schematic."""
    src = Path(source)
    if not src.exists():
        raise ToolError(f"{src} not found")
    pins: dict[str, dict] = {}
    skipped = []
    if src.suffix.lower() == ".xdc":
        txt = re.sub(r"^\s*#+\s*(?=set_property)", "", src.read_text(encoding="utf-8", errors="replace"), flags=re.M)
        for line in txt.splitlines():
            port = re.search(r"get_ports\s*(?:\{\s*([^\s}]+)\s*\}|([^\s\]{}]+(?:\[\d+\])?))", line)
            if not port:
                continue
            e = pins.setdefault(port.group(1) or port.group(2), {})
            for prop, key in (("PACKAGE_PIN", "pin"), ("IOSTANDARD", "iostandard")):
                m = re.search(prop + r"\s+([A-Za-z0-9_]+)", line)
                if m:
                    e[key] = m.group(1)
        pins = {k: v for k, v in pins.items() if v.get("pin")}
    else:
        if src.suffix.lower() == ".xlsx":
            rows = _xlsx_rows(src)
        else:
            with open(src, encoding="utf-8-sig", errors="replace", newline="") as fp:
                rows = list(csv.reader(fp))
        for row in rows:
            cells = [str(c).strip() for c in row if str(c).strip()]
            i = next((i for i, c in enumerate(cells) if PIN_RE.fullmatch(c)), None)
            names = [c for j, c in enumerate(cells) if j != i and re.fullmatch(r"[A-Za-z_][\w\[\]./+-]*", c)]
            if i is None or not names:
                skipped.append(cells)
                continue
            pins[names[0]] = {"pin": cells[i]}
    if not pins:
        raise ToolError("no pins recognised: expected a package pin (e.g. T19) and a signal name on each row")
    dup = {v["pin"] for v in pins.values() if sum(w["pin"] == v["pin"] for w in pins.values()) > 1}
    for sig, mhz in (clocks or {}).items():
        if sig not in pins:
            raise ToolError(f"clock signal '{sig}' is not in the table")
        pins[sig]["freq_mhz"] = float(mhz)
    b = {"name": name.lower(), "title": title or name, "part": part, "iostandard": iostandard, "pins": pins,
         "source": src.name}
    f = _user_dir() / f"{name.lower()}.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(b, indent=1, ensure_ascii=False), encoding="utf-8")
    return {"file": str(f), "pins": len(pins), "duplicate_pins": sorted(dup), "skipped_rows": skipped[:10]}
