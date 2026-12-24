"""The block in the user's Vivado_init.tcl that starts the bridge in every Vivado GUI.  MIT License.

The file is handled as bytes: comments in any encoding (GBK ...) stay exactly as they are, and removing the block gives
back the file as it was."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

BEGIN, END = b"# >>> easy-fpga gui-hook >>>", b"# <<< easy-fpga gui-hook <<<"
_BLOCK = re.compile(rb"(?:\r?\n)?" + re.escape(BEGIN) + rb".*?" + re.escape(END) + rb"[ \t]*(?:\r?\n|\Z)", re.S)


def init_file() -> Path:
    if sys.platform == "win32":
        return Path(os.environ["APPDATA"]) / "Xilinx" / "Vivado" / "Vivado_init.tcl"
    return Path.home() / ".Xilinx" / "Vivado" / "Vivado_init.tcl"


def tcl_word(p: str | Path) -> str:
    """A path as Tcl word in plain ASCII, so it does not matter in which encoding Vivado reads the script."""
    s = str(p).replace("\\", "/")
    if s.isascii() and not set(s) & set("{}"):
        return "{" + s + "}"
    u = s.encode("utf-16-be")
    codes = [u[i] << 8 | u[i + 1] for i in range(0, len(u), 2)]
    return '"' + "".join(chr(c) if c < 128 and (chr(c).isalnum() or chr(c) in "/:._-") else f"\\u{c:04x}" for c in codes) + '"'


def _raw() -> bytes:
    f = init_file()
    return f.read_bytes() if f.exists() else b""


def block() -> str:
    """The installed block, empty if there is none."""
    m = _BLOCK.search(_raw())
    return m[0].decode("ascii", "replace") if m else ""


def remove() -> bool:
    raw = _raw()
    new = _BLOCK.sub(b"", raw)
    if new == raw:
        return False
    if new.strip():
        init_file().write_bytes(new)
    else:
        init_file().unlink()
    return True


def install(tcl_dir: Path) -> Path:
    remove()
    raw, f = _raw(), init_file()
    nl = b"\r\n" if b"\r\n" in raw else b"\n"
    line = f"catch {{source {tcl_word(tcl_dir / 'ef_gui_hook.tcl')}}}".encode("ascii")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(raw + nl + BEGIN + nl + line + nl + END + nl)
    return f
