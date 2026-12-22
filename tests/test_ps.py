"""Offline tests of the ARM tools (no Vivado, Vitis or board needed): python tests/test_ps.py"""
import json
import re
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from easyfpga import arm, axi_regs  # noqa: E402

FAIL = r"\bFAIL(ED|URE)?\b"


def test_board_profile_uses_every_mio_once():
    b = json.loads((ROOT / "easyfpga" / "boards" / "bx71-v3.json").read_text(encoding="utf-8"))["ps"]
    used = {}
    for k, v in b["config"].items():
        m = re.fullmatch(r"MIO (\d+)(?: \.\. (\d+))?", v)
        for pin in range(int(m[1]), int(m[2] or m[1]) + 1) if m else []:
            assert pin not in used, f"MIO {pin}: {k} and {used[pin]}"
            used[pin] = k
    for pin in list(range(1, 7)) + [8] + [g["mio"] for g in b["gpio"].values()]:  # QSPI on 1-6, its feedback clock on 8
        assert pin not in used, f"MIO {pin} is taken by {used.get(pin)}"
    assert int(b["config"]["PCW_UIPARAM_DDR_BUS_WIDTH"].split()[0]) == b["ddr"]["width"] == 16 * b["ddr"]["chips"]


def test_gcc_messages():
    m = arm.gcc_messages("src/main.c: In function 'main':\nsrc/main.c:5:37: error: expected ';' before 'return'\n"
                         "src\\a.c:4:9: warning: unused variable 'x' [-Wunused-variable]\n"
                         "D:/x/ld.exe: build/00_main.o: in function `main':\n"
                         "E:\\p\\sw\\a/src/main.c:9: undefined reference to `foo'\n")
    assert m["errors"][0] == {"file": "src/main.c", "line": 5, "text": "expected ';' before 'return'"}
    assert m["warnings"][0]["file"] == "src/a.c" and m["warnings"][0]["line"] == 4
    assert m["errors"][1]["line"] == 9 and m["errors"][1]["text"] == "undefined reference to `foo'"


def test_judge():
    assert arm.judge("Hello\r\nPS TEST PASS", None, FAIL) == "pass"
    assert arm.judge("Hello", None, FAIL) is None
    assert arm.judge("PASS\r\nPS TEST FAIL", None, FAIL) == "fail"
    assert arm.judge("a b", ["a", "c"], FAIL) is None and arm.judge("a b c", ["a", "c"], FAIL) == "pass"
    assert arm.judge("bypassed, failover", None, FAIL) is None


def test_run_script():
    s = arm.run_script(Path("E:/my dir/a.elf"), Path("E:/my dir/ps7_init.tcl"), None, 512)
    assert "fpga -file" not in s and "\nps7_post_config" not in s
    assert '"E:/my dir/a.elf"' in s and "0x1ffffffc" in s and "0x10100000" in s
    assert s.index("rst -system") < s.index("ps7_init}") < s.index("dow ") < s.index("\ncon\n")
    s = arm.run_script(Path("a.elf"), Path("i.tcl"), Path("d.bit"), 1024, "C305AB")
    assert s.index("fpga -file d.bit") < s.index("ps7_init}") < s.index("\nps7_post_config")
    assert s.count('jtag_cable_name =~ "*C305AB*"') >= 4
    for script in (s, arm.state_script()):
        assert script.count("{") == script.count("}") and script.count("[") == script.count("]")


def test_flash_job():
    c = (arm.TEMPLATES / "ps_flash" / "main.c").read_text(encoding="utf-8")
    assert f"0x{arm.FLASH_JOB:08X}U" in c and f"0x{arm.FLASH_DATA:08X}U" in c, "addresses differ between Python and C"
    j = arm.flash_job(b"123456789")
    assert j == [(0x02000000, 0x45464C41), (0x02000004, 0), (0x02000008, 9), (0x0200000C, 0xCBF43926), (0x02000010, 0)]
    assert arm.flash_job(b"1", True)[4][1] == 1
    s = arm.run_script(Path("w.elf"), Path("i.tcl"), None, 512, "", (Path("E:/a b/BOOT.BIN"), arm.FLASH_DATA), j)
    assert s.index("dow w.elf") < s.index('dow -data "E:/a b/BOOT.BIN" 0x2000100') < s.index("mwr -force 0x2000000 0x45464c41") < s.index("\ncon\n")
    r = arm.reboot_script()
    assert "rst -system" in r and "dow" not in r and r.count("{") == r.count("}")


def test_retry_after_a_jtag_glitch():
    log = ("EF ps7_init done\n\rDownloading Program -- a.elf\n\tsection, .text: 0x00100000 - 0x00106507\n\r  0%    0MB   0.0MB/s\r"
           "Memory write error at 0x108000. Invalid DAP IDCODE 0cc300ba. APB AP transaction error, DAP status 0x03186017\n"
           "    while executing\n\"dow a.elf\"\n")
    e = arm.script_errors(log)
    assert e[0].startswith("Memory write error at 0x108000") and arm.GLITCH_RE.search(e[0]), e
    assert not arm.GLITCH_RE.search("no ARM found on JTAG") and not arm.GLITCH_RE.search("DDR does not work: 0x00100000 reads 0")
    s = arm.reboot_script("C305")
    f = arm.slower(s)
    assert "set slow 0\n" in s and "set slow 1\n" in f and "set slow 0\n" not in f and 'level == 0 && name =~ "*C305*"' in f


def test_axi_regs():
    regs = axi_regs.normalize([{"name": "ctrl", "width": 2, "reset": 1, "strobe": True}, {"name": "id", "access": "ro", "value": "0x1234"},
                               {"name": "key", "access": "ro", "width": 1, "doc": "a  button"}])
    assert [r["offset"] for r in regs] == [0, 4, 8] and axi_regs.addr_bits(regs) == 4
    assert [(p["name"], p["dir"], p["width"]) for p in axi_regs.ports(regs)] == [("ctrl_o", "output", 2), ("ctrl_wr_o", "output", 1), ("key_i", "input", 1)]
    v = axi_regs.verilog("my_regs", regs, "20260101")
    assert "module my_regs (" in v and "rd_mux = 32'h00001234;" in v and "{31'd0, key_i}" in v and v.count("begin") == v.count("end\n") + v.count("end else")
    h = axi_regs.c_header("my_regs", regs, 0x43C00000)
    assert "#define MY_REGS_KEY  0x008U /* ro, 1 bit: a button */" in h and "0x43C00000U" in h
    for bad in ([], [{"name": "Upper"}], [{"name": "a"}, {"name": "a"}], [{"name": "a", "width": 33}], [{"name": "a", "width": 2, "reset": 4}],
                [{"name": "a", "access": "ro", "reset": 1}], [{"name": "a", "colour": 1}], [{"name": "reg"}]):
        try:
            axi_regs.normalize(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad}")


def test_import_xsa():
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        for name, files in (("a", ["ps7_init.tcl", "x.hwh"]), ("b", ["ps7_init.tcl", "top.bit"]), ("c", ["x.hwh"])):
            with zipfile.ZipFile(t / f"{name}.xsa", "w") as z:
                for f in files:
                    z.writestr(f, f)
        assert arm.hw_info(t / "sw") is None
        assert arm.import_xsa(t / "sw", t / "b.xsa", {"uart": "UART1"})["bitstream"] and (t / "sw/hw/design.bit").exists()
        assert not arm.import_xsa(t / "sw", t / "a.xsa", {"uart": "UART1"})["bitstream"]
        assert not (t / "sw/hw/design.bit").exists(), "the bitstream of the previous export must not survive"
        assert arm.hw_info(t / "sw")["uart"] == "UART1"
        try:
            arm.import_xsa(t / "sw", t / "c.xsa", {})
            raise AssertionError("an XSA without PS must be refused")
        except arm.PsError as e:
            assert "ps7_init" in str(e)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
