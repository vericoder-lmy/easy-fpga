"""Find Vivado installations (Windows + Linux).  MIT License."""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import string
import sys
from pathlib import Path

IS_WIN = sys.platform == "win32"
EXE = ".bat" if IS_WIN else ""


def ef_home() -> Path:
    h = os.environ.get("EASYFPGA_HOME")
    p = Path(h) if h else Path.home() / ".easyfpga"
    p.mkdir(parents=True, exist_ok=True)
    return p


def load_config() -> dict:
    f = ef_home() / "config.json"
    if f.exists():
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def save_config(cfg: dict) -> None:
    (ef_home() / "config.json").write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")


def _root_from_any(p: str) -> Path | None:
    """Accept an install root (…/Vivado/2022.1), its bin dir, or the vivado(.bat) path."""
    if not p:
        return None
    path = Path(p)
    if path.is_file():
        path = path.parent
    if path.name.lower() == "bin":
        path = path.parent
    if (path / "bin" / f"vivado{EXE}").exists():
        return path
    return None


def _version_of(root: Path) -> str:
    m = re.search(r"(20\d\d\.\d(?:\.\d)?)", str(root))
    return m.group(1) if m else "0"


def _vkey(v: str):
    return tuple(int(x) for x in re.findall(r"\d+", v)) or (0,)


def _shortcuts() -> list[str]:
    """vivado.bat of the Start menu entries: finds Vivado in any folder (Windows)."""
    out = []
    for v in ("ProgramData", "APPDATA") if IS_WIN else ():
        base = Path(os.environ.get(v) or "?") / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        for f in base.glob("**/*Vivado*.lnk"):
            try:
                raw = f.read_bytes()
            except OSError:
                continue
            for k in (0, 1):  # the arguments are UTF-16 at an even or odd position
                out += re.findall(r"[A-Za-z]:[\\/][^\x00-\x1f\"<>|?*:]*?[\\/]bin[\\/]vivado\.bat", raw[k:].decode("utf-16-le", "ignore"))
    return out


def candidates() -> list[Path]:
    seen: dict[str, Path] = {}

    def add(p):
        r = _root_from_any(str(p)) if p else None
        if r:
            seen[str(r).lower()] = r

    cfg = load_config()
    add(cfg.get("vivado"))
    add(os.environ.get("EASYFPGA_VIVADO"))
    add(os.environ.get("XILINX_VIVADO"))
    w = shutil.which("vivado")
    if w:
        add(w)
    patterns = []
    if IS_WIN:
        for d in string.ascii_uppercase:
            if not os.path.exists(f"{d}:\\"):
                continue
            for sub in ("Xilinx/Vivado/*", "Software/Xilinx/Vivado/*", "Xilinx/*/Vivado",
                        "AMD/Vivado/*", "AMD/*/Vivado", "AMDDesignTools/*/Vivado",
                        "Program Files/Xilinx/Vivado/*", "Tools/Xilinx/Vivado/*"):
                patterns.append(f"{d}:/{sub}")
    else:
        for base in ("/tools/Xilinx", "/opt/Xilinx", os.path.expanduser("~/Xilinx"), "/opt/amd", "/tools/AMD"):
            patterns += [f"{base}/Vivado/*", f"{base}/*/Vivado"]
    for pat in patterns:
        for g in glob.glob(pat):
            add(g)
    for p in _shortcuts():
        add(p)
    return sorted(seen.values(), key=lambda r: _vkey(_version_of(r)), reverse=True)


def describe(root: Path) -> dict:
    b = root / "bin"
    return {
        "root": str(root),
        "version": _version_of(root),
        "vivado": str(b / f"vivado{EXE}"),
        "xvlog": str(b / f"xvlog{EXE}"),
        "xvhdl": str(b / f"xvhdl{EXE}"),
        "xelab": str(b / f"xelab{EXE}"),
        "xsim": str(b / f"xsim{EXE}"),
    }


def find(prefer: str | None = None) -> dict:
    cands = candidates()
    if not cands:
        raise FileNotFoundError(
            "No Vivado installation found. Set EASYFPGA_VIVADO to the install root "
            "(e.g. D:/Xilinx/Vivado/2022.1) or run: easy-fpga config --vivado <path>")
    if prefer:
        for c in cands:
            if _version_of(c) == prefer or str(c).lower() == str(prefer).lower():
                return describe(c)
    return describe(cands[0])
