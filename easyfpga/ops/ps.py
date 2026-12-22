"""Zynq-7000 processing system: design from board data, XSA, bare-metal C build, run over JTAG with a UART verdict.
MIT License."""
from __future__ import annotations

import json
import re
import subprocess
import threading
import time
from pathlib import Path

from .. import arm, axi_regs
from ..bridge import kill_tree
from . import hw, ip
from .core import E, ToolError, tpath, tq

PS_VLNV = "processing_system7"
RESERVED = ("hw", "bsp", "fsbl", "flash_writer", "include")
BOOT = {0: "JTAG", 1: "QSPI", 2: "NOR", 4: "NAND", 5: "SD", 6: "MMC"}  # SLCR BOOT_MODE[2:0], as in fsbl.h
FACTS = ("PCW_DDR_RAM_HIGHADDR", "PCW_UIPARAM_DDR_PARTNO", "PCW_UIPARAM_DDR_BUS_WIDTH", "PCW_UIPARAM_ACT_DDR_FREQ_MHZ",
         "PCW_ACT_APU_PERIPHERAL_FREQMHZ", "PCW_UART0_PERIPHERAL_ENABLE", "PCW_UART0_UART0_IO", "PCW_UART0_BAUD_RATE",
         "PCW_UART1_PERIPHERAL_ENABLE", "PCW_UART1_UART1_IO", "PCW_UART1_BAUD_RATE")


# ===================================================================== helpers
def _sw(directory: str) -> Path:
    return (Path(directory) if directory else E.proj_dir()) / "sw"


def _tools() -> dict:
    try:
        return arm.vitis(E.viv.get("root"))
    except arm.PsError as e:
        raise ToolError(str(e)) from None


def _facts() -> dict:
    """What the PS7 cell of the project is really configured to, read back from Vivado."""
    r = E.q("set c {}\n"
            "foreach f [get_files -quiet *.bd] {if {[catch {open_bd_design $f}]} continue; "
            f"set c [get_bd_cells -quiet -hier -filter {{VLNV =~ *:{PS_VLNV}:*}}]; if {{[llength $c]}} break}}\n"
            "if {![llength $c]} {::ef::jobj} else {::ef::jobj cell [::ef::jstr $c] bd [::ef::jstr [current_bd_design]] "
            + " ".join(f"{k} [::ef::jstr [get_property CONFIG.{k} $c]]" for k in FACTS) + "}", 300)
    if not r.get("cell"):
        raise ToolError("the project has no processing_system7 block: use ps_create(board=...) first")
    uarts = [u for u in ("UART1", "UART0") if r[f"PCW_{u}_PERIPHERAL_ENABLE"] == "1"]
    out = {"bd": r["bd"], "cell": r["cell"], "cpu_mhz": round(float(r["PCW_ACT_APU_PERIPHERAL_FREQMHZ"]), 1),
           "ddr": {"part": r["PCW_UIPARAM_DDR_PARTNO"], "bus": r["PCW_UIPARAM_DDR_BUS_WIDTH"],
                   "mhz": round(float(r["PCW_UIPARAM_ACT_DDR_FREQ_MHZ"]), 1),
                   "size_mb": (int(r["PCW_DDR_RAM_HIGHADDR"], 16) + 1) >> 20}}
    if uarts:
        u = uarts[0]
        out["uart"] = {"instance": u, "pins": r[f"PCW_{u}_{u}_IO"], "baud": int(r[f"PCW_{u}_BAUD_RATE"])}
    return out


def _saved(sw: Path) -> dict:
    f = sw.parent / ".easyfpga" / "ps.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def _save(d: dict) -> None:
    (E.ef_dir() / "ps.json").write_text(json.dumps(d), encoding="utf-8")


def _uart_port(info: dict) -> str:
    """COM port of the PS UART: by the USB id in the board profile, because boards often have a second port for the PL."""
    usb = info.get("uart_usb") or {}
    if not usb:
        return hw._pick_port("")
    ports = hw.serial_ports()["ports"]
    key = f"{usb['vid']}:{usb['pid']}".upper()
    match = [p["port"] for p in ports if key in p["hwid"].upper()]
    if len(match) == 1:
        return match[0]
    raise ToolError(f"{len(match)} serial ports with USB id {key} (the PS UART of {info.get('board')}): "
                    f"{match or [p['port'] + ' ' + p['description'] for p in ports]}. Plug in the board or pass port=...")


class _Xsdb(threading.Thread):
    """Runs an xsdb script and records its 'EF ...' lines while they appear."""

    def __init__(self, exe: str, script: str, name: str, cwd: Path):
        super().__init__(daemon=True)
        f = cwd / name
        f.write_text(script, encoding="utf-8", newline="\n")
        kw = {"creationflags": 0x08000000} if arm.IS_WIN else {"start_new_session": True}
        self.p = subprocess.Popen([exe, f.name], cwd=str(cwd), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, **kw)
        self.text, self.steps = "", []
        self.start()

    def run(self):
        for raw in self.p.stdout:
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            self.text += line + "\n"
            if line.startswith("EF "):
                self.steps.append(line[3:])
        self.p.wait()

    def stop(self):
        if self.p.poll() is None:
            kill_tree(self.p.pid)
        self.join(5)


# ===================================================================== tools
def ps_create(board: str, name: str = "ps_sys", config: dict | None = None, finalize: bool = True) -> dict:
    """Zynq-7000: create a block design with the ARM processing system configured from the board profile - crystal, MIO
    voltages, DDR part and width, UART, QSPI, SD, USB pins. Never guess these values: a wrong DDR part or bus width
    stops the ARM from starting. config overrides single PCW_* parameters. finalize=True validates, generates the
    wrapper and sets it as top; use False to add AXI peripherals first (bd_add_cell, bd_automation, then bd_finalize).
    Next: ps_export, ps_app_build, ps_run. No synthesis is needed as long as the PL stays empty."""
    from .board import _load
    b = _load(board)
    if not b.get("ps"):
        raise ToolError(f"board {b['name']} has no 'ps' section in {b['file']}: take crystal, MIO voltages, DDR part and width and "
                        "the UART pins from the schematic and add them (see boards/bx71-v3.json)")
    p = E.require_project()
    if p.get("part", "").lower() != b["part"].lower():
        raise ToolError(f"project part is {p.get('part')} but board {b['name']} carries {b['part']}")
    if E.tcl(f"get_files -quiet {tq(name + '.bd')}", 60):
        raise ToolError(f"block design {name} already exists: use another name, or bd_open and ip tools to change it")
    want = {"PCW_USE_M_AXI_GP0": "0", **b["ps"]["config"], **{k.replace("CONFIG.", ""): str(v) for k, v in (config or {}).items()}}
    E.mut(f"create_bd_design {tq(name)}\n"
          f"set ps [create_bd_cell -type ip -vlnv {tq(ip._bd_vlnv(PS_VLNV))} ps7]\n"
          "apply_bd_automation -rule xilinx.com:bd_rule:processing_system7 -config "
          "{make_external \"FIXED_IO, DDR\" apply_board_preset \"0\" Master \"Disable\" Slave \"Disable\"} $ps\n"
          f"set_property -dict {ip._cfg_list(want)} $ps", f"ps_create {name} for {b['name']}")
    got = E.q("::ef::jobj " + " ".join(f"{k} [::ef::jstr [get_property CONFIG.{k} [get_bd_cells ps7]]]" for k in want), 120)
    changed = {k: {"asked": v, "vivado": got[k]} for k, v in want.items() if got[k] != v}
    _save({"board": b["name"], "uart_usb": b["ps"].get("uart", {}).get("usb")})
    out = {**_facts(), "board": b["name"], "notes": b["ps"].get("notes", "")}
    if changed:
        out["warning"] = f"Vivado did not take these values as given: {changed}"
    if want.get("PCW_USE_M_AXI_GP0") == "1" and finalize:
        finalize, out["note"] = False, "M_AXI_GP0 is on: connect its clock and slaves, then call bd_finalize"
    if finalize:
        f = ip.bd_finalize()
        out.update(ok=f["ok"], **({"top": f["top"], "wrapper": f["wrapper"]} if f["ok"] else {k: f[k] for k in ("stage", "error", "messages")}))
    else:
        E.mut("save_bd_design", "ps_create")
        out["ok"] = True
    return out


def ps_axi_regs(registers: list[dict], name: str = "pl_regs", finalize: bool = True) -> dict:
    """Connect the ARM with your logic in the PL through registers. From one table this makes an AXI4-Lite slave in Verilog
    (src/<name>.v), wires it to M_AXI_GP0 of the PS design, assigns the address, brings every register out as a port of the
    wrapper, and writes sw/include/<name>.h for the C program. registers: [{"name": "led_ctrl", "access": "rw", "width": 2,
    "reset": 1, "doc": "..."}, {"name": "key", "access": "ro", "width": 1}, {"name": "id", "access": "ro", "value": 0x1234},
    {"name": "go", "access": "rw", "strobe": true}]. rw: the ARM writes, <name>_o goes to the PL (strobe adds <name>_wr_o,
    high for one clock after a write). ro: the PL drives <name>_i, or a constant value. All ports belong to the clock pl_clk
    (FCLK_CLK0, reset pl_resetn), so synchronise other signals first. Call it again with a changed table to update everything.
    Next: instantiate <bd>_wrapper in your top, run_implementation, ps_export(bitstream=True), ps_app_build, ps_run."""
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
        raise ToolError("name must consist of lower case letters, digits and _")
    try:
        regs = axi_regs.normalize(registers)
    except (ValueError, TypeError) as e:
        raise ToolError(f"register table: {e}") from None
    facts = _facts()
    bd, ps7, cell = facts["bd"], facts["cell"].lstrip("/"), f"{name}_0"
    from .project import file_write, set_top
    v = file_write(f"src/{name}.v", axi_regs.verilog(name, regs, time.strftime("%Y%m%d")))
    if not v["lint"]["ok"]:
        return {"ok": False, "stage": "lint", **v}
    want = {p["name"]: p for p in axi_regs.ports(regs)}
    saved = _saved(_sw(""))
    old = saved.get("axi", {}).get(name, {})
    exists = bool(E.tcl(f"get_bd_cells -quiet {tq(cell)}", 60))
    s = "update_compile_order -fileset sources_1\n"
    if exists:
        s += f"update_module_reference [get_ips -all {tq(f'{bd}_{cell}_*')}]\n"
        for p in old:
            if p not in want or old[p] != want[p]["width"]:
                s += (f"set n [get_bd_nets -quiet -of_objects [get_bd_ports -quiet {tq(p)}]]\nif {{[llength $n]}} {{delete_bd_objs $n}}\n"
                      f"delete_bd_objs [get_bd_ports -quiet {tq(p)}]\n")
    else:
        s += (f"set ps [get_bd_cells {tq(ps7)}]\n"
              "if {[get_property CONFIG.PCW_USE_M_AXI_GP0 $ps] ne {1}} {set_property CONFIG.PCW_USE_M_AXI_GP0 1 $ps}\n"
              f"create_bd_cell -type module -reference {tq(name)} {tq(cell)}\n"
              "set x [get_bd_cells -quiet -filter {VLNV =~ *:axi_interconnect:* || VLNV =~ *:smartconnect:*}]\n"
              "set x [expr {[llength $x] ? [lindex $x 0] : {New AXI Interconnect}}]\n"
              "apply_bd_automation -rule xilinx.com:bd_rule:axi4 -config [list Clk_master Auto Clk_slave Auto Clk_xbar Auto "
              f"Master /{ps7}/M_AXI_GP0 Slave /{cell}/s_axi ddr_seg Auto intc_ip $x master_apm 0] [get_bd_intf_pins {tq(cell + '/s_axi')}]\n"
              f"if {{![llength [get_bd_ports -quiet pl_clk]]}} {{\n"
              f"  create_bd_port -dir O -type clk pl_clk\n  connect_bd_net [get_bd_pins {tq(ps7 + '/FCLK_CLK0')}] [get_bd_ports pl_clk]\n"
              f"  create_bd_port -dir O -type rst pl_resetn\n  connect_bd_net [get_bd_pins {tq(cell + '/s_axi_aresetn')}] [get_bd_ports pl_resetn]\n}}\n")
    for p in want.values():
        rng = f"-from {p['width'] - 1} -to 0 " if p["width"] > 1 else ""
        s += (f"if {{![llength [get_bd_ports -quiet {tq(p['name'])}]]}} {{create_bd_port -dir {'O' if p['dir'] == 'output' else 'I'} {rng}{tq(p['name'])}; "
              f"connect_bd_net [get_bd_pins {tq(cell + '/' + p['name'])}] [get_bd_ports {tq(p['name'])}]}}\n")
    s += "assign_bd_address -quiet\nsave_bd_design\n"
    E.mut(s, f"ps_axi_regs {name}", 900)
    seg = E.tcl(f"set r {{}}; foreach g [get_bd_addr_segs -quiet -of_objects [get_bd_addr_spaces {tq(ps7 + '/Data')}]] "
                f"{{if {{[string match *{cell}* $g]}} {{set r \"[get_property OFFSET $g] [get_property RANGE $g]\"}}}}; set r", 60).split()
    if not seg:
        return {"ok": False, "stage": "address", "error": "Vivado assigned no address to the register block"}
    base = int(seg[0], 0)
    h = _sw("") / "include" / f"{name}.h"
    h.parent.mkdir(parents=True, exist_ok=True)
    h.write_text(axi_regs.c_header(name, regs, base), encoding="utf-8", newline="\n")
    saved.setdefault("axi", {})[name] = {p["name"]: p["width"] for p in want.values()}
    _save(saved)
    out = {"ok": True, "updated": exists, "verilog": v["path"], "c_header": str(h), "base": f"0x{base:08X}", "range": seg[1],
           "registers": [{"name": r["name"], "address": f"0x{base + r['offset']:08X}", "access": r["access"], "width": r["width"]} for r in regs],
           "wrapper_ports": [f"{p['dir']} {'[' + str(p['width'] - 1) + ':0] ' if p['width'] > 1 else ''}{p['name']}" for p in want.values()]
           + ["output pl_clk", "output pl_resetn"]}
    if finalize:
        top = E.tcl("get_property top [get_filesets sources_1]", 60)
        f = ip.bd_finalize(set_as_top=False)
        if not f["ok"]:
            return {**out, "ok": False, **{k: f[k] for k in ("stage", "error", "messages")}}
        wrapper = Path(f["wrapper"]).stem
        if top in ("", name, wrapper):
            set_top(wrapper)
        out["wrapper"] = f["wrapper"]
    return out


def ps_export(file: str = "", bitstream: bool = False) -> dict:
    """Export the hardware description (XSA) for software and prepare <project>/sw/hw. Call it again after every change of
    the block design. bitstream=True includes the implemented design (needs run_implementation first); without it the
    ARM is started alone and the PL is left as it is. file: extra place for the .xsa, default <project>/<bd>.xsa."""
    facts = _facts()
    xsa = Path(file) if file else E.proj_dir() / f"{facts['bd']}.xsa"
    if bitstream and not E.run_done_ok(E.run("impl_1"), "write_bitstream"):
        raise ToolError("there is no finished bitstream: call run_implementation first, or bitstream=False for the ARM alone")
    if bitstream and E.run("impl_1").get("NEEDS_REFRESH") == "1":
        raise ToolError("the bitstream is older than the design: call run_implementation again")
    r = E.S.eval(f"write_hw_platform -fixed -force {'-include_bit ' if bitstream else ''}-file {tpath(xsa)}", 900, check=False)
    if not r.get("ok") or not xsa.exists():
        return {"ok": False, "error": r.get("result"), "messages": r.get("messages", [])[-10:]}
    E.journal(f"write_hw_platform -fixed -force {'-include_bit ' if bitstream else ''}-file {tpath(xsa)}", "ps_export")
    sw = _sw("")
    saved = _saved(sw)
    try:
        info = arm.import_xsa(sw, xsa, {"board": saved.get("board", ""), "uart_usb": saved.get("uart_usb"),
                                        "uart": facts.get("uart", {}).get("instance", ""),
                                        "baud": facts.get("uart", {}).get("baud", 115200), "ddr_mb": facts["ddr"]["size_mb"]})
    except arm.PsError as e:
        raise ToolError(str(e)) from None
    return {"ok": True, "xsa": str(xsa), "bitstream": info["bitstream"], "sw": str(sw), **facts}


def ps_app_build(app: str = "hello", libs: list[str] | None = None, optimize: str = "-O2", defines: list[str] | None = None,
                 stack_kb: int = 16, heap_kb: int = 64, directory: str = "", timeout_s: int = 600) -> dict:
    """Compile a bare-metal C program for the ARM (Cortex-A9 core 0): all .c/.S files in <project>/sw/<app>/src. Write them
    with file_write first; if there are none, a tested example is copied there (Hello World on the PS UART plus a check of
    the whole DDR). The BSP with the drivers (xil_printf, xgpiops, xuartps, ...) is generated from the last ps_export and
    cached. libs: Vitis libraries such as xilffs, lwip211. Returns errors and warnings with file:line and the .elf.
    directory: project folder, only needed when the project is not open in Vivado."""
    if not re.fullmatch(r"[A-Za-z]\w*", app) or app in RESERVED:
        raise ToolError(f"'{app}' is not usable as program name (letters, digits, _; not {', '.join(RESERVED)})")
    sw = _sw(directory)
    if not arm.hw_info(sw):
        raise ToolError(f"{sw / 'hw'} is missing: call ps_export first")
    tools = _tools()
    out: dict = {"app": app}
    src = sw / app / "src"
    if not [p for p in src.rglob("*") if p.suffix.lower() in (".c", ".s")] if src.exists() else True:
        src.mkdir(parents=True, exist_ok=True)
        t = arm.TEMPLATES / "ps_hello" / "main.c"
        (src / "main.c").write_bytes(t.read_bytes())
        out["example"] = f"no sources yet: copied the example to {src / 'main.c'}"
    libs = libs or []
    t0 = time.time()
    b = arm.build_bsp(tools, sw, libs, timeout_s)
    out["bsp"] = "cached" if b.get("cached") else f"generated in {time.time() - t0:.0f} s"
    if not b["ok"]:
        return {**out, "ok": False, "stage": "bsp", **{k: v for k, v in b.items() if k not in ("ok", "cached")}}
    return {**out, **arm.compile_app(tools, sw, app, optimize, defines or [], stack_kb * 1024, heap_kb * 1024,
                                     [x[3:] if x.startswith("lib") else x for x in libs], timeout_s)}


def ps_run(app: str = "hello", expect: list[str] | None = None, port: str = "", baud: int = 0, timeout_s: float = 30,
           confirm: bool = False, cable: str = "", fail_on: str = r"\bFAIL(ED|URE)?\b", directory: str = "") -> dict:
    """Run the program on the real ARM: reset the PS over JTAG, load the bitstream if ps_export included one, initialise
    clocks, DDR and pins (ps7_init), check the DDR, load the .elf, start it and judge its UART output. pass = every string
    of expect arrived, or, without expect, PASS was printed; fail_on (regex) means fail. Volatile: flash and SD card are
    not touched, but a running ARM program is stopped, so it needs confirm=True after the user agreed. The port is found
    by the USB id of the board. If nothing arrives, the result says where the CPU hangs. cable: JTAG cable name or serial
    number when several boards are connected."""
    if not confirm:
        raise ToolError("this resets the ARM on real hardware: call again with confirm=True after the user agreed")
    sw = _sw(directory)
    info, elf = _fresh_elf(sw, app)
    bit = sw / "hw" / "design.bit"
    script = arm.run_script(elf, sw / "hw" / "ps7_init.tcl", bit if info["bitstream"] else None, info.get("ddr_mb", 0), cable)
    return {"app": app, **_execute(sw, info, script, elf, expect, port, baud, timeout_s, cable, fail_on)}


def ps_boot_image(app: str = "hello", debug: bool = False, directory: str = "") -> dict:
    """Make BOOT.BIN, so that the board starts the program by itself at power-on: boot loader (FSBL) + bitstream, if
    ps_export included one + the program built by ps_app_build. Use it with ps_flash (QSPI), or copy it to a FAT32 SD card
    and set the boot switch to SD. debug=True: the boot loader reports its steps on the UART too."""
    sw = _sw(directory)
    _fresh_elf(sw, app)
    tools = _tools()
    f = arm.build_fsbl(tools, sw, debug)
    if not f["ok"]:
        return {"stage": "fsbl", **f}
    return {"stage": "bootgen", "fsbl": "cached" if f["cached"] else "generated", **arm.boot_image(tools, sw, app)}


def ps_flash(app: str = "hello", expect: list[str] | None = None, port: str = "", baud: int = 0, confirm: bool = False,
             cable: str = "", directory: str = "", timeout_s: float = 300, unlock: bool = False) -> dict:
    """Write the BOOT.BIN of ps_boot_image into the QSPI flash, from where the board starts at power-on. PERMANENT: it
    replaces what is stored at the start of the flash, so it needs confirm=True after the user agreed to exactly this. A
    small program on the ARM checks the image it got over JTAG (CRC), erases only blocks that differ, programs, and reads
    everything back. Works in every position of the boot switch; 3-byte address flash up to 16 MB. If the switch is on
    QSPI the PS is then reset and must start from the flash by itself: 'boot' is judged like in ps_run. A write-protected
    flash is reported and not written; unlock=True (tell the user) lifts the protection for the time of writing."""
    if not confirm:
        raise ToolError("this overwrites the QSPI flash of the board permanently: call again with confirm=True after the user agreed")
    sw = _sw(directory)
    info, elf = _fresh_elf(sw, app)
    image = sw / app / "build" / "BOOT.BIN"
    if not image.exists() or image.stat().st_mtime < elf.stat().st_mtime:
        raise ToolError(f"{image} is missing or older than the program: call ps_boot_image(app='{app}') first")
    tools = _tools()
    src = sw / "flash_writer" / "src"
    src.mkdir(parents=True, exist_ok=True)
    (src / "main.c").write_bytes((arm.TEMPLATES / "ps_flash" / "main.c").read_bytes())
    b = arm.compile_app(tools, sw, "flash_writer", "-O2", [], 16 * 1024, 16 * 1024, [])
    if not b["ok"]:
        return {**b, "ok": False, "stage": "flash writer", "hint": "is QSPI enabled in the PS configuration?"}
    script = arm.run_script(Path(b["elf"]), sw / "hw" / "ps7_init.tcl", None, info.get("ddr_mb", 0), cable,
                            (image, arm.FLASH_DATA), arm.flash_job(image.read_bytes(), unlock))
    w = _execute(sw, info, script, Path(b["elf"]), None, port, baud, timeout_s, cable, r"\bFAIL(ED|URE)?\b")
    out = {"ok": w["ok"], "image": str(image), "bytes": image.stat().st_size, "write": w}
    if any("nothing written, write-protected" in x for x in w["output"]):
        out["hint"] = "the flash is write-protected; tell the user, then repeat with unlock=True (the protection is restored after writing)"
    if w["ok"] and w["boot_switch"] == "QSPI":
        out["boot"] = _execute(sw, info, arm.reboot_script(cable), elf, expect, port, baud, 60, cable, r"\bFAIL(ED|URE)?\b")
        out["ok"] = out["boot"]["ok"]
    elif w["ok"]:
        out["note"] = f"written and verified; set the boot switch to QSPI (now {w['boot_switch']}) and power-cycle the board"
    return out


def _fresh_elf(sw: Path, app: str) -> tuple[dict, Path]:
    """Hardware info and program file, refused when missing or older than the sources or the exported hardware."""
    info = arm.hw_info(sw)
    elf = sw / app / "build" / f"{app}.elf"
    if not info or not elf.exists():
        raise ToolError(f"{elf} not found: call ps_app_build(app='{app}') first")
    newer = [p.name for d in (sw / app / "src", sw / "include") if d.exists() for p in d.rglob("*")
             if p.is_file() and p.stat().st_mtime > elf.stat().st_mtime]
    if newer or (sw / "hw" / "info.json").stat().st_mtime > elf.stat().st_mtime:
        raise ToolError(f"{elf.name} is older than {newer or 'the exported hardware'}: call ps_app_build again")
    return info, elf


def _execute(sw: Path, info: dict, script: str, *args) -> dict:
    """_attempt, repeated once with a slower JTAG clock if the download was disturbed (nothing has run at that point)."""
    out = _attempt(sw, info, script, *args)
    if out["verdict"] == "download-failed" and any(arm.GLITCH_RE.search(e) for e in out["errors"]):
        first = out["errors"][0]
        out = {**_attempt(sw, info, arm.slower(script), *args), "retried": f"with a slower JTAG clock after: {first}"}
    return out


def _attempt(sw: Path, info: dict, script: str, elf: Path, expect: list[str] | None, port: str, baud: int, timeout_s: float,
             cable: str, fail_on: str) -> dict:
    """Run an xsdb script while listening to the UART, and judge what the program prints after the reset."""
    tools = _tools()
    serial = hw._pyserial()
    port = port or _uart_port(info)
    baud = baud or info.get("baud", 115200)
    try:
        ser = serial.Serial(port, baud, timeout=0.05)
    except (serial.SerialException, OSError) as e:
        raise ToolError(f"cannot open {port}: {e} (is another serial terminal using it?)") from None
    raw, verdict, fresh, t_run = b"", None, False, None
    x = _Xsdb(tools["xsdb"], script, "run.tcl", sw / "hw")
    try:
        t_end = time.time() + 120  # reset, configuration and download
        while time.time() < t_end:
            raw += ser.read(4096)
            if not fresh and ("ps7_init done" in x.steps or "reset" in x.steps):
                raw, fresh = b"", True  # what came before belongs to the previous program
            if t_run is None and "running" in x.steps:
                t_run, t_end = time.time(), time.time() + timeout_s
            if fresh:
                verdict = arm.judge(raw.decode("utf-8", "replace"), expect, fail_on)
            if verdict and t_run or (t_run is None and not x.is_alive() and "running" not in x.steps):
                break
        if t_run:
            time.sleep(0.2)
            raw += ser.read(4096)
    finally:
        ser.close()
        x.join(10)
        x.stop()
        (sw / "hw" / "run.log").write_text(x.text, encoding="utf-8")
    text = raw.decode("utf-8", "replace") if fresh else ""
    mode = next((int(s.split()[1], 0) & 7 for s in x.steps if s.startswith("bootmode ") and len(s.split()) > 1), None)
    out = {"verdict": verdict or ("timeout" if t_run else "download-failed"), "ok": verdict == "pass", "port": port,
           "baud": baud, "steps": [s for s in x.steps if not s.startswith("bootmode")],
           "boot_switch": BOOT.get(mode, str(mode)), "output": [ln for ln in text.replace("\r", "").split("\n") if ln.strip()][-120:]}
    if not t_run:
        out.update(errors=arm.script_errors(x.text), log=str(sw / "hw" / "run.log"))
    elif verdict is None:
        out["cpu"] = _where(tools, sw, elf, cable)
        out["hint"] = ("the expected text did not arrive" if text.strip() else
                       "nothing came from the UART: check that the board routes this UART to this port") + "; cpu shows where core 0 is"
    return out


def _where(tools: dict, sw: Path, elf: Path, cable: str) -> dict:
    """Registers of core 0 and the source line of its program counter."""
    rc, txt, late = arm.xilinx_script(tools["xsdb"], arm.state_script(cable), "state.tcl", sw / "hw", 60)
    regs = dict(m.groups() for m in re.finditer(r"^EF reg (\w+): (\w+)", txt, re.M))
    state = re.search(r"^EF state (.*)$", txt, re.M)
    out = {"state": state[1].strip() if state else "unknown", **regs}
    for r in ("pc", "lr"):
        if r in regs:
            _, a, _ = arm._run([tools["addr2line"], "-f", "-i", "-p", "-s", "-e", str(elf), "0x" + regs[r].removeprefix("0x")], elf.parent, 30)
            out[f"{r}_at"] = " <- ".join(x.replace("(inlined by)", "").strip() for x in a.splitlines() if "DWARF" not in x)
    return out if regs or state else {"errors": arm.script_errors(txt)}
