"""Real-board test of the ARM tools on a BX71-V3 (XC7Z020): empty project -> PS design -> C program -> JTAG -> UART verdict.

usage: python tests/hw_bx71_ps.py --run [--keep] [--bit] [--flash]
Resets the ARM and loads a program into its DDR (volatile). Only --flash writes the QSPI flash (permanent): it stores the
example there and, with the boot switch on QSPI, checks that the board starts by itself.
--keep starts from the project of the previous run instead of a new one, --bit adds a run with a bitstream (minutes).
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
from easyfpga.ops import flow, project, ps  # noqa: E402
from easyfpga.ops.core import E, ToolError  # noqa: E402

PROJ = ROOT / "build" / "ef_ps"
RESULTS, T0 = [], time.time()

BROKEN = """#include "xil_printf.h"
int main(void)
{
    int unused;
    xil_printf("missing semicolon\\r\\n")
    return undefined_name;
}
"""
FAILING = """#include "xil_printf.h"
int main(void)
{
    xil_printf("2 + 2 = 5: FAIL\\r\\n");
    for (;;) {
    }
}
"""
HANGING = """#include "xil_io.h"
#include "xil_printf.h"
static void wait_for_bit_that_never_comes(void)
{
    while ((Xil_In32(0xF8000530U) & 1U) == 0U) {
    }
}
int main(void)
{
    xil_printf("going to hang\\r\\n");
    for (;;) {
        Xil_Out32(0x00200000U, 0U);
        while (Xil_In32(0x00200000U) == 0U) {
        }
        wait_for_bit_that_never_comes();
    }
}
"""


def log(*a):
    print(f"[{time.time() - T0:7.1f}s]", *a, flush=True)


def check(name, cond, detail=None):
    RESULTS.append({"check": name, "ok": bool(cond), "detail": detail})
    log("PASS" if cond else "FAIL", name, "" if cond else " -> " + json.dumps(detail, ensure_ascii=False, default=str)[:2500])
    return bool(cond)


def refused(fn, *a, **k):
    try:
        return False, fn(*a, **k)
    except ToolError as e:
        return True, str(e)


def design(keep):
    if keep:
        project.project_open(str(PROJ))
        return
    project.project_create("ef_ps", str(PROJ), board="bx71-v3", overwrite=True)
    r = ps.ps_create("bx71-v3")
    check("ps_create: validated, wrapper is top", r["ok"] and r.get("top") == "ps_sys_wrapper", r)
    check("ps_create: 512 MB, 16 bit, UART1 on MIO 48/49, nothing changed by Vivado",
          r["ddr"]["size_mb"] == 512 and r["ddr"]["bus"] == "16 Bit" and r["uart"] == {"instance": "UART1", "pins": "MIO 48 .. 49", "baud": 115200}
          and "warning" not in r, r)
    ok, d = refused(ps.ps_create, "bx71-v3")
    check("ps_create refuses to overwrite a block design", ok, d)
    ok, d = refused(ps.ps_export, bitstream=True)
    check("ps_export(bitstream=True) refuses without an implementation", ok, d)
    r = ps.ps_export()
    check("ps_export without synthesis", r["ok"] and not r["bitstream"] and Path(r["xsa"]).exists(), r)


def build():
    r = ps.ps_app_build("hello")
    log("bsp:", r.get("bsp"), "size:", r.get("size_bytes"))
    check("ps_app_build: example without errors or warnings", r["ok"] and not r["warnings"], r)
    t = time.time()
    r = ps.ps_app_build("hello")
    check("ps_app_build: cached BSP, seconds only", r["ok"] and r["bsp"] == "cached" and time.time() - t < 15, [r, time.time() - t])
    w = project.file_write("sw/broken/src/main.c", BROKEN)
    check("file_write keeps C files out of the Vivado project", "added" not in w, w)
    r = ps.ps_app_build("broken")
    e = r.get("errors", [])
    check("ps_app_build: compiler errors with file and line", not r["ok"] and e and e[0]["file"] == "src/main.c" and e[0]["line"] in (5, 6), r)
    for name, code in (("failing", FAILING), ("hanging", HANGING)):
        project.file_write(f"sw/{name}/src/main.c", code)
        r = ps.ps_app_build(name)
        check(f"ps_app_build: {name}", r["ok"], r)


def board():
    ok, d = refused(ps.ps_run, "hello")
    check("ps_run needs confirm", ok, d)
    r = ps.ps_run("hello", confirm=True)
    log(json.dumps(r, indent=1, ensure_ascii=False))
    txt = "\n".join(r["output"])
    check("ARM prints Hello World", "Hello World from the ARM Cortex-A9!" in txt, r)
    check("DDR check on the ARM passes", r["ok"] and "0 errors" in txt and "PS TEST PASS" in txt, r)
    r = ps.ps_run("hello", expect=["Hello World", "ARM alive, 2 s"], confirm=True)
    check("second start, own expectations", r["ok"], r)
    r = ps.ps_run("failing", confirm=True, timeout_s=8)
    check("a failing program is reported as fail", r["verdict"] == "fail", r)
    r = ps.ps_run("hanging", confirm=True, timeout_s=4)
    log("cpu:", r.get("cpu"))
    check("a hanging program: timeout, and the function where it hangs", r["verdict"] == "timeout" and "main.c" in str(r.get("cpu")), r)
    ok, d = refused(ps.ps_run, "hello", port="COM250", confirm=True)
    check("wrong port is reported before the board is touched", ok and "COM250" in str(d), d)
    r = ps.ps_run("hello", confirm=True)
    check("board left with the hello program running", r["ok"], r)


def with_bitstream():
    r = flow.run_implementation()
    check("the PS design implements", r.get("ok"), r)
    r = ps.ps_export(bitstream=True)
    check("ps_export with bitstream", r["ok"] and r["bitstream"], r)
    ok, d = refused(ps.ps_run, "hello", confirm=True)
    check("ps_run refuses a program older than the hardware", ok, d)
    r = ps.ps_app_build("hello")
    check("rebuilt for the new hardware", r["ok"] and r["bsp"] != "cached", r)
    r = ps.ps_run("hello", confirm=True)
    log(r["steps"], r["output"])
    check("PL configured and ARM started in one go", r["ok"] and "pl configured" in r["steps"], r)


def boot_image(write):
    ok, d = refused(ps.ps_flash, "hello")
    check("ps_flash needs confirm", ok, d)
    r = ps.ps_app_build("hello")
    ok, d = refused(ps.ps_flash, "hello", confirm=True)
    check("ps_flash refuses an old or missing BOOT.BIN", ok and "ps_boot_image" in str(d), d)
    r = ps.ps_boot_image("hello")
    check("ps_boot_image", r["ok"] and r["contents"][0].startswith("[bootloader]"), r)
    if not write:
        return
    r = ps.ps_flash("hello", confirm=True, unlock=True)
    log(r["write"]["output"], r.get("boot", {}).get("output"))
    check("ps_flash: written and verified", r["write"]["ok"], r)
    if r["write"]["ok"] and r["write"]["boot_switch"] == "QSPI":
        check("the board starts from the flash by itself", r["boot"]["ok"] and "boot switch: QSPI" in "\n".join(r["boot"]["output"]), r)
    r = ps.ps_flash("hello", confirm=True, unlock=True)
    check("the same image again: nothing is erased or written", "0 blocks written, 0 erased" in "\n".join(r["write"]["output"]), r)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="store_true", help="allow resetting the ARM of the board")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--bit", action="store_true")
    ap.add_argument("--flash", action="store_true", help="allow writing the QSPI flash")
    a = ap.parse_args()
    try:
        log(project.vivado_connect("managed"))
        design(a.keep)
        build()
        if a.run:
            board()
        if a.run and a.bit:
            with_bitstream()
        if a.run:
            boot_image(a.flash)
    except Exception as e:  # noqa
        check("no exception", False, "".join(traceback.format_exception(e))[-3000:])
    finally:
        E.S.stop()
    bad = [r for r in RESULTS if not r["ok"]]
    log(f"{len(RESULTS) - len(bad)}/{len(RESULTS)} passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
