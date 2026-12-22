"""IP catalog, IP cores and IP Integrator block designs.  MIT License."""
from __future__ import annotations

import re
from pathlib import Path

from .core import E, ToolError, TclError, tlist, tpath, tq

# Curated knowledge for the most used IPs (parameter names verified by ip_describe at runtime).
IP_RECIPES = {
    "clk_wiz": {
        "what": "MMCM/PLL clock generator (frequency synthesis, phase shift, de-skew).",
        "key_params": {"PRIM_IN_FREQ": "input clock MHz, e.g. 100.000",
                       "CLKOUT1_REQUESTED_OUT_FREQ": "MHz of clk_out1", "CLKOUT2_USED": "true to enable clk_out2",
                       "CLKOUT2_REQUESTED_OUT_FREQ": "MHz", "NUM_OUT_CLKS": "number of outputs",
                       "USE_LOCKED": "true/false", "USE_RESET": "true/false", "RESET_TYPE": "ACTIVE_HIGH|ACTIVE_LOW",
                       "PRIM_SOURCE": "Single_ended_clock_capable_pin|Differential_clock_capable_pin|Global_buffer|No_buffer",
                       "CLKOUT1_REQUESTED_PHASE": "degrees"},
        "example": {"PRIM_IN_FREQ": "100.000", "CLKOUT1_REQUESTED_OUT_FREQ": "200.000", "USE_RESET": "true",
                    "RESET_TYPE": "ACTIVE_HIGH", "USE_LOCKED": "true"},
        "notes": "The IP's own XDC already does create_clock on clk_in1 from PRIM_IN_FREQ and derives the output "
                 "clocks: do NOT add another create_clock on the same board port (Vivado CRITICAL WARNING "
                 "Constraints 18-1056 'completely overrides'). Hold logic in reset until 'locked' is high. "
                 "The input must come from a clock-capable (MRCC/SRCC) pin.",
    },
    "fifo_generator": {
        "what": "Synchronous or asynchronous FIFO (block RAM, distributed RAM, shift register, built-in).",
        "key_params": {"Fifo_Implementation": "Common_Clock_Block_RAM|Common_Clock_Distributed_RAM|"
                                              "Independent_Clocks_Block_RAM|Independent_Clocks_Distributed_RAM",
                       "Input_Data_Width": "bits", "Input_Depth": "16..131072 (power of 2)",
                       "Output_Data_Width": "bits", "Performance_Options": "Standard_FIFO|First_Word_Fall_Through",
                       "Data_Count": "true/false", "Almost_Full_Flag": "true/false", "Reset_Type": "Synchronous_Reset|Asynchronous_Reset"},
        "example": {"Fifo_Implementation": "Common_Clock_Block_RAM", "Input_Data_Width": "8", "Input_Depth": "512",
                    "Performance_Options": "First_Word_Fall_Through"},
        "notes": "Independent clocks FIFO is the standard safe CDC for data buses (its XDC adds the CDC constraints).",
    },
    "blk_mem_gen": {
        "what": "Block RAM / ROM (single, simple dual, true dual port), optional .coe init.",
        "key_params": {"Memory_Type": "Single_Port_RAM|Simple_Dual_Port_RAM|True_Dual_Port_RAM|Single_Port_ROM|Dual_Port_ROM",
                       "Write_Width_A": "bits", "Write_Depth_A": "words", "Read_Width_A": "bits",
                       "Register_PortA_Output_of_Memory_Primitives": "true adds 1 cycle latency, better timing",
                       "Load_Init_File": "true/false", "Coe_File": "absolute path to .coe", "Enable_A": "Always_Enabled|Use_ENA_Pin"},
        "example": {"Memory_Type": "Single_Port_ROM", "Write_Width_A": "16", "Write_Depth_A": "1024",
                    "Load_Init_File": "true", "Coe_File": "E:/proj/src/rom.coe"},
        "notes": "Read latency is 1 cycle (2 with the output register). Use file_write to create the .coe first.",
    },
    "dist_mem_gen": {"what": "LUT-based (distributed) RAM/ROM.",
                     "key_params": {"memory_type": "rom|single_port_ram|simple_dual_port_ram|dual_port_ram",
                                    "data_width": "bits", "depth": "16..65536", "coefficient_file": ".coe path"}},
    "ila": {"what": "Integrated Logic Analyzer for on-chip debug.",
            "key_params": {"C_NUM_OF_PROBES": "1..1024", "C_PROBE0_WIDTH": "bits", "C_DATA_DEPTH": "1024..131072",
                           "C_EN_STRG_QUAL": "1 for storage qualification"},
            "example": {"C_NUM_OF_PROBES": "2", "C_PROBE0_WIDTH": "8", "C_PROBE1_WIDTH": "1", "C_DATA_DEPTH": "2048"}},
    "vio": {"what": "Virtual I/O: read/drive signals from Vivado Hardware Manager.",
            "key_params": {"C_NUM_PROBE_IN": "count", "C_NUM_PROBE_OUT": "count", "C_PROBE_IN0_WIDTH": "bits",
                           "C_PROBE_OUT0_WIDTH": "bits"}},
    "mult_gen": {"what": "Multiplier (DSP48 or LUT).",
                 "key_params": {"PortAWidth": "bits", "PortBWidth": "bits", "Multiplier_Construction": "Use_Mults|Use_LUTs",
                                "OptGoal": "Speed|Area", "PipeStages": "0..n (use the optimum for timing)",
                                "PortAType": "Signed|Unsigned"}},
    "c_addsub": {"what": "Adder/subtracter.", "key_params": {"A_Width": "bits", "B_Width": "bits", "Add_Mode": "Add|Subtract|Add_Subtract", "Latency": "cycles"}},
    "c_counter_binary": {"what": "Binary counter.", "key_params": {"Output_Width": "bits", "Count_Mode": "UP|DOWN|UPDOWN", "Final_Count_Value": "hex"}},
    "dds_compiler": {"what": "Direct Digital Synthesizer (sine/cosine, NCO).",
                     "key_params": {"PartsPresent": "Phase_Generator_and_SIN_COS_LUT", "Output_Width": "bits",
                                    "Phase_Width": "bits", "Output_Selection": "Sine_and_Cosine|Sine|Cosine",
                                    "Phase_Increment": "Fixed|Programmable|Streaming"}},
    "xadc_wiz": {"what": "XADC on-chip ADC/temperature monitor (7-series).",
                 "key_params": {"INTERFACE_SELECTION": "Enable_DRP|Enable_AXI", "TIMING_MODE": "Continuous|Event"}},
    "axi_uartlite": {"what": "AXI UART (block design).", "key_params": {"C_BAUDRATE": "9600..921600", "C_DATA_BITS": "5..8"}},
    "axi_gpio": {"what": "AXI GPIO (block design).", "key_params": {"C_GPIO_WIDTH": "bits", "C_ALL_OUTPUTS": "1/0", "C_IS_DUAL": "1/0"}},
    "proc_sys_reset": {"what": "Reset sequencer for block designs (sync to slowest_sync_clk)."},
    "util_ds_buf": {"what": "Differential/clock buffers (IBUFDS, BUFG, ...).", "key_params": {"C_BUF_TYPE": "IBUFDS|BUFG|OBUFDS|IBUFDSGTE"}},
}


def _vlnv(ip: str) -> str:
    """Resolve 'clk_wiz' or 'xilinx.com:ip:clk_wiz' or full VLNV to the newest installed VLNV."""
    parts = ip.split(":")
    if len(parts) == 4:
        return ip
    name = parts[-1]
    lst = E.q(f"::ef::q_ipdefs {tq(':' + name + ':')} 20", 120)
    exact = [d for d in lst if d["vlnv"].split(":")[2] == name]
    if not exact:
        lst = E.q(f"::ef::q_ipdefs {tq(name)} 20", 120)
        exact = [d for d in lst if d["vlnv"].split(":")[2] == name]
    if not exact:
        raise ToolError(f"IP '{ip}' not found in the catalog for this part. Use ip_search.")
    if len(parts) == 3:
        exact = [d for d in exact if d["vlnv"].startswith(":".join(parts[:2]))] or exact
    # several versions can be installed, e.g. axi_interconnect 1.7 (RTL only) and 2.1 (block design)
    return max(exact, key=lambda d: [int(x) for x in re.findall(r"\d+", d["vlnv"].split(":")[3])])["vlnv"]


def _bd_vlnv(ip: str) -> str:
    """Newest version usable in block designs. Some IPs have a separate one that the normal catalog query does not list
    (axi_interconnect: 1.7 is for RTL only, 2.1 for block designs)."""
    parts = ip.split(":")
    if len(parts) == 4:
        return ip
    r = E.tcl(f"join [get_ipdefs -quiet -all -filter {{NAME == {parts[-1]} && DESIGN_TOOL_CONTEXTS =~ *IPI*}}] \\n", 120).split()
    return max(r, key=lambda v: [int(x) for x in re.findall(r"\d+", v.split(":")[3])]) if r else _vlnv(ip)


def _cfg_list(config: dict | None) -> str:
    items = []
    for k, v in (config or {}).items():
        k = k if k.startswith("CONFIG.") else f"CONFIG.{k}"
        if isinstance(v, bool):
            v = "true" if v else "false"
        items += [k, str(v)]
    return tlist(items)


def _template(ip_file: str) -> dict:
    base = Path(ip_file).with_suffix("")
    for ext, lang in ((".veo", "verilog"), (".vho", "vhdl")):
        f = base.with_suffix(ext)
        if not f.exists():
            # Vivado 2020+ puts generated files under <proj>.gen
            cands = list(Path(str(base).replace(".srcs", ".gen")).parent.glob(f"*{ext}"))
            f = cands[0] if cands else f
        if f.exists():
            txt = f.read_text(errors="replace")
            m = re.search(r"INST_TAG\s*\n(.*?)//\s*INST_TAG_END", txt, re.S) or \
                re.search(r"INST_TAG\s*\n(.*?)--\s*INST_TAG_END", txt, re.S)
            body = (m.group(1) if m else txt).strip()
            ports = []
            for pm in re.finditer(r"\.(\w+)\s*\([^)]*\)\s*\)?\s*[,;]?\s*//\s*(input|output|inout)\s*(?:wire|reg)?\s*(\[[^\]]*\])?",
                                  body):
                ports.append({"name": pm.group(1), "dir": pm.group(2), "width": (pm.group(3) or "").replace(" ", "")})
            return {"language": lang, "template": body, "ports": ports, "file": str(f)}
    return {"template": None, "note": "instantiation template not generated yet (generate=True)"}


# ===================================================================== IP tools
def ip_search(keyword: str, limit: int = 25) -> dict:
    """Search the IP catalog (latest version per IP, filtered to the project part). keyword matches the
    VLNV and display name, e.g. 'fifo', 'clk_wiz', 'bram', 'fft', 'uart', 'axi'."""
    E.require_project()
    res = E.q(f"::ef::q_ipdefs {tq(keyword)} {int(limit)}", 180)
    for d in res:
        r = IP_RECIPES.get(d["vlnv"].split(":")[2])
        if r:
            d["easyfpga_hint"] = r["what"]
    return {"ips": res}


def ip_describe(ip: str, filter: str = "*", limit: int = 400) -> dict:
    """Show every configurable CONFIG.* parameter (with default/current value) of an IP. ip may be an existing
    IP module name in the project or a catalog name/VLNV (a temporary probe instance is created and removed).
    filter narrows parameter names, e.g. '*FREQ*' or 'CLKOUT1*'. Also returns curated tips for common IPs."""
    E.require_project()
    pat = filter or "*"
    existing = E.tcl(f"get_ips -quiet {tq(ip)}", 60)
    if existing:
        info = E.q(f"::ef::q_ip {tq(ip)} {tq(pat)}", 120)
    else:
        vlnv = _vlnv(ip)
        probe = "ef_probe_" + vlnv.split(":")[2][:20]
        script = (f"catch {{set f [get_files -quiet [get_property IP_FILE [get_ips -quiet {probe}]]]; remove_files $f; file delete -force [file dirname $f]}}\n"
                  f"create_ip -vlnv {tq(vlnv)} -module_name {probe}\n"
                  f"set ef_j [::ef::q_ip {probe} {tq(pat)}]\n"
                  f"set f [get_files -quiet [get_property IP_FILE [get_ips {probe}]]]\n"
                  f"remove_files $f\nfile delete -force [file dirname $f]\nset ef_j")
        info = E.q(script, 300)
        info["name"] = None
        info["probe"] = True
    cfg = info.get("config", {})
    cfg.pop("CONFIG.Component_Name", None)
    if len(cfg) > limit:
        info["config"] = dict(list(cfg.items())[:limit])
        info["truncated"] = f"{len(cfg)} parameters, showing {limit}; use filter"
    r = IP_RECIPES.get(info["vlnv"].split(":")[2])
    if r:
        info["easyfpga_recipe"] = r
    return info


def ip_create(ip: str, module_name: str, config: dict | None = None, generate: bool = True,
              replace: bool = False) -> dict:
    """Create and configure an IP core in one step, generate its output products and an OOC synthesis run,
    and return the ready-to-paste instantiation template + port list. ip: catalog name ('clk_wiz') or VLNV.
    config: {param: value} without or with 'CONFIG.' prefix. Invalid parameters are rejected with Vivado's
    message and the half-created IP is removed."""
    E.require_project()
    vlnv = _vlnv(ip)
    if E.tcl(f"get_ips -quiet {tq(module_name)}", 60):
        if not replace:
            raise ToolError(f"IP {module_name} already exists. Use ip_configure or replace=True.")
        _ip_remove(module_name)
    script = f"::ef::ip_create {tq(vlnv)} {tq(module_name)} {{}} {_cfg_list(config)} {1 if generate else 0}"
    try:
        res = E.mut(script, f"ip_create {module_name}", 1800)
    except TclError:
        _ip_remove(module_name)
        raise
    info = E.q(f"::ef::q_ip {tq(module_name)}", 120)
    req = {(k if k.startswith("CONFIG.") else f"CONFIG.{k}") for k in (config or {})}
    applied = {k: v for k, v in info["config"].items() if k in req}
    out = {"module_name": module_name, "vlnv": vlnv, "xci": info["file"], "applied_config": applied,
           "messages": [m for m in res.get("messages", []) if not m.startswith("WARNING")][-15:]}
    if generate:
        out.update(_template(info["file"]))
    return out


def _ip_remove(name: str):
    E.S.eval(f"catch {{set f [get_files -quiet [get_property IP_FILE [get_ips -quiet {tq(name)}]]]\n"
             f"catch {{delete_ip_run [get_files $f]}}\nremove_files $f\nfile delete -force [file dirname $f]}}", 300,
             check=False)


def ip_configure(module_name: str, config: dict, regenerate: bool = True) -> dict:
    """Change parameters of an existing IP and regenerate its output products (OOC run is reset)."""
    script = (f"set_property -dict {_cfg_list(config)} [get_ips {tq(module_name)}]\n")
    if regenerate:
        script += (f"set f [get_files [get_property IP_FILE [get_ips {tq(module_name)}]]]\n"
                   f"catch {{reset_run {tq(module_name + '_synth_1')}}}\nreset_target all $f\n"
                   f"::ef::ip_generate {tq(module_name)}")
    E.mut(script, f"ip_configure {module_name}", 1800)
    info = E.q(f"::ef::q_ip {tq(module_name)}", 120)
    req = {(k if k.startswith("CONFIG.") else f"CONFIG.{k}") for k in config}
    out = {"module_name": module_name, "applied_config": {k: v for k, v in info["config"].items() if k in req}}
    out.update(_template(info["file"]))
    return out


def ip_template(module_name: str) -> dict:
    """Return the instantiation template and port list (name/direction/width) of an IP in the project."""
    f = E.tcl(f"get_property IP_FILE [get_ips {tq(module_name)}]", 60)
    return _template(f)


def ip_list() -> dict:
    """List IPs in the project with VLNV, lock state and available upgrades."""
    return {"ips": E.require_project().get("ips", [])}


def ip_upgrade(module_names: list[str] | None = None) -> dict:
    """Upgrade locked/outdated IPs (e.g. after opening a project from an older Vivado) and regenerate them."""
    sel = f"[get_ips {tlist(module_names)}]" if module_names else "[get_ips]"
    E.mut(f"upgrade_ip {sel}\nforeach ip {sel} {{catch {{::ef::ip_generate $ip}}}}", "ip_upgrade", 3600)
    return ip_list()


def ip_remove(module_name: str) -> dict:
    """Remove an IP from the project and delete its generated files."""
    _ip_remove(module_name)
    E.journal(f"remove_files [get_files [get_property IP_FILE [get_ips {tq(module_name)}]]]", "ip_remove")
    return {"removed": module_name}


# ===================================================================== block design
def bd_create(name: str) -> dict:
    """Create a new IP Integrator block design and make it current."""
    E.require_project()
    E.mut(f"create_bd_design {tq(name)}", f"bd_create {name}")
    return bd_info()


def bd_open(name: str) -> dict:
    """Open an existing block design of the project."""
    E.mut(f"open_bd_design [get_files {tq(name + '.bd')}]", f"bd_open {name}")
    return bd_info()


def bd_add_cell(ip: str, cell_name: str, config: dict | None = None) -> dict:
    """Add an IP cell to the current block design (ip = catalog name or VLNV) and optionally configure it."""
    vlnv = _bd_vlnv(ip)
    script = f"create_bd_cell -type ip -vlnv {tq(vlnv)} {tq(cell_name)}"
    if config:
        script += f"\nset_property -dict {_cfg_list(config)} [get_bd_cells {tq(cell_name)}]"
    E.mut(script, f"bd_add_cell {cell_name}")
    pins = E.q(f"set o {{}}; foreach p [get_bd_pins -quiet -of_objects [get_bd_cells {tq(cell_name)}]] "
               f"{{lappend o [::ef::jobj pin [::ef::jstr $p] dir [::ef::jstr [::ef::gp DIR $p]] type [::ef::jstr [::ef::gp TYPE $p]]]}}; "
               f"foreach p [get_bd_intf_pins -quiet -of_objects [get_bd_cells {tq(cell_name)}]] "
               f"{{lappend o [::ef::jobj pin [::ef::jstr $p] dir [::ef::jstr [::ef::gp MODE $p]] type [::ef::jstr [::ef::gp VLNV $p]]]}}; ::ef::jarr $o", 120)
    return {"cell": cell_name, "vlnv": vlnv, "pins": pins}


def bd_add_port(name: str, direction: str, kind: str = "data", width: int = 1, freq_hz: int = 0,
                polarity: str = "") -> dict:
    """Create an external port on the block design. direction I|O|IO, kind data|clk|rst|intr, width>1 makes a bus.
    For kind='rst' set polarity ACTIVE_HIGH|ACTIVE_LOW to match what it drives (Vivado defaults to ACTIVE_LOW;
    a mismatch makes validate_bd_design fail with BD 41-238)."""
    script = f"create_bd_port -dir {tq(direction)}"
    if kind in ("clk", "rst", "intr", "ce"):
        script += f" -type {kind}"
    if width > 1:
        script += f" -from {width - 1} -to 0"
    if kind == "clk" and freq_hz:
        script += f" -freq_hz {int(freq_hz)}"
    script += f" {tq(name)}"
    if polarity:
        script += f"\nset_property CONFIG.POLARITY {tq(polarity.upper())} [get_bd_ports {tq(name)}]"
    E.mut(script, f"bd_add_port {name}")
    return {"port": name, **({"polarity": polarity.upper()} if polarity else {})}


def bd_connect(connections: list[list[str]]) -> dict:
    """Connect pins/ports/interfaces: [["/clk_wiz_0/clk_out1", "/proc_sys_reset_0/slowest_sync_clk"], ...].
    Interface pins are connected with connect_bd_intf_net automatically."""
    done = []
    for a, b in connections:
        kind = E.mut(f"::ef::bd_connect {tq(a)} {tq(b)}", "bd_connect")["result"]
        done.append(f"{a} -> {b} ({kind})")
    return {"connected": done}


def bd_make_external(pins: list[str]) -> dict:
    """Make cell pins / interface pins external ports (ports get the pin name with '_0' suffix)."""
    out = []
    for p in pins:
        script = (f"if {{[llength [get_bd_intf_pins -quiet {tq(p)}]]}} {{make_bd_intf_pins_external [get_bd_intf_pins {tq(p)}]}}"
                  f" else {{make_bd_pins_external [get_bd_pins {tq(p)}]}}")
        E.mut(script, "bd_make_external")
        out.append(p)
    return {"external": out, "ports": bd_info()["ports"]}


def bd_automation(rule: str, target: str, config: str = "") -> dict:
    """Run connection automation, e.g. rule='xilinx.com:bd_rule:clkrst', target='/proc_sys_reset_0/slowest_sync_clk',
    config='{ Clk {/clk_wiz_0/clk_out1} }' (Tcl dict as text)."""
    obj = f"[get_bd_intf_pins -quiet {tq(target)}] [get_bd_pins -quiet {tq(target)}] [get_bd_cells -quiet {tq(target)}]"
    script = f"apply_bd_automation -rule {tq(rule)}" + (f" -config {config}" if config else "") + f" {obj}"
    E.mut(script, "bd_automation", 600)
    return bd_info()


def bd_info() -> dict:
    """Current block design: cells (with VLNV), external ports and unconnected input pins."""
    return E.q("::ef::q_bd", 120)


def bd_finalize(set_as_top: bool = True) -> dict:
    """Validate + save the block design, generate output products, create the HDL wrapper, add it to the
    project and (by default) set it as top. Returns validation messages."""
    res = E.S.eval("validate_bd_design", 600, check=False)
    msgs = res.get("messages", [])
    if not res.get("ok"):
        return {"ok": False, "stage": "validate", "error": res.get("result"), "messages": msgs}
    name = E.tcl("current_bd_design", 60)
    script = (f"save_bd_design\nset f [get_files {tq(name + '.bd')}]\ngenerate_target all $f\n"
              f"set w [make_wrapper -files $f -top]\nif {{[llength [get_files -quiet $w]] == 0}} {{add_files -norecurse $w}}\nset w")
    w = E.mut(script, "bd_finalize", 1800)["result"]
    if set_as_top:
        E.mut(f"set_property top {tq(Path(w).stem)} [get_filesets sources_1]\nupdate_compile_order -fileset sources_1", "set top")
    return {"ok": True, "wrapper": w, "top": Path(w).stem if set_as_top else None, "messages": msgs[-20:]}
