"""Acceptance test of the 1.1 features on a real Vivado (no board needed, nothing is ever programmed):
board profiles, file move, simulation coverage, snapshot restore, quick effort, ILA insertion, project export,
serial tests against a simulated FPGA, strategy adoption, MCP tool list.

usage: python tests/e2e_v11.py [--only N,M]     (design: projects/uart_reg_debug, copied to build/ef_v11)
"""
import argparse
import asyncio
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

os.environ["EASYFPGA_MODE"] = "managed"
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from easyfpga import sysmem  # noqa: E402
from easyfpga.ops import auto, board, flow, hw, ila, project, report, sim, xdc  # noqa: E402
from easyfpga.ops.core import E, ToolError, tpath  # noqa: E402

SRC = ROOT / "projects" / "uart_reg_debug"
PROJ = ROOT / "build" / "ef_v11"
TB = "TB_uart_reg_debug_top"
PORTS = {"clk_50m": "PL_GCLK", "key0_n": "FPGA_KEY0", "led0": "led0", "uart_tx": "GPIO0_34",
         "uart_rx": {"signal": "GPIO0_35", "pull": "up"}}
RESULTS, T0 = [], time.time()


def log(*a):
    print(f"[{time.time() - T0:7.1f}s]", *a, flush=True)


def check(name, cond, detail=None):
    RESULTS.append({"check": name, "ok": bool(cond), "detail": detail, "t": round(time.time() - T0, 1)})
    log(("PASS " if cond else "FAIL ") + name + ("" if cond or detail is None else f"  -> {str(detail)[:900]}"))


def raises(fn, *a, **k):
    try:
        fn(*a, **k)
        return ""
    except ToolError as e:
        return str(e)


def s1_board():
    if PROJ.exists():
        E.tcl("catch {close_project}", 60)
        shutil.rmtree(PROJ)
    r = project.project_create("ef_v11", str(PROJ), board="bx71-v3")
    check("project_create(board=...) picks the part", r["part"] == "xc7z020clg400-2", r)
    for d in ("src", "sim"):
        shutil.copytree(SRC / d, PROJ / d, dirs_exist_ok=True)
    project.files_add([str(PROJ / "src")], "sources_1")
    project.files_add([str(PROJ / "sim")], "sim_1")
    project.set_top("fpga_top")
    project.set_top(TB, "sim_1")
    f = PROJ / "constrs" / "easyfpga.xdc"
    m = raises(board.board_apply, "bx71-v3", {"clk_50m": "PL_GCLK", "led0": "FPGA_LED9"})
    check("unknown board signal is refused with similar names, nothing written", "FPGA_LED" in m and not f.exists(), m)
    m = raises(board.board_apply, "bx71-v3", {"a": "FPGA_LED0", "b": "led0"})
    check("one pin for two ports is refused", "already used" in m, m)
    r = board.board_apply("bx71-v3", PORTS)
    txt = f.read_text(encoding="utf-8")
    ref = (SRC / "constrs" / "easyfpga.xdc").read_text(encoding="utf-8")
    pins = lambda t: sorted(re.findall(r"PACKAGE_PIN (\w+) IOSTANDARD (\w+).*?get_ports \{(\w+)\}", t))  # noqa: E731
    check("board_apply reproduces the pinout proven on the real board", pins(txt) == pins(ref) and len(pins(txt)) == 5,
          [pins(txt), pins(ref)])
    check("clock comes from the board profile", "create_clock -period 20.000" in txt and "PULLUP TRUE" in txt, txt)
    xdc.xdc_set([{"kind": "false_path", "id": p, d: p, d + "_type": "ports"} for p, d in
                 (("key0_n", "from"), ("uart_rx", "from"), ("led0", "to"), ("uart_tx", "to"))])


def s2_board_import():
    name, made = "zz-selftest", None
    try:
        x = next(iter((ROOT / "docs").glob("*.xlsx")), None)
        if x:
            r = board.board_import(name, str(x), "xc7z020clg400-2", clocks={"PL_GCLK": 50})
            made = Path(r["file"])
            check("board_import from .xlsx", r["pins"] == 124 and not r["duplicate_pins"], r)
        t = PROJ / "t.xdc"
        t.write_text("#set_property -dict { PACKAGE_PIN E3    IOSTANDARD LVCMOS33 } [get_ports { CLK100MHZ }]; #x\n"
                     "set_property PACKAGE_PIN H5 [get_ports {led[0]}]\nset_property IOSTANDARD LVCMOS33 [get_ports {led[0]}]\n")
        r = board.board_import(name, str(t), "xc7a35tcsg324-1", clocks={"CLK100MHZ": 100})
        made = Path(r["file"])
        s = board.board_info(name)["signals"]
        check("board_import from a master .xdc", s["CLK100MHZ"]["pin"] == "E3" and s["led[0]"]["pin"] == "H5", s)
        m = raises(board.board_apply, name, {"clk": "CLK100MHZ"})
        check("board of another part is refused", "carries" in m, m)
    finally:
        if made:
            made.unlink(missing_ok=True)


def s3_move():
    r = project.files_move({"src/ulbus/uart_rx.v": "src/uart/", "src/ulbus/uart_tx.v": "src/uart/uart_tx.v"})
    fs = {f["name"]: f for f in E.project()["filesets"]}
    names = [f["path"] for f in fs["sources_1"]["files"]]
    check("files_move: disk + project + top consistent", r["in_project"] == 2 and (PROJ / "src/uart/uart_rx.v").exists()
          and not (PROJ / "src/ulbus/uart_rx.v").exists() and sum("/src/uart/uart_" in n for n in names) == 2
          and not any("/ulbus/uart_rx.v" in n for n in names) and fs["sources_1"]["top"] == "fpga_top", [r, names])
    m = raises(project.files_move, {"src/uart/uart_rx.v": "src/uart/uart_tx.v"})
    check("files_move never overwrites", "already exists" in m, m)
    check("project still lints clean", project.hdl_lint()["ok"])


def not_below(top):
    """Design modules that `top` does not instantiate, directly or indirectly: read from the source text, without Vivado."""
    body, design = {}, set()
    for d in ("src", "sim"):
        for f in sorted((PROJ / d).rglob("*.*v")):
            text = re.sub(r"//[^\n]*|/\*.*?\*/", " ", f.read_text(encoding="utf-8", errors="replace"), flags=re.S)
            for m in re.finditer(r"\bmodule\s+(\w+)(.*?)\bendmodule\b", text, re.S):
                body[m[1]] = m[2]
                if d == "src":
                    design.add(m[1])
    seen, todo = set(), [top]
    while todo:
        n = todo.pop()
        if n not in seen:
            seen.add(n)
            todo += [k for k in body if re.search(rf"\b{k}\s*(#\s*\(|\w+\s*\()", body[n])]
    return design - seen


def s4_coverage():
    r = sim.sim_run(TB, coverage=True)
    c = r.get("coverage", {})
    check("simulation PASS with coverage", r["verdict"] == "pass" and c.get("signals", 0) > 100, [r["verdict"], c])
    want = not_below(TB)
    check("exactly the modules that the testbench does not reach are named", "fpga_top" in want
          and want == {m["module"] for m in c.get("never_simulated", [])}, [sorted(want), c])
    dead = {m["module"]: m["signals"] for m in c.get("never_toggled", [])}
    check("untested overflow path is found, parameters are not listed", "overflow_flag" in dead.get("uart_rx_fifo", [])
          and not any(s.isupper() for v in dead.values() for s in v), dead)
    log("   toggled:", c.get("signal_toggle_pct"), "%")


def s5_snapshot():
    f = PROJ / "src" / "cgu" / "cgu_ctrl.v"
    old = f.read_bytes()
    s = project.snapshot_create("before")
    project.file_write("src/cgu/cgu_ctrl.v", "module cgu_ctrl; endmodule\n")
    project.snapshot_restore(s["snapshot"])
    check("snapshot_restore brings the exact file back", f.read_bytes() == old, s)


def s6_quick_build():
    syn = E.run("synth_1")["STATUS"]
    b = auto.build_all(sim_top=TB, effort="quick")
    st = {s["stage"]: s for s in b["stages"]}
    log("   ", {k: v["seconds"] for k, v in st.items()}, st.get("quick build", {}).get("steps"), b["verdict"])
    bit = Path(b.get("bitstream") or "none")
    check("build_all(effort='quick') passes and writes a bitstream", b["ok"] and bit.exists() and "quick" in bit.parts, b["verdict"])
    check("quick build: timing per clock is reported", st["timing"]["clocks"][0]["WNS"] > 0, st.get("timing"))
    check("quick build does not touch the project runs", E.run("synth_1")["STATUS"] == syn, syn)
    rules = [f["rule"] for f in st["review"]["findings"]]
    check("review: untested modules + DRC + methodology findings", {"SIM-UNTESTED", "SIM-TOGGLE", "LUTAR-1", "ZPS7-1"} <= set(rules), rules)
    check("Markdown report shows them", "SIM-UNTESTED" in Path(b["report"]).read_text(encoding="utf-8"))
    f = PROJ / "src" / "cgu" / "cgu_ctrl.v"
    old = f.read_bytes()
    f.write_bytes(old.replace(b"assign sys_reset_o = rst_sync_d2;", b"assign sys_reset_o = rst_sync_d2; missing_mod u_x (.a(Clock));"))
    q = flow.quick_flow()
    f.write_bytes(old)
    check("quick build reports a synthesis error with its reason", not q["ok"] and q["failed_step"] == "synth_design"
          and "missing_mod" in json.dumps(q["errors"]), q)


def s7_ila():
    if not E.run_done_ok(E.run("synth_1")):
        flow.run_synthesis()
    ila.ila_remove()   # left over when an earlier test run was stopped
    m = raises(ila.ila_insert, ["i_uart_reg_debug_top/i_uart_rx/rx_dat"])
    check("unknown net: error lists similar names", "rx_data" in m, m)
    dcp = PROJ / "ef_v11.runs/synth_1/fpga_top.dcp"
    t_syn = dcp.stat().st_mtime
    r = ila.ila_insert(["i_uart_reg_debug_top/i_uart_rx/rx_data", "i_uart_reg_debug_top/i_uart_rx/rx_data_valid"], depth=1024)
    log("   ", r)
    check("ila_insert finds nets, widths and clock", [p["width"] for p in r["probes"]] == [8, 1] and "clk_50m" in r["clock"], r)
    try:
        im = flow.run_implementation()
        ltx = list((PROJ / "ef_v11.runs/impl_1").glob("*.ltx"))
        check("implementation with ILA succeeds and writes the probe file", im.get("ok") and ltx, [im, ltx])
        check("debug cores: no critical warnings", not im.get("critical_warnings"), im.get("critical_warnings"))
        check("inserting probes does not re-run synthesis", dcp.stat().st_mtime == t_syn)
        check("timing still met with ILA", im.get("timing_met"), im.get("timing"))
        E.ensure_design("impl")
        cores = E.tcl("get_debug_cores -quiet", 60)
        check("the routed design contains the ILA", "u_ila_0" in cores, cores)
    finally:  # a leftover ILA would break every later step
        ila.ila_remove()
    im = flow.run_implementation()
    E.ensure_design("impl")
    check("ila_remove: rebuilt without ILA", im.get("ok") and not E.tcl("get_debug_cores -quiet", 60).strip(), im)


def s8_export():
    r = project.project_export()
    d = ROOT / "build" / "ef_v11_rebuilt"
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    probe = d / "probe.tcl"
    probe.write_text(f"set argv [list --origin_dir {tpath(PROJ)}]\nset argc 2\nsource {tpath(r['file'])}\n"
                     "set n {}; foreach f [get_files -of_objects [get_filesets {sources_1 sim_1 constrs_1}]] {lappend n [file tail $f]}\n"
                     "puts \"REBUILT top=[get_property top [get_filesets sources_1]] sim=[get_property top [get_filesets sim_1]] "
                     "part=[get_property part [current_project]] files=[lsort $n]\"\n")
    p = subprocess.run([E.viv["vivado"], "-mode", "batch", "-nojournal", "-nolog", "-notrace", "-source", str(probe)], cwd=d,
                       capture_output=True, text=True, errors="replace", timeout=400, creationflags=0x08000000 if os.name == "nt" else 0)
    m = re.search(r"^REBUILT (.*)$", p.stdout, re.M)
    want = sorted(Path(f["path"]).name for fs in E.project()["filesets"] if fs["name"] in ("sources_1", "sim_1", "constrs_1") for f in fs["files"])
    line = m.group(1) if m else p.stdout[-1500:]
    check("project_export: the script rebuilds an identical project", m and f"files={' '.join(want)}" in line
          and "top=fpga_top" in line and f"sim={TB}" in line and "part=xc7z020clg400-2" in line, [line, want])


class FakeFpga(threading.Thread):
    """Speaks the uart_reg_debug protocol on a TCP port (pyserial opens it as socket://)."""

    def __init__(self):
        super().__init__(daemon=True)
        self.srv = socket.create_server(("127.0.0.1", 0))
        self.url = f"socket://127.0.0.1:{self.srv.getsockname()[1]}"
        self.start()

    def run(self):
        regs = {0: 0x55AA0002}
        while True:
            c, _ = self.srv.accept()
            buf = b""
            while True:
                try:
                    d = c.recv(1024)
                except OSError:
                    break
                if not d:
                    break
                if d == b"\x55\x01":
                    c.sendall(b"\xaa\x02")
                    continue
                buf += d
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    w = line.decode().split()
                    if w[:1] == ["rd"]:
                        c.sendall(b"%08X\r\n" % regs.get(int(w[1], 16), 0))
                    elif w[:1] == ["wr"]:
                        regs[int(w[1], 16)] = int(w[2], 16)
                        c.sendall(b"OK\r\n")
                    elif w[:1] != ["mute"]:
                        c.sendall(b"ERR_CMD\r\n")


def s9_serial():
    ila.ila_remove()
    f = FakeFpga()
    r = hw.serial_test(["rd 0 => 55AA0002", "wr 14 CAFE1234 => OK", "rd 14 => CAFE1234", {"send": "xx", "expect": "^ERR_", "match": "regex"},
                        {"send": "55 01", "expect": "AA 02", "hex": True}], f.url)
    check("serial_test: text, regex and hex steps pass", r["verdict"] == "pass" and r["passed"] == 5, r)
    r = hw.serial_test(["rd 0 => 12345678"], f.url)
    check("serial_test: wrong answer = fail, both values shown", r["verdict"] == "fail" and r["steps"][0]["got"] == "55AA0002", r)
    r = hw.serial_test(["mute => OK"], f.url, timeout_s=0.3)
    check("serial_test: silence is explained", r["verdict"] == "fail" and "swapped" in r.get("hint", ""), r)
    t = PROJ / "tools" / "t.py"
    t.parent.mkdir(exist_ok=True)
    t.write_text("import sys\nprint('args', sys.argv[1:])\nsys.exit(0 if '--port' in sys.argv else 3)\n")
    r = hw.hw_verify(script="tools/t.py", port=f.url, program=False)
    check("hw_verify(program=False) runs the project's own test script", r["verdict"] == "pass", r)
    m = raises(hw.hw_verify, steps=["rd 0 => 1"], port=f.url)
    check("hw_verify refuses to program without confirmation", "confirm=True" in m, m)
    if not flow._bitfile(E.run("impl_1")):  # step 6 ends with a failed quick build, which deletes the quick bitstream
        flow.quick_flow()
    src = PROJ / "src" / "fpga_top.v"
    ok = not hw._bit_age("")["stale_sources"]
    os.utime(src)
    st = hw._bit_age("")["stale_sources"]
    check("a bitstream older than the sources is detected", ok and any("fpga_top.v" in s for s in st), [ok, st])


CSV = ("Sample in Buffer,Sample in Window,TRIGGER,rx_data[7:0],rx_valid\nRadix - UNSIGNED,UNSIGNED,UNSIGNED,HEX,HEX\n"
       "0,0,0,00,0\n1,1,1,55,1\n2,2,0,55,0\n")


def s10_ila_parse():
    r = ila.parse_ila_csv(CSV)
    check("ILA CSV -> value changes", r["samples"] == 3 and r["trigger_sample"] == 1
          and r["signals"]["rx_data[7:0]"]["changes"] == [[0, "00"], [1, "55"]]
          and r["signals"]["rx_valid"]["changes"] == [[0, "0"], [1, "1"], [2, "0"]], r)
    check("ILA status", [ila._captured(x) for x in ("FULL", "IDLE", "WAITING-TRIGGER", "PRE-TRIGGER", None)] == [True, True, False, False, False])
    check("ILA trigger values", [ila._compare(8, "0x55"), ila._compare(1, "rise"), ila._compare(8, "neq8'h00")]
          == ["eq8'h55", "eq1'bR", "neq8'h00"])


def s11_strategy():
    a = flow.run_synthesis()
    check("synthesis is current before exploring", a.get("ok") or a.get("skipped"), a)
    r = flow.strategy_explore(["Flow_Quick", "Performance_Explore"], adopt_best=True)
    cur = E.tcl("current_run -implementation", 60)
    check("strategy_explore(adopt_best=True) makes the winner the active run", all(x["ok"] for x in r["ranking"])
          and cur == r["ranking"][0]["run"], [cur, r])
    b = flow.run_bitstream(cur)
    check("run_bitstream on the adopted run", b.get("ok") and Path(b["bitstream"]).exists(), b)


async def _tools():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    p = StdioServerParameters(command=sys.executable, args=["-m", "easyfpga", "serve"], cwd=str(ROOT), env=dict(os.environ))
    async with stdio_client(p) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            res = await s.call_tool("board_info", {"board": "bx71-v3", "search": "T19"})
            return [t.name for t in (await s.list_tools()).tools], res


def s12_mcp():
    names, res = asyncio.run(_tools())
    new = {"board_apply", "serial_test", "hw_verify", "ila_insert", "ila_capture", "files_move", "project_export"}
    check("MCP lists the new tools", new <= set(names) and len(names) == len(set(names)), len(names))
    check("MCP call board_info", not res.isError and "FPGA_KEY0" in res.content[0].text, res.content[0].text[:300])


def s13_crashed_child():
    """A Vivado child process that crashed must not block the run: simulated with a crash file in a real, running run."""
    d, t0, seen, keep = PROJ / "ef_v11.runs/impl_1", time.time(), [], sysmem.HANG_S

    def crash():
        while time.time() - t0 < 120:
            pids = sysmem.step_pids(d) if any(f.stat().st_mtime > t0 for f in d.glob(".*.begin.rst")) else []
            if pids:
                seen.extend(pids)
                (d / "hs_err_pid1.log").write_text("# An unexpected error has occurred (UNKNOWN)\n")
                return
            time.sleep(0.5)

    sysmem.HANG_S = 3
    try:
        threading.Thread(target=crash, daemon=True).start()
        r = flow.run_implementation(force=True, timeout_s=400)
    finally:
        sysmem.HANG_S = keep
    x = r.get("diagnosis", {})
    log("   ", round(time.time() - t0, 1), "s", seen, x)
    check("a run hanging on a crashed child is stopped and explained", not r.get("ok") and r.get("finished") and x.get("stopped"), r)
    q = subprocess.run(["tasklist", "/FI", f"PID eq {seen[0] if seen else 0}", "/NH"], capture_output=True, text=True, errors="replace")
    check("its Vivado process is gone", seen and not re.search(rf"\b{seen[0]}\b", q.stdout), [seen, q.stdout])


STEPS = [s1_board, s2_board_import, s3_move, s4_coverage, s5_snapshot, s6_quick_build, s7_ila, s8_export, s9_serial,
         s10_ila_parse, s11_strategy, s12_mcp, s13_crashed_child]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    only = {int(x) for x in ap.parse_args().only.split(",") if x}
    out = ROOT / "tests" / "results" / "e2e-v11-latest.json"
    out.parent.mkdir(exist_ok=True)
    project.vivado_connect("managed")
    if only and 1 not in only and (PROJ / "ef_v11.xpr").exists():
        project.project_open(str(PROJ / "ef_v11.xpr"))
    for i, fn in enumerate(STEPS, 1):
        if only and i not in only:
            continue
        log(f"=== step {i}: {fn.__name__}")
        try:
            fn()
        except Exception:  # noqa
            check(f"{fn.__name__} raised", False, traceback.format_exc()[-2500:])
        out.write_text(json.dumps(RESULTS, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    E.S.stop()
    ok = sum(r["ok"] for r in RESULTS)
    log(f"RESULT: {ok}/{len(RESULTS)} checks passed in {time.time() - T0:.0f}s")
    return 0 if ok == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
