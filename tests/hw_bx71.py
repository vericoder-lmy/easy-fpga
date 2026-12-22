"""Real-board test of easy-fpga on a BX71-V3 (XC7Z020): program over JTAG, test over UART, capture with the ILA.

usage: python tests/hw_bx71.py --program --port COM17
Replaces the design running in the FPGA (volatile, flash is not touched). Uses the copy build/ef_v11 made by e2e_v11.py.
"""
import argparse
import json
import os
import sys
import threading
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["EASYFPGA_MODE"] = "managed"
from easyfpga.ops import flow, hw, ila, project, sim  # noqa: E402
from easyfpga.ops.core import E, ToolError  # noqa: E402

PROJ = ROOT / "build" / "ef_v11"
SCRIPT = ROOT / "projects" / "uart_reg_debug" / "tools" / "uart_reg_test.py"
RX = "i_uart_reg_debug_top/i_uart_rx/"
RESULTS, T0 = [], time.time()


def log(*a):
    print(f"[{time.time() - T0:7.1f}s]", *a, flush=True)


def check(name, cond, detail=None):
    RESULTS.append({"check": name, "ok": bool(cond), "detail": detail})
    log("PASS" if cond else "FAIL", name, "" if cond else " -> " + json.dumps(detail, ensure_ascii=False, default=str)[:2500])


class Traffic(threading.Thread):
    """Sends 'rd 0' every 0.4 s, so that the ILA has something to trigger on, and keeps the answers."""

    def __init__(self, port):
        super().__init__(daemon=True)
        import serial
        self.s, self.on, self.got = serial.Serial(port, 115200, timeout=0.3), True, []
        self.start()

    def run(self):
        while self.on:
            self.s.write(b"rd 0\r\n")
            self.got.append(self.s.readline())
            time.sleep(0.4)

    def stop(self):
        self.on = False
        self.join(3)
        self.s.close()
        return self.got


def value_at(sig, sample):
    v = None
    for i, x in sig["changes"]:
        if i > sample:
            break
        v = x
    return v


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--program", action="store_true", help="allow replacing the design in the FPGA")
    ap.add_argument("--port", default="COM17")
    a = ap.parse_args()
    if not a.program:
        sys.exit("this test programs real hardware: add --program")
    project.vivado_connect("managed")
    try:
        t = sim.hw_targets()
        check("the board is on the JTAG chain", "xc7z020" in json.dumps(t), t)
        if not RESULTS[-1]["ok"]:
            return
        project.project_open(str(PROJ / "ef_v11.xpr"))
        ila.ila_remove()

        log("=== quick build on the board, tested by the project's own script")
        q = flow.quick_flow()
        check("quick build", q["ok"], q)
        r = hw.hw_verify(script=str(SCRIPT), port=a.port, confirm=True)
        log("   ", r.get("program"))
        for x in r.get("test", {}).get("output", []):
            log("   ", x)
        check("hw_verify: program + UART script", r["verdict"] == "pass" and "quick" in r["program"]["bitstream"], r)
        r = hw.hw_verify(steps=["rd 0 => 55AA0002", "wr 14 12345678 => OK", "rd 14 => 12345678"], port=a.port, program=False)
        check("hw_verify(program=False): text steps on the running design", r["verdict"] == "pass", r)
        r = hw.hw_verify(steps=["rd 0 => DEADBEEF"], port=a.port, program=False)
        check("a wrong expectation fails and shows the real answer", r["verdict"] == "fail" and "55AA0002" in json.dumps(r), r)

        log("=== ILA on the board")
        ila.ila_insert([RX + "rx_data", RX + "rx_data_valid"], depth=1024)
        im = flow.run_implementation()
        check("implementation with ILA", im.get("ok"), im)
        p = sim.hw_program(confirm=True)
        log("   ", p.get("result"))
        check("hw_program: design with ILA", p.get("ok") and "DONE=0" not in str(p.get("result")), p)
        c = ila.ila_capture()
        check("ila_capture without trigger returns samples", c["verdict"] == "captured" and c["samples"] == 1024, c)
        c = ila.ila_capture({"rx_data_valid": 1}, timeout_s=5)
        check("ila_capture: a silent line gives no-trigger", c["verdict"] == "no-trigger", c)
        tr = Traffic(a.port)
        try:
            c = ila.ila_capture({"rx_data_valid": 1, "rx_data": ord("d")}, position=100, timeout_s=20)
        finally:
            got = tr.stop()
        log("   ", json.dumps(c, ensure_ascii=False)[:900])
        sig = {k.split("/")[-1].split("[")[0]: v for k, v in c.get("signals", {}).items()}
        at = c.get("trigger_sample")
        check("ila_capture: triggers on the byte 'd' that was sent", c["verdict"] == "captured" and at == 100
              and int(value_at(sig["rx_data"], at), 16) == ord("d") and int(value_at(sig["rx_data_valid"], at), 16) == 1, c)
        check("the design keeps answering while the ILA runs", got and got.count(b"55AA0002\r\n") >= len(got) - 1, got[:8])
    except Exception:  # noqa
        check("raised", False, traceback.format_exc()[-2500:])
    finally:
        try:
            log("=== back to the clean design")
            ila.ila_remove()
            im = flow.run_implementation()
            r = hw.hw_verify(script=str(SCRIPT), port=a.port, bitstream=im.get("bitstream") or "", confirm=True)
            check("clean default build is back on the board and passes", im.get("ok") and r["verdict"] == "pass"
                  and not list((PROJ / "ef_v11.runs/impl_1").glob("*.ltx")), r)
        except Exception:  # noqa
            check("restore raised", False, traceback.format_exc()[-2500:])
        E.S.stop()
        out = ROOT / "tests" / "results" / "hw-bx71-latest.json"
        out.write_text(json.dumps(RESULTS, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
        ok = sum(r["ok"] for r in RESULTS)
        log(f"RESULT: {ok}/{len(RESULTS)} checks passed in {time.time() - T0:.0f}s")


if __name__ == "__main__":
    main()
    sys.exit(0 if RESULTS and all(r["ok"] for r in RESULTS) else 1)
