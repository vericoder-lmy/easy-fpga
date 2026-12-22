"""Real-board test of ARM + PL on a BX71-V3: examples/bx71_arm_axi is built with the tools from an empty project, then the
program on the ARM tests the registers in the PL over AXI.

usage: python tests/hw_bx71_axi.py [--run] [--port COM17] [--keep]
Without --run everything up to the bitstream and the .elf is built, but the board is not touched. --run configures the PL and
starts the ARM over JTAG (volatile, nothing is written to the flash). --port: the program prints on the PS UART (default) and,
through the PL, on uart_tx/uart_rx = M19/M20, so either port can be used. --keep: only repeat the run on the board.
"""
import argparse
import json
import os
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["EASYFPGA_MODE"] = "managed"
from easyfpga.ops import board, flow, hw, ip, project, ps  # noqa: E402
from easyfpga.ops.core import E  # noqa: E402

PROJ = ROOT / "build" / "ef_axi"
EX = ROOT / "examples" / "bx71_arm_axi"
REGS = json.loads((EX / "registers.json").read_text(encoding="utf-8"))
RESULTS, T0 = [], time.time()


def log(*a):
    print(f"[{time.time() - T0:7.1f}s]", *a, flush=True)


def check(name, cond, detail=None):
    RESULTS.append({"check": name, "ok": bool(cond), "detail": detail})
    log("PASS" if cond else "FAIL", name, "" if cond else " -> " + json.dumps(detail, ensure_ascii=False, default=str)[:3000])
    return bool(cond)


def copy(rel, **kw):
    return project.file_write(rel, (EX / rel).read_text(encoding="utf-8"), **kw)


def design():
    project.project_create("ef_axi", str(PROJ), board="bx71-v3", overwrite=True)
    r = ps.ps_create("bx71-v3", config={"PCW_UART0_PERIPHERAL_ENABLE": "1", "PCW_UART0_UART0_IO": "EMIO"}, finalize=False)
    check("ps_create with UART0 on EMIO", r["ok"] and "warning" not in r, r)
    project.run_tcl("create_bd_intf_port -mode Master -vlnv xilinx.com:interface:uart_rtl:1.0 uart0\n"
                    "connect_bd_intf_net [get_bd_intf_pins ps7/UART_0] [get_bd_intf_ports uart0]")

    # a first table that is changed afterwards: port removed, width changed, port added
    r = ps.ps_axi_regs([{"name": "led_ctrl", "width": 4}, {"name": "go", "strobe": True}, {"name": "old", "access": "ro"}])
    check("ps_axi_regs: first table", r["ok"] and not r["updated"] and "output [3:0] led_ctrl_o" in r["wrapper_ports"]
          and "output go_wr_o" in r["wrapper_ports"], r)
    r = first = ps.ps_axi_regs(REGS)
    log(json.dumps(r, indent=1))
    check("ps_axi_regs: table changed", r["ok"] and r["updated"] and len(r["registers"]) == len(REGS), r)
    w = Path(r["wrapper"]).read_text(encoding="utf-8") if r["ok"] else ""
    check("wrapper has the new ports and not the old ones", "output [1:0]led_ctrl_o;" in w and "mul_hi_i" in w and "go_wr_o" not in w and "old_i" not in w, w[:3000])
    r = ps.ps_axi_regs([{"name": "spare"}], name="more_regs")
    check("a second register block on the same interconnect", r["ok"] and r["base"] != first["base"], r)
    project.run_tcl("delete_bd_objs [get_bd_nets spare*] [get_bd_nets more_regs*] [get_bd_ports spare_o] [get_bd_cells more_regs_0]", 300)
    b = ip.bd_info()
    log("cells:", [c.get("name", c) for c in b.get("cells", [])])
    project.files_remove(["src/more_regs.v"], delete_from_disk=True)

    copy("src/others/pl_demo.v")
    copy("src/fpga_top.v")
    copy("sim/TB_pl_regs.sv")
    f = ip.bd_finalize(set_as_top=False)
    check("block design is valid", f["ok"], f)
    project.set_top("fpga_top")
    r = board.board_apply("bx71-v3", {"key0_n": "key0_n", "led0": "led0", "uart_tx": "GPIO0_34", "uart_rx": "GPIO0_35"})
    check("board_apply", r.get("ok", True), r)


def build():
    r = flow.run_synthesis()
    check("synthesis", r.get("ok"), r)
    r = flow.run_implementation()
    log(json.dumps({k: r.get(k) for k in ("ok", "timing", "utilization", "summary")}, default=str)[:1500])
    check("implementation, timing met", r.get("ok"), r)
    r = ps.ps_export(bitstream=True)
    check("ps_export with bitstream", r["ok"] and r["bitstream"], r)
    copy("sw/axi_test/src/main.c")
    r = ps.ps_app_build("axi_test")
    check("ps_app_build: no errors, no warnings", r["ok"] and not r["warnings"], r)


def run(port):
    r = ps.ps_run("axi_test", expect=["PS TEST PASS", "3 s  ticks"], port=port, confirm=True, directory=str(PROJ))
    log(json.dumps(r, indent=1, ensure_ascii=False))
    txt = "\n".join(r["output"])
    check("the ARM tests the PL registers: pass", r["ok"], r)
    check("no errors in any test", txt.count(" 0 errors") == 4 and ("MHz" in txt and "FAIL" not in txt), txt)
    for want in ("LED off", "LED on", "LED blinks"):  # a status line may arrive just before the answer: ask up to 3 times
        for _ in range(3):
            s = hw.serial_test([{"send": str(("LED off", "LED on", "LED blinks").index(want)), "expect": want, "match": "contains"}],
                               port=r.get("port", port), eol="", timeout_s=0.5)
            if s["verdict"] == "pass":
                break
        check(f"command over the serial port: {want}", s["verdict"] == "pass", s)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="store_true", help="allow configuring the PL and starting the ARM of the board")
    ap.add_argument("--port", default="")
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args()
    try:
        if not a.keep:
            log(project.vivado_connect("managed"))
            design()
            build()
        if a.run:
            run(a.port)
    except Exception as e:  # noqa
        check("no exception", False, "".join(traceback.format_exception(e))[-3000:])
    finally:
        E.S.stop()
    bad = [r for r in RESULTS if not r["ok"]]
    log(f"{len(RESULTS) - len(bad)}/{len(RESULTS)} passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
