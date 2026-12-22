"""Bare-metal software for the Zynq-7000 PS without Vivado: Vitis lookup, BSP, gcc and xsdb scripts.  MIT License."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import zipfile
import zlib
from pathlib import Path

from . import locator
from .bridge import tpath, tq
from .hdl import _run

IS_WIN = sys.platform == "win32"
CPU = ["-mcpu=cortex-a9", "-mfpu=vfpv3", "-mfloat-abi=hard"]
PROC = "ps7_cortexa9_0"
SW_EXT = {".c", ".h", ".s", ".ld"}
TEMPLATES = Path(__file__).resolve().parent / "templates"
FLASH_JOB, FLASH_DATA = 0x02000000, 0x02000100  # DDR addresses, same as in templates/ps_flash/main.c


class PsError(RuntimeError):
    pass


# ---------------------------------------------------------------- tools
def vitis(viv_root: str | Path | None = None) -> dict:
    """Vitis tools that belong to this Vivado: xsct (BSP generation), xsdb (JTAG debugger), arm-none-eabi-gcc."""
    cands = [locator.load_config().get("vitis"), os.environ.get("EASYFPGA_VITIS"), os.environ.get("XILINX_VITIS")]
    if viv_root:
        r = Path(viv_root)
        cands += [r.parent.parent / "Vitis" / r.name, r.parent / "Vitis"]  # .../Vivado/2022.1 or .../2024.2/Vivado
    ext = ".bat" if IS_WIN else ""
    for c in filter(None, cands):
        root = Path(c)
        gcc = root / "gnu" / "aarch32" / ("nt" if IS_WIN else "lin") / "gcc-arm-none-eabi" / "bin"
        if (root / "bin" / f"xsct{ext}").exists() and gcc.exists():
            return {"root": str(root), "xsct": str(root / "bin" / f"xsct{ext}"), "xsdb": str(root / "bin" / f"xsdb{ext}"),
                    "gcc": str(gcc / "arm-none-eabi-gcc"), "size": str(gcc / "arm-none-eabi-size"),
                    "addr2line": str(gcc / "arm-none-eabi-addr2line"), "bootgen": str(root / "bin" / f"bootgen{ext}")}
    raise PsError("Vitis (with xsct and the ARM gcc) was not found next to Vivado. Programs for the ARM need it: install "
                  "Vitis of the same version, or set EASYFPGA_VITIS to its folder, e.g. D:/Xilinx/Vitis/2022.1")


def xilinx_script(exe: str, script: str, name: str, cwd: Path, timeout: float) -> tuple[int, str, bool]:
    """Run a Tcl script with xsct or xsdb. Returns exit code, output, timed out."""
    f = cwd / name
    f.write_text(script, encoding="utf-8", newline="\n")
    return _run([exe, f.name], cwd, timeout)


# ---------------------------------------------------------------- hardware handoff
def import_xsa(sw: Path, xsa: Path, info: dict) -> dict:
    """Copy the hardware description into sw/hw with what the later steps need from it (ps7_init.tcl, bitstream)."""
    hw = sw / "hw"
    data = xsa.read_bytes()
    if hw.exists():
        shutil.rmtree(hw)
    hw.mkdir(parents=True)
    (hw / "hw.xsa").write_bytes(data)
    with zipfile.ZipFile(hw / "hw.xsa") as z:
        names = z.namelist()
        if "ps7_init.tcl" not in names:
            raise PsError(f"{xsa} has no ps7_init.tcl: it does not contain a Zynq-7000 processing system")
        (hw / "ps7_init.tcl").write_bytes(z.read("ps7_init.tcl"))
        bits = [n for n in names if n.lower().endswith(".bit")]
        if bits:
            (hw / "design.bit").write_bytes(z.read(bits[0]))
    info = {**info, "xsa": str(xsa), "sha": hashlib.sha256(data).hexdigest(), "bitstream": bool(bits)}
    (hw / "info.json").write_text(json.dumps(info, indent=1, ensure_ascii=False), encoding="utf-8")
    return info


def hw_info(sw: Path) -> dict | None:
    f = sw / "hw" / "info.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None


# ---------------------------------------------------------------- board support package
def bsp_script(sw: Path, uart: str, libs: list[str]) -> str:
    """HSI script: standalone BSP with drivers for everything in the XSA, plus the matching linker script."""
    port = f"ps7_{uart.lower().replace('uart', 'uart_')}" if uart else ""
    lines = [f"set hw [hsi::open_hw_design {tpath(sw / 'hw' / 'hw.xsa')}]",
             f"hsi::create_sw_design bsp -proc {PROC} -os standalone"]
    lines += [f"hsi::add_library {tq(x)}" for x in libs]
    if port:
        lines += [f"hsi::set_property CONFIG.{k} {port} [hsi::get_os]" for k in ("stdin", "stdout")]
    lines += [f"hsi::generate_bsp -dir {tpath(sw / 'bsp')} -compile",
              f"hsi::generate_app -hw $hw -os standalone -proc {PROC} -app empty_application -dir {tpath(sw / 'bsp' / 'link')}",
              "exit"]
    return "\n".join(lines) + "\n"


def build_bsp(tools: dict, sw: Path, libs: list[str], timeout: float = 600) -> dict:
    """Generate and compile the BSP, unless the one on disk was made from the same XSA and libraries."""
    info = hw_info(sw)
    bsp, lib = sw / "bsp", sw / "bsp" / PROC / "lib" / "libxil.a"
    want = {"sha": info["sha"], "libs": sorted(libs), "uart": info.get("uart", ""), "vitis": tools["root"]}
    stamp = bsp / "easyfpga.json"
    if lib.exists() and stamp.exists() and json.loads(stamp.read_text(encoding="utf-8")) == want:
        return {"ok": True, "cached": True}
    if bsp.exists():
        shutil.rmtree(bsp)
    work = sw / "hw"
    rc, out, late = xilinx_script(tools["xsct"], bsp_script(sw, want["uart"], libs), "make_bsp.tcl", work, timeout)
    (work / "make_bsp.log").write_text(out, encoding="utf-8")
    link = bsp / "link"
    if late or not lib.exists() or not (link / "lscript.ld").exists():
        bad = [x.strip() for x in out.splitlines() if re.search(r"\berror\b", x, re.I)][:15]
        return {"ok": False, "cached": False, "error": "timeout" if late else "BSP generation failed",
                "errors": bad or out.splitlines()[-15:], "log": str(work / "make_bsp.log")}
    shutil.rmtree(link / "empty_application_bsp", ignore_errors=True)  # a second copy of the BSP that nobody needs
    stamp.write_text(json.dumps(want), encoding="utf-8")
    return {"ok": True, "cached": False}


# ---------------------------------------------------------------- compile and link
GCC_RE = re.compile(r"^(?P<file>.+?):(?P<line>\d+)(?::\d+)?: (?P<sev>fatal error|error|warning): (?P<text>.*)$")
LINK_RE = re.compile(r"(undefined reference to .*|region `\S+' overflowed.*|cannot find -l\S+|will not fit in region.*|"
                     r"multiple definition of .*)$")


def gcc_messages(out: str) -> dict:
    """gcc and linker output -> errors and warnings with file and line."""
    res: dict[str, list] = {"errors": [], "warnings": []}
    for ln in out.splitlines():
        m = GCC_RE.match(ln.strip())
        if m:
            row = {"file": m["file"].replace("\\", "/"), "line": int(m["line"]), "text": m["text"]}
            res["warnings" if m["sev"] == "warning" else "errors"].append(row)
        elif LINK_RE.search(ln):
            where = re.match(r"(.+?\.\w+):(\d+): ", ln.strip())
            res["errors"].append({"file": where[1].replace("\\", "/") if where else "", "line": int(where[2]) if where else 0,
                                  "text": LINK_RE.search(ln)[1]})
    return res


def compile_app(tools: dict, sw: Path, app: str, opt: str, defines: list[str], stack: int, heap: int, libs: list[str],
                timeout: float = 300) -> dict:
    """Compile sw/<app>/src and link it against the BSP into sw/<app>/build/<app>.elf."""
    d = sw / app
    src = sorted(p for p in (d / "src").rglob("*") if p.suffix.lower() in (".c", ".s"))
    build = d / "build"
    shutil.rmtree(build, ignore_errors=True)
    build.mkdir(parents=True)
    bsp = f"../bsp/{PROC}"
    ld = "src/lscript.ld" if (d / "src" / "lscript.ld").exists() else "../bsp/link/lscript.ld"
    msgs, objs = {"errors": [], "warnings": []}, []
    for i, f in enumerate(src):
        obj = f"build/{i:02d}_{f.stem}.o"
        # DWARF 4: addr2line of the Vitis tool chain cannot read the default format of its own gcc
        cmd = [tools["gcc"], *CPU, opt, "-g3", "-gdwarf-4", "-Wall", "-Wextra", "-ffunction-sections", "-fdata-sections",
               *[f"-D{x}" for x in defines], "-Isrc", "-I../include", f"-I{bsp}/include", "-c", f.relative_to(d).as_posix(), "-o", obj]
        rc, out, late = _run(cmd, d, timeout)
        m = gcc_messages(out)
        if rc and not m["errors"]:
            m["errors"] = [{"file": f.name, "line": 0, "text": "timeout" if late else out.strip()[-600:]}]
        for k in msgs:
            msgs[k] += m[k]
        objs.append(obj)
    if msgs["errors"]:
        return {"ok": False, "stage": "compile", **msgs}
    elf = f"build/{app}.elf"
    cmd = [tools["gcc"], *CPU, "-Wl,-build-id=none", "-Wl,--gc-sections", "-specs=../bsp/link/Xilinx.spec", f"-Wl,-T,{ld}",
           f"-Wl,--defsym=_STACK_SIZE={stack}", f"-Wl,--defsym=_HEAP_SIZE={heap}", f"-Wl,-Map,build/{app}.map",
           f"-L{bsp}/lib", "-o", elf, *objs, "-Wl,--start-group,-lxil,-lgcc,-lc,-lm" + "".join(f",-l{x}" for x in libs)
           + ",--end-group"]
    rc, out, late = _run(cmd, d, timeout)
    if rc or not (d / elf).exists():
        m = gcc_messages(out)
        return {"ok": False, "stage": "link", "warnings": msgs["warnings"],
                "errors": m["errors"] or [{"file": "", "line": 0, "text": "timeout" if late else out.strip()[-1500:]}]}
    rc, out, _ = _run([tools["size"], elf], d, 60)
    n = re.findall(r"^\s*(\d+)\s+(\d+)\s+(\d+)", out, re.M)
    size = dict(zip(("text", "data", "bss"), map(int, n[0]))) if n else {}
    return {"ok": True, "elf": str(d / elf), "size_bytes": size, "sources": [f.relative_to(d).as_posix() for f in src], **msgs}


# ---------------------------------------------------------------- boot image
def build_fsbl(tools: dict, sw: Path, debug: bool = False, timeout: float = 600) -> dict:
    """First stage boot loader of Vitis for this hardware: sets up clocks, DDR and pins, loads the PL and the program."""
    d, info = sw / "fsbl", hw_info(sw)
    want = {"sha": info["sha"], "debug": debug, "vitis": tools["root"]}
    elf, stamp = d / "fsbl.elf", d / "easyfpga.json"
    if elf.exists() and stamp.exists() and json.loads(stamp.read_text(encoding="utf-8")) == want:
        return {"ok": True, "cached": True}
    shutil.rmtree(d, ignore_errors=True)
    script = [f"hsi::open_hw_design {tpath(sw / 'hw' / 'hw.xsa')}",
              f"hsi::create_sw_design fsbl -proc {PROC} -os standalone -app zynq_fsbl"]
    if debug:
        script.append("hsi::set_property -name APP_COMPILER_FLAGS -value \"-DFSBL_DEBUG_INFO\" -objects [hsi::current_sw_design]")
    script += [f"hsi::generate_app -dir {tpath(d)} -compile", "exit"]
    rc, out, late = xilinx_script(tools["xsct"], "\n".join(script) + "\n", "make_fsbl.tcl", sw / "hw", timeout)
    (sw / "hw" / "make_fsbl.log").write_text(out, encoding="utf-8")
    made = d / "executable.elf"
    if late or not made.exists():
        bad = [x.strip() for x in out.splitlines() if re.search(r"\berror\b", x, re.I)][:15]
        return {"ok": False, "error": "timeout" if late else "building the FSBL failed", "errors": bad or out.splitlines()[-15:],
                "log": str(sw / "hw" / "make_fsbl.log")}
    made.replace(elf)
    stamp.write_text(json.dumps(want), encoding="utf-8")
    return {"ok": True, "cached": False}


def boot_image(tools: dict, sw: Path, app: str) -> dict:
    """FSBL + bitstream (if exported) + program -> sw/<app>/build/BOOT.BIN."""
    parts = ["[bootloader]fsbl/fsbl.elf"] + (["hw/design.bit"] if hw_info(sw)["bitstream"] else []) + [f"{app}/build/{app}.elf"]
    bif, out = sw / app / "build" / "boot.bif", sw / app / "build" / "BOOT.BIN"
    bif.write_text("the_ROM_image:\n{\n" + "".join(f"  {p}\n" for p in parts) + "}\n", encoding="utf-8", newline="\n")
    out.unlink(missing_ok=True)
    rc, txt, late = _run([tools["bootgen"], "-arch", "zynq", "-image", f"{app}/build/boot.bif", "-w", "on", "-o", f"{app}/build/BOOT.BIN"],
                         sw, 120)
    if rc or not out.exists():
        return {"ok": False, "error": "timeout" if late else "bootgen failed", "errors": txt.splitlines()[-12:]}
    return {"ok": True, "file": str(out), "bytes": out.stat().st_size, "contents": parts}


def flash_job(image: bytes, unlock: bool = False, offset: int = 0) -> list[tuple[int, int]]:
    """Words that tell the flash writer (templates/ps_flash) what to do with the image at FLASH_DATA."""
    return [(FLASH_JOB + 4 * i, v) for i, v in enumerate((0x45464C41, offset, len(image), zlib.crc32(image), int(unlock)))]


# ---------------------------------------------------------------- JTAG
SLOW_HZ = 6000000
GLITCH_RE = re.compile(r"Invalid DAP|DAP status|AP transaction error|Memory (read|write) error", re.I)


def slower(script: str) -> str:
    """The same script with a reduced JTAG clock. Some boards and cables make a mistake now and then at the default speed."""
    return script.replace("set slow 0\n", "set slow 1\n", 1)


def _pick_apu(cable: str) -> str:
    """Tcl: connect, wait for the ARM, reopen a cable whose data stream is out of step, refuse to guess between boards."""
    flt = 'name =~ "APU*"' + (f' && jtag_cable_name =~ "*{cable}*"' if cable else "")
    port = "level == 0" + (f' && name =~ "*{cable}*"' if cable else "")
    return (
        "set slow 0\nset f0 0\n"
        "proc say {s} {puts \"EF $s\"; flush stdout}\n"
        "proc bye {code} {\n  global f0\n"
        f"  if {{$f0}} {{catch {{jtag targets -set -filter {{{port}}}; jtag frequency $f0}}}}\n"
        "  catch {disconnect}\n  exit $code\n}\n"
        "proc die {s} {puts \"EFERR $s\"; flush stdout; bye 3}\n"
        "if {[catch {connect} e]} {die \"no hw_server: $e\"}\n"
        f"if {{$slow}} {{after 500; if {{[catch {{jtag targets -set -filter {{{port}}}; set f0 [jtag frequency]; "
        f"jtag frequency {SLOW_HZ}}} e]}} {{say \"JTAG clock not changed: $e\"}} else {{say \"JTAG clock {SLOW_HZ // 1000000} MHz\"}}}}\n"
        "set n 0\n"
        "for {set i 0} {$i < 24} {incr i} {\n"
        "  after 500\n"
        f"  set n [llength [targets -nocase -filter {{{flt}}} -target-properties]]\n"
        "  if {$n} break\n"
        # seen on a real board: the chain is fine but the driver reads it shifted by two bytes until the port is reopened
        "  if {$i == 9 && [string match *error* [jtag targets]]} {say \"reopen the JTAG cable\"; catch {jtag targets -close}; "
        "after 1000; catch {jtag targets -open}}\n}\n"
        "if {!$n && [string match {*DAP (*} [targets]]} {die {the debug port of the ARM is stuck: press the reset button of the "
        "board or switch its power off and on, then repeat}}\n"
        "if {!$n} {die \"no ARM found on JTAG: [string map [list \\n { | }] [string trim [jtag targets]]]\"}\n"
        "if {$n > 1} {die \"$n boards found, pass cable=...: [string map [list \\n { | }] [jtag targets]]\"}\n"
        f"proc apu {{}} {{targets -set -nocase -filter {{{flt}}}}}\n"
        f"proc core {{}} {{targets -set -nocase -filter {{{flt.replace('APU*', '*Cortex-A9*#0*')}}}}}\n")


def run_script(elf: Path, init_tcl: Path, bit: Path | None, ddr_mb: int, cable: str = "",
               data: tuple[Path, int] | None = None, words: list[tuple[int, int]] | None = None) -> str:
    """xsdb script: reset the PS, optionally configure the PL, initialise clocks/DDR/pins, check the DDR, load and start.
    data and words are put into the DDR before the program starts."""
    s = _pick_apu(cable) + (
        "apu\n"
        "say \"bootmode [mrd -force -value 0xF800025C]\"\n"
        "rst -system\nafter 1000\n")
    if bit:
        s += (f"targets -set -nocase -filter {{name =~ \"xc7z*\"{' && jtag_cable_name =~ ' + chr(34) + '*' + cable + '*' + chr(34) if cable else ''}}}\n"
              f"fpga -file {tpath(bit)}\nsay \"pl configured\"\n")
    s += ("core\ncatch {stop}\nrst -processor\nafter 100\n"
          "apu\nconfigparams force-mem-access 1\n"
          f"source {tpath(init_tcl)}\n"
          "if {[catch {ps7_init} e]} {die \"ps7_init failed (clock, DDR or MIO settings): $e\"}\n")
    if bit:
        s += "ps7_post_config\n"   # opens the PS-PL level shifters: only sensible with a design in the PL
    s += "say \"ps7_init done\"\n"
    if ddr_mb:
        top = ddr_mb * 1024 * 1024
        s += (f"set tests {{0x00100000 0x5AA5F00F 0x00100004 0xA55A0FF0 {hex(top // 2 + 0x100000)} 0x12345678 {hex(top - 4)} 0x87654321}}\n"
              "foreach {a v} $tests {mwr -force $a $v}\n"
              "foreach {a v} $tests {set r [mrd -force -value $a]; if {$r != $v} {die [format \"DDR does not work: "
              "0x%08X reads 0x%08X instead of 0x%08X. Check DDR part, bus width and size\" $a $r $v]}}\n"
              "say \"ddr ok\"\n")
    s += f"core\ndow {tpath(elf)}\n"
    if data:
        s += f"dow -data {tpath(data[0])} {hex(data[1])}\nsay \"data loaded\"\n"
    s += "".join(f"mwr -force {hex(a)} {hex(v)}\n" for a, v in words or [])
    return s + "configparams force-mem-access 0\nsay \"loaded\"\ncon\nsay \"running\"\nbye 0\n"


def reboot_script(cable: str = "") -> str:
    """Reset the whole PS and let it start by itself from the device selected with the boot switch."""
    return _pick_apu(cable) + ("apu\nsay \"bootmode [mrd -force -value 0xF800025C]\"\nrst -system\nsay \"reset\"\n"
                               "say \"running\"\nbye 0\n")


def state_script(cable: str = "") -> str:
    """Where is the CPU? Stops core 0 for a moment, reads its registers and lets it continue."""
    return _pick_apu(cable) + ("core\nsay \"state [state]\"\ncatch {stop}\n"
                               "foreach r {pc lr sp cpsr} {catch {say \"reg [string trim [rrd $r]]\"}}\n"
                               "catch {con}\nbye 0\n")


def script_errors(out: str) -> list[str]:
    err = [ln[6:].strip() for ln in out.splitlines() if ln.startswith("EFERR ")]
    if err:
        return err
    lines = [x for x in (ln.strip() for ln in out.split("while executing")[0].replace("\r", "\n").splitlines()) if x and not x.startswith(("EF ", "("))]
    return [x for x in lines if not re.match(r"(Downloading|\d+%|section, |Setting PC|Successfully)", x)][:6]


# ---------------------------------------------------------------- verdict
def judge(text: str, expect: list[str] | None, fail_on: str) -> str | None:
    """pass, fail or None (not decided yet). With expect every string must have arrived, otherwise PASS in the output decides."""
    if fail_on and re.search(fail_on, text):
        return "fail"
    if expect:
        return "pass" if all(e in text for e in expect) else None
    return "pass" if re.search(r"\bPASS(ED)?\b", text) else None
