"""easy-fpga end-to-end acceptance test on a real Vivado.

Drives the SAME functions the MCP tools expose, through a real Vivado session:
project + files + lint + simulation + IP (clk_wiz, fifo) + constraints + synthesis +
timing diagnosis + timing fix + full automated build + bitstream + reports +
strategy exploration + block design + project-mode IP simulation + crash recovery
+ MCP stdio protocol.

usage: python tests/e2e_full.py [--from N] [--only N,M] [--part xc7a35tcsg324-1]
"""
import argparse
import asyncio
import json
import os
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from easyfpga.ops import auto, flow, ip, project, report, sim, xdc  # noqa: E402
from easyfpga.ops.core import E  # noqa: E402
from easyfpga.bridge import kill_tree, pid_alive  # noqa: E402

EX = ROOT / "examples" / "ef_demo"
BUILD = ROOT / "build"
PROJ = BUILD / "ef_demo"
PART = "xc7a35tcsg324-1"
RESULTS = []
T0 = time.time()


def log(*a):
    print(f"[{time.time() - T0:7.1f}s]", *a, flush=True)


def check(name, cond, detail=None):
    RESULTS.append({"check": name, "ok": bool(cond), "detail": detail, "t": round(time.time() - T0, 1)})
    log(("PASS " if cond else "FAIL ") + name + ("" if cond or detail is None else f"  -> {str(detail)[:600]}"))
    return cond


def short(x, n=400):
    s = json.dumps(x, ensure_ascii=False, default=str)
    return s if len(s) <= n else s[:n] + "..."


# ------------------------------------------------------------------ steps
def s01_session():
    st = project.vivado_connect("managed")
    check("managed Vivado session starts", st.get("connected") and st.get("mode") == "managed", st)
    check("Tcl 8.5 bridge + structured lib loaded", st.get("lib_version", "") != "", st)
    u = E.tcl('set x "unicode 中文 {brace} \\[ok\\] $"')
    check("unicode / special characters round-trip", u == "unicode 中文 {brace} [ok] $", u)
    r = project.run_tcl("expr {1/0}")
    check("Tcl errors are returned, not crashing", r["ok"] is False and "divide by zero" in r["result"], r)
    ps = project.part_search("xc7a35tcsg324")
    check("part_search finds xc7a35tcsg324-1", any(p["part"] == PART for p in ps["parts"]), short(ps))


def s02_project():
    r = project.project_create("ef_demo", str(PROJ), PART, overwrite=True)
    check("project_create", r["part"] == PART, r)
    for f in ("lfsr8.v", "uart_tx.v", "mac_unit.v", "ef_demo_top.v"):
        w = project.file_write(f"src/{f}", (EX / "src" / f).read_text(encoding="utf-8"))
        check(f"file_write src/{f} + lint clean", w["lint"]["ok"] and w.get("added"), short(w))
    for f in ("tb_uart_tx.v", "tb_top.v"):
        w = project.file_write(f"sim/{f}", (EX / "sim" / f).read_text(encoding="utf-8"))
        check(f"file_write sim/{f} -> sim_1", w["lint"]["ok"] and "sim_1" in str(w.get("added")), short(w))
    bad = "module broken(input a, output b);\n  wire t;\n  assign b = a\nendmodule\n"
    w = project.file_write("src/broken.v", bad)
    errs = w["lint"]["errors"]
    check("lint catches a syntax error with file:line in seconds",
          not w["lint"]["ok"] and errs and errs[0].get("line") in (3, 4), short(w["lint"]))
    project.files_remove(["src/broken.v"], delete_from_disk=True)
    fl = project.files_list()
    names = [Path(f["path"]).name for fs in fl["filesets"] for f in fs["files"]]
    check("files_remove + files_list", "broken.v" not in names and "tb_top.v" in names, names)


def s03_sim_unit():
    r = sim.sim_run("tb_uart_tx", files=["src/uart_tx.v", "sim/tb_uart_tx.v"])
    check("standalone sim tb_uart_tx PASS", r["verdict"] == "pass", short(r, 800))
    log("   sim output:", r.get("output"), f"{r.get('seconds')}s")
    p = PROJ / "sim" / "tb_fail_check.v"
    p.write_text('`timescale 1ns/1ps\nmodule tb_fail_check; initial begin #10 $display("FAIL: intentional mismatch"); $finish; end endmodule\n')
    r = sim.sim_run("tb_fail_check", files=[str(p)])
    check("failing testbench is reported as fail", r["verdict"] == "fail", short(r))
    p.write_text('`timescale 1ns/1ps\nmodule tb_hang; reg c=0; always #5 c=~c; endmodule\n')
    r = sim.sim_run("tb_hang", files=[str(p)], timeout_s=40)
    check("hanging testbench is killed by timeout", r["verdict"] == "timeout", short(r))
    p.unlink()


def s04_ip():
    s = ip.ip_search("fifo")
    check("ip_search fifo", any("fifo_generator" in d["vlnv"] for d in s["ips"]), short(s))
    d = ip.ip_describe("clk_wiz", filter="CLKOUT1_REQ*")
    check("ip_describe clk_wiz (probe instance, params + recipe)",
          "CONFIG.CLKOUT1_REQUESTED_OUT_FREQ" in d["config"] and d.get("easyfpga_recipe"), short(d))
    left = E.tcl("get_ips -quiet ef_probe*")
    check("probe IP cleaned up", left == "", left)
    try:
        ip.ip_create("clk_wiz", "clk_bad", {"CLKOUT1_REQUESTED_OUT_FREQ": "99999"})
        check("invalid IP parameter rejected", False, "no error raised")
    except Exception as e:  # noqa
        check("invalid IP parameter rejected with Vivado message", "clk_bad" not in E.tcl("get_ips -quiet"), str(e)[:300])
    c = ip.ip_create("clk_wiz", "clk_wiz_0", {"PRIM_IN_FREQ": "100.000", "CLKOUT1_REQUESTED_OUT_FREQ": "150.000",
                                             "USE_RESET": "true", "RESET_TYPE": "ACTIVE_HIGH", "USE_LOCKED": "true"})
    ports = {p["name"] for p in c.get("ports", [])}
    check("ip_create clk_wiz_0 150 MHz + template/ports", {"clk_in1", "clk_out1", "reset", "locked"} <= ports, short(c, 900))
    f = ip.ip_create("fifo_generator", "fifo_generator_0",
                     {"Fifo_Implementation": "Common_Clock_Block_RAM", "Input_Data_Width": "8", "Input_Depth": "512",
                      "Output_Data_Width": "8", "Performance_Options": "First_Word_Fall_Through",
                      "Reset_Type": "Synchronous_Reset"})
    ports = {p["name"] for p in f.get("ports", [])}
    check("ip_create fifo_generator_0 + ports", {"clk", "srst", "din", "wr_en", "rd_en", "dout", "full", "empty"} <= ports,
          short(f, 900))
    check("ip_list shows 2 IPs", len(ip.ip_list()["ips"]) == 2, ip.ip_list())


def s05_elab_xdc():
    project.set_top("ef_demo_top")
    e = project.elaborate_design()
    names = {p["name"] for p in e.get("ports", [])}
    check("elaborate_design: IP OOC runs + ok + exact port list",
          e["ok"] and {"clk", "btn_rst", "uart_tx", "led[0]"} <= names, short(e, 900))
    pins = {"led[0]": "H5", "led[1]": "J5", "led[2]": "T9", "led[3]": "T10", "uart_tx": "D10", "btn_rst": "D9"}
    cons = [{"kind": "clock", "port": "clk", "freq_mhz": 100, "name": "sys_clk"},
            {"kind": "pin", "port": "clk", "pin": "E3"}]
    cons += [{"kind": "pin", "port": p, "pin": v} for p, v in pins.items()]
    cons += [{"kind": "false_path", "id": "async_btn", "from": "btn_rst", "from_type": "ports"},
             {"kind": "false_path", "id": "slow_outputs", "to": "led[*] uart_tx", "to_type": "ports"},
             {"kind": "bitstream"}]
    r = xdc.xdc_set(cons)
    check("xdc_set writes clock/pins/false paths/bitstream config",
          len(r["added"]) + len(r["replaced"]) == len(cons), r)
    r2 = xdc.xdc_set([{"kind": "pin", "port": "led[3]", "pin": "T10", "iostandard": "LVCMOS33", "slew": "slow"}])
    txt = xdc.xdc_show()["text"]
    check("xdc_set is idempotent (replace, no duplicates)", r2["replaced"] == ["pin:led[3]"] and txt.count("ef:pin:led[3]") == 2, r2)
    # clk feeds clk_wiz whose own XDC already defines the input clock -> remove our duplicate create_clock
    rm = xdc.xdc_remove(["clock:clk"])
    check("xdc_remove (duplicate clock of clk_wiz input)", rm["removed"] == ["clock:clk"], rm)
    s = project.snapshot_create("before-synth")
    check("snapshot_create", s["files"] >= 8, s)


def s06_synth_timing_fail():
    # start from the un-pipelined MAC (MAC_PIPE=0) so the timing failure is reproducible on reruns
    project.file_write("src/ef_demo_top.v", (EX / "src" / "ef_demo_top.v").read_text(encoding="utf-8"))
    r = flow.run_synthesis(force=True)
    u = r.get("utilization", {})
    check("run_synthesis ok (incl. IP OOC runs)", r.get("ok"), short(r, 1200))
    check("synthesis returns utilization numbers", {"LUT", "FF", "DSP"} <= set(u), u)
    a = report.constraints_audit(design="synth")
    check("constraints_audit: ready for bitstream", a["ok_for_bitstream"], short(a["issues"], 1200))
    t = report.timing_paths(n=5, design="synth", detail=1)
    p0 = t["paths"][0] if t["paths"] else {}
    cats = [a_["category"] for a_ in p0.get("advice", [])]
    check("un-pipelined MAC violates timing @150 MHz (detected)", p0.get("violated") and p0.get("slack_ns", 0) < 0,
          short(p0, 600))
    check("diagnosis points at DSP / logic depth", any(c in cats for c in ("dsp", "logic-depth")), cats)
    log("   worst path:", p0.get("from"), "->", p0.get("to"), "slack", p0.get("slack_ns"), "levels", p0.get("logic_levels"),
        "cells", p0.get("cell_types"))
    for a_ in p0.get("advice", [])[:3]:
        log("   advice:", a_["category"], "-", a_["advice"][:140])


def s07_fix_and_build():
    top = (PROJ / "src" / "ef_demo_top.v").read_text(encoding="utf-8")
    top = top.replace("parameter integer MAC_PIPE    = 0", "parameter integer MAC_PIPE    = 1")
    w = project.file_write("src/ef_demo_top.v", top)
    check("apply timing fix (MAC_PIPE=1) + lint", w["lint"]["ok"], short(w))
    b = auto.build_all(to="bitstream", sim_top="tb_uart_tx")
    stages = {s["stage"]: s["ok"] for s in b["stages"]}
    log("   build stages:", stages, "verdict:", b["verdict"])
    check("build_all: every gate passes", b["ok"], short(b, 2500))
    check("timing met after fix", stages.get("timing"), [s for s in b["stages"] if s["stage"] == "timing"])
    bit = b.get("bitstream")
    check("bitstream written", bit and Path(bit).exists() and Path(bit).stat().st_size > 100000, bit)
    check("Markdown build report written", b.get("report") and Path(b["report"]).exists(), b.get("report"))


def s08_reports():
    ts = report.timing_summary(design="impl")
    d = ts["design"]
    check("timing_summary(impl): WNS/TNS/WHS/THS parsed", all(k in d for k in ("WNS", "TNS", "WHS", "THS")), d)
    check("clock definitions incl. MMCM generated clock",
          any(c.get("generated") in ("1", "true") or "clk_out1" in c["name"] for c in ts["clock_defs"]), ts["clock_defs"])
    log("   WNS", d.get("WNS"), "WHS", d.get("WHS"), "clocks", [(c["name"], c.get("freq_mhz")) for c in ts["clock_defs"]])
    tp = report.timing_paths(n=3, design="impl", detail=0)
    check("timing_paths(impl) all met", tp["paths"] and not tp["violated_count"], short(tp, 600))
    u = report.utilization(design="impl", hierarchical=True)
    check("utilization(impl, hierarchical)", u["summary"].get("BRAM", {}).get("used", 0) >= 0.5 and u.get("hierarchy"), short(u, 900))
    pw = report.power_report(design="impl")
    check("power_report", isinstance(pw.get("total_w"), float), pw)
    cdc = report.cdc_report(design="impl")
    check("cdc_report runs", "clock_pairs" in cdc, short(cdc, 600))
    drc = report.drc_report(design="impl")
    check("drc_report structured", isinstance(drc["violations"], list), short(drc, 600))
    pl = xdc.pin_lookup(pins=["E3", "H5"])
    check("pin_lookup E3 is clock capable", any(p["pin"] == "E3" and p["clock_capable"] in ("1", "true") for p in pl["pins"]),
          pl)
    st = flow.run_status()
    check("run_status", any(r["run"] == "impl_1" for r in st["runs"]), short(st, 600))
    j = PROJ / ".easyfpga" / "journal.tcl"
    check("journal.tcl records the session", j.exists() and "ip_create" in j.read_text(encoding="utf-8"), str(j))


def s09_strategy():
    r = flow.strategy_explore(["Performance_Explore", "Performance_ExtraTimingOpt"], adopt_best=False)
    rows = r["ranking"]
    log("   ranking:", [(x["strategy"], x["WNS"], x["status"]) for x in rows])
    check("strategy_explore: 2 strategies in parallel, ranked", len(rows) == 2 and all(x["ok"] for x in rows), short(r, 900))


def s10_ip_sim():
    r = sim.sim_run("tb_top", runtime="all", timeout_s=900)
    log("   tb_top output:", r.get("output"), r.get("seconds"), "s", r.get("mode"))
    check("project-mode sim with clk_wiz + FIFO IP models PASS", r["verdict"] == "pass", short(r, 1500))


def s11_recovery():
    pid = E.S.vivado_pid
    kill_tree(pid)
    time.sleep(3)
    check("Vivado process killed (simulated crash)", not pid_alive(pid), pid)
    info = project.project_info()
    check("auto-recovery: new Vivado + project re-opened", info.get("open") and info.get("name") == "ef_demo",
          short(info, 300))


def s12_block_design():
    bdp = BUILD / "ef_bd"
    project.project_create("ef_bd", str(bdp), PART, overwrite=True)
    ip.bd_create("sys")
    ip.bd_add_port("clk_in", "I", kind="clk", freq_hz=100000000)
    ip.bd_add_port("rst", "I", kind="rst", polarity="ACTIVE_HIGH")
    ip.bd_add_cell("clk_wiz", "clk_wiz_0", {"PRIM_IN_FREQ": "100.000", "CLKOUT1_REQUESTED_OUT_FREQ": "125.000",
                                            "USE_LOCKED": "true", "USE_RESET": "true", "RESET_TYPE": "ACTIVE_HIGH"})
    ip.bd_add_cell("c_counter_binary", "cnt_0", {"Output_Width": "8"})
    ip.bd_connect([["clk_in", "/clk_wiz_0/clk_in1"], ["rst", "/clk_wiz_0/reset"],
                   ["/clk_wiz_0/clk_out1", "/cnt_0/CLK"]])
    ip.bd_make_external(["/cnt_0/Q", "/clk_wiz_0/locked"])
    info = ip.bd_info()
    check("block design built (cells, ports)", len(info["cells"]) == 2 and len(info["ports"]) >= 4, short(info, 800))
    f = ip.bd_finalize()
    check("bd_finalize: validate + wrapper + top", f["ok"] and f.get("top") == "sys_wrapper", short(f, 800))
    xdc.xdc_set([{"kind": "pin", "port": "clk_in", "pin": "E3"},
                 {"kind": "pin", "port": "rst", "pin": "D9"}, {"kind": "pin", "port": "locked_0", "pin": "H5"}]
                + [{"kind": "pin", "port": f"Q_0[{i}]", "pin": p} for i, p in
                   enumerate(["J5", "T9", "T10", "F6", "G6", "G4", "J4", "G3"])] + [{"kind": "bitstream"}])
    r = flow.run_synthesis()
    check("block-design project synthesizes", r.get("ok"), short(r, 1200))
    project.project_open(str(PROJ / "ef_demo.xpr"))


async def _mcp_client():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    params = StdioServerParameters(command=sys.executable, args=["-m", "easyfpga", "serve"], cwd=str(ROOT),
                                   env={**os.environ, "EASYFPGA_MODE": "managed"})
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = (await s.list_tools()).tools
            res = await s.call_tool("project_open", {"path": str(PROJ / "ef_demo.xpr")})
            res2 = await s.call_tool("timing_summary", {"design": "impl"})
            res3 = await s.call_tool("run_tcl", {"script": "get_property PART [current_project]"})
            return tools, res, res2, res3


def s13_mcp():
    E.S.stop()
    tools, res, res2, res3 = asyncio.run(_mcp_client())
    check("MCP stdio: tools listed", len(tools) >= 55, len(tools))
    check("MCP call project_open", not res.isError, res.content[0].text[:300])
    txt = res2.content[0].text
    check("MCP call timing_summary returns WNS", not res2.isError and "WNS" in txt, txt[:300])
    check("MCP call run_tcl", PART in res3.content[0].text, res3.content[0].text[:200])


STEPS = [s01_session, s02_project, s03_sim_unit, s04_ip, s05_elab_xdc, s06_synth_timing_fail, s07_fix_and_build,
         s08_reports, s09_strategy, s10_ip_sim, s11_recovery, s12_block_design, s13_mcp]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="start", type=int, default=1)
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    only = {int(x) for x in a.only.split(",") if x}
    BUILD.mkdir(exist_ok=True)
    for i, fn in enumerate(STEPS, 1):
        if (only and i not in only) or (not only and i < a.start):
            continue
        log(f"=== step {i}: {fn.__name__}")
        if i > 1 and not E.S.conn:
            project.vivado_connect("managed")
            if PROJ.joinpath("ef_demo.xpr").exists() and i != 12:
                project.project_open(str(PROJ / "ef_demo.xpr"))
        try:
            fn()
        except Exception as e:  # noqa
            check(f"{fn.__name__} raised", False, traceback.format_exc()[-2500:])
        (ROOT / "tests" / "results").mkdir(exist_ok=True)
        (ROOT / "tests" / "results" / "e2e-latest.json").write_text(
            json.dumps(RESULTS, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    E.S.stop()
    ok = sum(r["ok"] for r in RESULTS)
    log(f"RESULT: {ok}/{len(RESULTS)} checks passed in {time.time() - T0:.0f}s")
    out = ROOT / "tests" / "results"
    out.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    (out / f"e2e-{stamp}.json").write_text(json.dumps(RESULTS, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    return 0 if ok == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
