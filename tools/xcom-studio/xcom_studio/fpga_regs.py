"""FPGA ULBUS 32-bit register map model and ASCII rd/wr protocol helpers (uart_reg_debug v2)."""

from dataclasses import dataclass
import re
from typing import Dict, List, Optional, Tuple


@dataclass(frozen=True)
class CsBlockInfo:
    cs_index: int
    name: str
    start_addr: int
    end_addr: int
    reg_count: int
    populated: bool
    description: str


CS_BLOCKS: List[CsBlockInfo] = [
    CsBlockInfo(0, "CS0", 0x000, 0x1FC, 128, True, "系统寄存器 (0x000~0x010) + 123 个通用 RW"),
    CsBlockInfo(1, "CS1", 0x200, 0x3FC, 128, True, "128 个 32-bit RW 调试寄存器"),
    CsBlockInfo(2, "CS2", 0x400, 0x5FC, 128, True, "128 个 32-bit RW 调试寄存器"),
    CsBlockInfo(3, "CS3", 0x600, 0x7FC, 128, True, "128 个 32-bit RW 调试寄存器"),
    CsBlockInfo(4, "CS4", 0x800, 0x9FC, 128, True, "128 个 32-bit RW 调试寄存器"),
    CsBlockInfo(5, "CS5", 0xA00, 0xBFC, 128, True, "128 个 32-bit RW 调试寄存器"),
    CsBlockInfo(6, "CS6", 0xC00, 0xDFC, 128, True, "128 个 32-bit RW 调试寄存器"),
    CsBlockInfo(7, "CS7", 0xE00, 0xFFC, 128, False, "预留超时测试区 (未挂从机，读返回 ERR_RD_TIMEOUT)"),
]

# Well-known CS0 system registers (from lbus_demo_slave.v & uart_reg_debug README)
SYSTEM_REG_META: Dict[int, Tuple[str, str, str]] = {
    # addr: (name, access, note)
    0x000: ("SYS_ID", "RO", "系统 ID / 版本 (默认 0x55AA0002)"),
    0x004: ("SCRATCH0", "RW", "通用暂存寄存器 (Async-Reset FF)"),
    0x008: ("LED_CTRL", "RW", "LED 控制 (0=心跳, 3=常亮)"),
    0x00C: ("SYS_STATUS", "RO", "实时状态 ([31:16]=运行秒数, [15:0]=状态位)"),
    0x010: ("HW_CFG", "RO", "硬件能力字 ([23:16]=MODE, [15:8]=CS数, [7:0]=REG数)"),
}


@dataclass
class RegisterState:
    addr: int
    cs_index: int
    name: str
    access: str  # "RO" | "RW" | "TIMEOUT"
    note: str
    value: Optional[int] = None
    prev_value: Optional[int] = None
    status: str = "未读"  # "OK" | "CHANGED" | "ERR_RD_TIMEOUT" | "ERR_*" | "未读"
    watched: bool = False
    change_flash: int = 0  # countdown ticks for highlight animation


def build_default_register_table() -> Dict[int, RegisterState]:
    """Create the full 1024-register map covering CS0..CS7 (0x000..0xFFC, 4-byte aligned)."""
    regs: Dict[int, RegisterState] = {}
    for blk in CS_BLOCKS:
        for i in range(blk.reg_count):
            addr = blk.start_addr + i * 4
            if addr in SYSTEM_REG_META:
                name, access, note = SYSTEM_REG_META[addr]
                watched = True  # Pin key CS0 system regs by default for instant monitoring
            elif not blk.populated:
                name = f"CS7_RSV_{i:03d}"
                access = "TIMEOUT"
                note = "预留超时测试槽位 (悬空)"
                watched = addr == 0xE00
            else:
                name = f"CS{blk.cs_index}_REG_{i:03d}"
                access = "RW"
                note = f"CS{blk.cs_index} 通用 32-bit 调试寄存器"
                watched = False
            regs[addr] = RegisterState(
                addr=addr,
                cs_index=blk.cs_index,
                name=name,
                access=access,
                note=note,
                watched=watched,
            )
    return regs


def format_rd_cmd(addr: int) -> bytes:
    return f"rd {addr:X}\r\n".encode("ascii")


def format_wr_cmd(addr: int, value: int) -> bytes:
    return f"wr {addr:X} {value & 0xFFFFFFFF:08X}\r\n".encode("ascii")


_HEX8_RE = re.compile(r"^(?:0[xX])?([0-9A-Fa-f]{1,8})$")


def parse_fpga_response(line: str) -> Tuple[str, Optional[int], str]:
    """
    Parse one response line from uart_reg_debug FPGA RTL.

    Returns:
        (kind, value, raw_text)
        kind: "VALUE" | "OK" | "ERROR" | "UNKNOWN"
    """
    s = line.strip()
    if not s:
        return ("UNKNOWN", None, "")
    upper = s.upper()
    if upper == "OK":
        return ("OK", None, "OK")
    if upper.startswith("ERR_"):
        return ("ERROR", None, upper)
    m = _HEX8_RE.match(s)
    if m and len(m.group(1)) == 8:
        return ("VALUE", int(m.group(1), 16), upper)
    return ("UNKNOWN", None, s)


def decode_hw_cfg(cfg_val: int) -> Tuple[int, int, int]:
    """Decode 0x010 HW_CFG word into (cs_cfg_mode, cs_num, reg_num_per_cs)."""
    cs_mode = (cfg_val >> 16) & 0xFF
    cs_num = (cfg_val >> 8) & 0xFF
    reg_num = cfg_val & 0xFF
    return (cs_mode, cs_num, reg_num)
