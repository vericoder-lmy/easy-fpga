"""easy-fpga MCP server (stdio).  MIT License."""
from __future__ import annotations

import functools

import anyio
from mcp.server.fastmcp import FastMCP

from . import __version__
from .bridge import BridgeError, TclError
from .ops import auto, board, flow, hw, ila, ip, project, ps, report, sim, xdc
from .ops.core import ToolError

INSTRUCTIONS = f"""easy-fpga {__version__} - drives AMD/Xilinx Vivado for complete FPGA development.

Recommended workflow (each step returns structured data and actionable errors):
1. vivado_status -> project_create(name, dir, board=...) or part=..., or project_open.  board_list / part_search help.
2. file_write HDL into src/ (auto added + syntax-checked in seconds), testbenches into sim/ (tb_*.v).
3. sim_run(top='tb_x') - print PASS/FAIL in testbenches so the verdict is automatic.
4. IP: ip_search -> ip_describe (parameters + recipe) -> ip_create (returns instantiation template/ports).
   Block designs: bd_create, bd_add_cell, bd_connect, bd_make_external, bd_automation, bd_finalize.
5. elaborate_design -> exact port list; board_apply maps ports to board signals (never guess package pins);
   xdc_set for other clocks/pins/io delays (idempotent; re-setting replaces).
6. build_all  = lint -> sim -> synth -> constraint audit -> impl -> bitstream -> timing + report, OR the single
   steps run_synthesis / run_implementation. effort='quick' for try-outs. Always read the "review" stage: critical
   warnings, DRC/methodology findings, and modules or signals the testbench never exercised.
7. If timing fails: timing_paths gives per-path diagnosis + fixes; strategy_explore runs several strategies in
   parallel; snapshot_create before risky edits, snapshot_restore to roll back.
8. On the board: hw_verify(confirm=True) programs and tests over UART with one verdict; if it fails, ila_insert +
   run_implementation + hw_program + ila_capture show the real on-chip signals.
9. Zynq-7000 ARM: ps_create(board) -> ps_export -> file_write C into sw/<app>/src -> ps_app_build -> ps_run(confirm=True):
   clocks/DDR/MIO come from the board profile, the bare-metal C program runs over JTAG and its UART output is judged.
   ps_axi_regs connects your PL logic to the ARM: one register table -> AXI slave, wiring, address, C header.
   With an empty PL no synthesis is needed. Print PASS/FAIL in the C program so the verdict is automatic.
   Start at power-on without a PC: ps_boot_image, then ps_flash (permanent, ask the user first) or BOOT.BIN on an SD card.
10. Anything else: run_tcl (full Tcl, nothing is locked). All changes are journaled to .easyfpga/journal.tcl.
Rules: never program hardware (hw_program, ps_run, ps_flash or hw_verify with programming) without the user's explicit consent. Report WNS/WHS honestly.
Constraint kinds for xdc_set:
{xdc.KINDS_DOC}
"""

mcp = FastMCP("easy-fpga", instructions=INSTRUCTIONS)

TOOLS = [
    # session
    project.vivado_status, project.vivado_connect, project.vivado_restart, project.run_tcl,
    # project & files
    project.part_search, project.project_create, project.project_open, project.project_close, project.project_info,
    project.file_write, project.file_read, project.files_add, project.files_remove, project.files_list,
    project.files_move, project.project_export,
    project.set_top, project.hdl_lint, project.elaborate_design,
    project.snapshot_create, project.snapshot_list, project.snapshot_restore,
    # IP & block design
    ip.ip_search, ip.ip_describe, ip.ip_create, ip.ip_configure, ip.ip_template, ip.ip_list, ip.ip_upgrade,
    ip.ip_remove, ip.bd_create, ip.bd_open, ip.bd_add_cell, ip.bd_add_port, ip.bd_connect, ip.bd_make_external,
    ip.bd_automation, ip.bd_info, ip.bd_finalize,
    # board profiles
    board.board_list, board.board_info, board.board_apply, board.board_import,
    # constraints
    xdc.xdc_set, xdc.xdc_remove, xdc.xdc_show, xdc.pin_lookup, report.constraints_audit,
    # flow
    flow.run_synthesis, flow.run_implementation, flow.run_bitstream, flow.run_status, flow.run_cancel,
    flow.run_messages, flow.strategy_list, flow.strategy_explore, auto.build_all,
    # analysis
    report.timing_summary, report.timing_paths, report.cdc_report, report.utilization, report.power_report,
    report.drc_report, report.methodology_report,
    # simulation & hardware
    sim.sim_run, sim.hw_targets, sim.hw_program, hw.serial_ports, hw.serial_test, hw.hw_verify,
    ila.ila_insert, ila.ila_remove, ila.ila_capture,
    # ARM processing system (Zynq-7000)
    ps.ps_create, ps.ps_axi_regs, ps.ps_export, ps.ps_app_build, ps.ps_run, ps.ps_boot_image, ps.ps_flash,
]


def _wrap(fn):
    @functools.wraps(fn)
    async def tool(*args, **kwargs):
        def call():
            try:
                return fn(*args, **kwargs)
            except TclError as e:
                raise ToolError(f"Vivado error: {e}") from None
            except BridgeError as e:
                raise ToolError(f"Vivado bridge: {e}") from None
        return await anyio.to_thread.run_sync(call)
    return tool


for _fn in TOOLS:
    mcp.add_tool(_wrap(_fn), name=_fn.__name__, description=_fn.__doc__)


@mcp.prompt()
def fpga_design(spec: str) -> str:
    """Design an FPGA function end-to-end from a natural-language spec."""
    return (f"Design this on the FPGA with easy-fpga tools, fully automatically:\n{spec}\n\n"
            "Steps: confirm part/board and clock/pins with the user if unknown; write RTL + a self-checking "
            "testbench printing PASS/FAIL; sim_run until PASS; add IP via ip_create when it is the better choice; "
            "xdc_set clock + pins + bitstream config; build_all; if timing fails use timing_paths advice and "
            "iterate (snapshot first). Finish with a summary: resources, WNS/WHS, power, bitstream path.")


def run():
    mcp.run("stdio")
