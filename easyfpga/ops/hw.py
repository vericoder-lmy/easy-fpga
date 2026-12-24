"""Hardware in the loop: serial self-tests and program-then-verify with one verdict.  MIT License."""
from __future__ import annotations

import os
import re
import sys
import time
from pathlib import Path

from .. import hdl, locator
from . import sim
from .core import E, ToolError
from .project import _resolve


def _pyserial():
    try:
        import serial
        import serial.tools.list_ports
        return serial
    except ImportError:
        raise ToolError(f"pyserial is not installed: \"{sys.executable}\" -m pip install pyserial") from None


def serial_ports() -> dict:
    """List the serial (COM) ports of this computer with their USB description. Does not open them."""
    s = _pyserial()
    return {"ports": [{"port": p.device, "description": p.description, "hwid": p.hwid,
                       "usb": p.vid is not None} for p in sorted(s.tools.list_ports.comports(), key=lambda p: p.device)]}


def _pick_port(port: str) -> str:
    if port:
        return port
    usb = [p["port"] for p in serial_ports()["ports"] if p["usb"]]
    if len(usb) == 1:
        return usb[0]
    raise ToolError(f"pass port=...: found {usb or 'no'} USB serial port(s)")


def _step(raw) -> dict:
    if isinstance(raw, dict):
        return dict(raw)
    send, sep, expect = str(raw).partition("=>")
    return {"send": send.strip(), **({"expect": expect.strip()} if sep else {})}


def _hexbytes(s: str) -> bytes:
    try:
        return bytes.fromhex(re.sub(r"0[xX]|[,\s]", "", s))
    except ValueError:
        raise ToolError(f"not a hex byte string: {s!r}") from None


def serial_test(steps: list, port: str = "", baud: int = 115200, eol: str = "\r\n", timeout_s: float = 1.0,
                stop_on_fail: bool = False) -> dict:
    """Talk to the running FPGA over UART and judge the answers. steps: "send => expected reply" strings, e.g.
    ["rd 0 => 55AA0002", "wr 8 3 => OK"], or dicts {send, expect?, match?: exact|contains|regex, hex?: true (send/expect
    are hex bytes, no line ending), timeout_s?, delay_s? (wait before sending), name?}. A step without expect just
    records the reply. port may be empty when exactly one USB serial port exists. Returns verdict + every exchange."""
    serial = _pyserial()
    if not steps:
        raise ToolError("no steps given")
    port = _pick_port(port)
    try:
        ser = serial.serial_for_url(port, baudrate=baud, timeout=timeout_s)
    except (serial.SerialException, OSError) as e:
        raise ToolError(f"cannot open {port}: {e} (is another serial terminal using it?)") from None
    log, passed, failed = [], 0, 0
    try:
        time.sleep(0.1)
        ser.reset_input_buffer()
        for raw in steps:
            st = _step(raw)
            is_hex, expect = bool(st.get("hex")), st.get("expect")
            if st.get("delay_s"):
                time.sleep(float(st["delay_s"]))
            ser.timeout = float(st.get("timeout_s", timeout_s))
            t0 = time.time()
            if st.get("send") not in (None, ""):
                ser.write(_hexbytes(st["send"]) if is_hex else (str(st["send"]) + eol).encode("utf-8"))
                ser.flush()
            if is_hex:
                want = _hexbytes(expect) if expect else b""
                got_b = ser.read(len(want) or 256)
                got, ok = got_b.hex(" ").upper(), got_b == want
            else:
                got = ser.readline().decode("utf-8", "replace").rstrip("\r\n")
                how = st.get("match", "exact")
                ok = expect is not None and {"exact": got.strip() == str(expect).strip(), "contains": str(expect) in got,
                                             "regex": how == "regex" and bool(re.search(str(expect), got))}.get(how, False)
            row = {"send": st.get("send", ""), "got": got if got else None, "ms": round((time.time() - t0) * 1000, 1)}
            if st.get("name"):
                row = {"name": st["name"], **row}
            if expect is not None:
                row.update(expect=expect, ok=ok)
                passed, failed = passed + ok, failed + (not ok)
            log.append(row)
            if expect is not None and not ok and stop_on_fail:
                break
    finally:
        ser.close()
    out = {"verdict": "fail" if failed else "pass" if passed else "no-expectations", "ok": bool(passed) and not failed,
           "port": port, "baud": baud, "passed": passed, "failed": failed, "steps": log}
    if log and all(r["got"] is None for r in log):
        out["hint"] = ("no byte came back at all: check that the FPGA is programmed, TX/RX are not swapped, GND is shared, "
                       "baud rate and bank voltage match")
    return out


def _bit_age(bitstream: str) -> dict:
    """Newest bitstream of the project runs and quick builds (or the given one) and whether sources were edited after it was built."""
    bit = Path(bitstream) if bitstream else None
    if bit is None:
        d = Path(E.tcl("get_property DIRECTORY [current_run -implementation]", 60))
        bits = sorted([*d.glob("*.bit"), *(E.ef_dir() / "quick").glob("*.bit")], key=lambda f: f.stat().st_mtime, reverse=True)
        if not bits:
            raise ToolError("no bitstream found: run build_all first")
        bit = bits[0]
    elif not bit.exists():
        raise ToolError(f"{bit} not found")
    newer = [f for f in E.project_sources() if Path(f).exists() and Path(f).stat().st_mtime > bit.stat().st_mtime]
    return {"bitstream": str(bit), "stale_sources": newer}


def _python_for(script: Path) -> list[str]:
    """Command that runs a test script of the project; `easy-fpga config --python` selects another Python for it."""
    py = locator.load_config().get("python") or sys.executable
    if py == sys.executable and sys.flags.isolated:  # Python of the Windows installer: does not search the folder of the script
        return [py, "-c", "import os, runpy, sys; sys.argv.pop(0); sys.path.insert(0, os.path.dirname(sys.argv[0])); runpy.run_path(sys.argv[0], run_name='__main__')", str(script)]
    return [py, str(script)]


def hw_verify(steps: list | None = None, script: str = "", port: str = "", baud: int = 115200, eol: str = "\r\n",
              script_args: list[str] | None = None, bitstream: str = "", program: bool = True, confirm: bool = False,
              allow_stale: bool = False, settle_s: float = 0.5, timeout_s: int = 300) -> dict:
    """Close the loop on the real board: program the FPGA over JTAG, then test it over UART, one verdict.
    Test = steps (see serial_test) or script, a Python test program of the project that exits 0 on success (called with
    --port/--baud unless script_args is given). program=True changes real hardware, so it needs confirm=True after the
    user agreed; program=False only re-tests the design already running. Refuses a bitstream that is older than the
    sources unless allow_stale=True, so an outdated build is never verified by mistake."""
    if bool(steps) == bool(script):
        raise ToolError("give either steps or script")
    test = _resolve(script) if script else None
    if test and not test.exists():
        raise ToolError(f"{test} not found")
    if program and not confirm:
        raise ToolError("programming real hardware needs confirm=True after the user agreed "
                        "(or program=False to test the design already running)")
    port = port if script_args is not None else _pick_port(port)
    out: dict = {}
    if program:
        age = _bit_age(bitstream)
        if age["stale_sources"] and not allow_stale:
            raise ToolError(f"{age['bitstream']} is older than {age['stale_sources'][:5]}: rebuild first, or allow_stale=True")
        r = sim.hw_program(age["bitstream"], confirm=True)
        out["program"] = {k: r.get(k) for k in ("ok", "result", "bitstream", "messages")}
        if not r.get("ok") or "DONE=0" in str(r.get("result")):
            return {"verdict": "program-failed", "ok": False, **out}
        time.sleep(settle_s)
    if steps:
        t = serial_test(steps, port, baud, eol)
    else:
        args = script_args if script_args is not None else ["--port", port, "--baud", str(baud)]
        rc, txt, late = hdl._run([*_python_for(test), *map(str, args)], test.parent, timeout_s,
                                 {**os.environ, "PYTHONIOENCODING": "utf-8"})
        t = {"verdict": "timeout" if late else "pass" if rc == 0 else "fail", "ok": rc == 0 and not late, "exit_code": rc,
             "output": txt.splitlines()[-120:]}
    return {"verdict": t["verdict"], "ok": t["ok"], **out, "test": t}
