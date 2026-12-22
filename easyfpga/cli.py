"""easy-fpga command line.  MIT License."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import __version__, locator
from .bridge import TCL_DIR

IS_WIN = sys.platform == "win32"
HOOK_BEGIN = "# >>> easy-fpga gui-hook >>>"
HOOK_END = "# <<< easy-fpga gui-hook <<<"


def _server_cmd() -> list[str]:
    return [sys.executable, "-m", "easyfpga", "serve"]


def _vivado_init() -> Path:
    if IS_WIN:
        return Path(os.environ["APPDATA"]) / "Xilinx" / "Vivado" / "Vivado_init.tcl"
    return Path.home() / ".Xilinx" / "Vivado" / "Vivado_init.tcl"


# ---------------------------------------------------------------- commands
def cmd_doctor(a) -> int:
    ok = True
    print(f"easy-fpga {__version__}  python {sys.version.split()[0]}  ({sys.executable})")
    try:
        import mcp  # noqa
        from importlib.metadata import version
        print(f"[ok] mcp {version('mcp')}")
    except Exception as e:
        ok = False
        print(f"[!!] mcp package missing: {e}  -> pip install mcp")
    from . import sysmem
    mem = sysmem.memory()
    if mem:
        low = mem["free_mb"] < sysmem.PER_JOB_MB + sysmem.RESERVE_MB
        print(f"[{'!!' if low else 'ok'}] memory: {mem['free_mb'] / 1024:.1f} of {mem['total_mb'] / 1024:.1f} GB can still be allocated"
              + (f" - Vivado processes may crash. Largest: {', '.join(sysmem.top_consumers())}" if low else ""))
    c = locator.candidates()
    if c:
        print("[ok] Vivado installations:")
        for r in c:
            print(f"     {locator.describe(r)['version']:8s} {r}")
    else:
        ok = False
        print("[!!] no Vivado found -> easy-fpga config --vivado <install root>")
    try:
        from . import arm
        print(f"[ok] Vitis (programs for the ARM of Zynq-7000): {arm.vitis(locator.find()['root'])['root']}")
    except Exception:
        print("[--] Vitis not found (optional, only for ARM programs)")
    init = _vivado_init()
    hooked = init.exists() and HOOK_BEGIN in init.read_text(errors="ignore")
    print(f"[{'ok' if hooked else '--'}] GUI hook {'installed' if hooked else 'not installed (optional: easy-fpga gui-hook install)'}")
    if a.live and c:
        from .bridge import Session
        s = Session()
        try:
            st = s.connect("managed")
            print(f"[ok] managed Vivado {st['vivado']} started, Tcl {st['tcl']}, bridge lib {st['lib_version']}")
            print(f"     echo test: {s.tcl('expr {6*7}')}")
        except Exception as e:
            ok = False
            print(f"[!!] could not start Vivado: {e}")
        finally:
            s.stop()
    return 0 if ok else 1


def cmd_install_mcp(a) -> int:
    cmd = _server_cmd()
    client = a.client
    if client == "claude":
        exe = shutil.which("claude")
        if not exe:
            print("claude CLI not found on PATH. Manual: claude mcp add easy-fpga -- " + " ".join(cmd))
            return 1
        subprocess.run([exe, "mcp", "remove", "easy-fpga", "--scope", a.scope], capture_output=True)
        r = subprocess.run([exe, "mcp", "add", "easy-fpga", "--scope", a.scope, "--", *cmd])
        return r.returncode
    if client in ("cursor", "claude-desktop", "antigravity"):
        if client == "antigravity":
            spots = [Path.home() / ".gemini" / x / "mcp_config.json" for x in ("antigravity", "config")]
            f = next((x for x in spots if x.exists()), spots[0])
        elif client == "cursor":
            f = Path.home() / ".cursor" / "mcp.json"
        else:
            f = (Path(os.environ["APPDATA"]) / "Claude" / "claude_desktop_config.json") if IS_WIN else \
                Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        cfg = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        cfg.setdefault("mcpServers", {})["easy-fpga"] = {"command": cmd[0], "args": cmd[1:]}
        f.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        print(f"registered in {f}")
        return 0
    if client == "codex":
        f = Path.home() / ".codex" / "config.toml"
        f.parent.mkdir(parents=True, exist_ok=True)
        txt = f.read_text(encoding="utf-8") if f.exists() else ""
        if "[mcp_servers.easy-fpga]" not in txt:
            args = ", ".join(json.dumps(x) for x in cmd[1:])
            txt += f'\n[mcp_servers.easy-fpga]\ncommand = {json.dumps(cmd[0])}\nargs = [{args}]\nstartup_timeout_sec = 60\ntool_timeout_sec = 7200\n'
            f.write_text(txt, encoding="utf-8")
        print(f"registered in {f}")
        return 0
    print("unknown client")
    return 1


def cmd_gui_hook(a) -> int:
    init = _vivado_init()
    txt = init.read_text(encoding="utf-8", errors="ignore") if init.exists() else ""
    if HOOK_BEGIN in txt:
        s, e = txt.index(HOOK_BEGIN), txt.index(HOOK_END) + len(HOOK_END)
        txt = (txt[:s] + txt[e:]).strip("\n") + ("\n" if txt.strip() else "")
    if a.action == "status":
        print("installed" if HOOK_BEGIN in (init.read_text(errors='ignore') if init.exists() else "") else "not installed",
              init)
        return 0
    if a.action == "install":
        hook = str(TCL_DIR / "ef_gui_hook.tcl").replace("\\", "/")
        txt += f"\n{HOOK_BEGIN}\ncatch {{source {{{hook}}}}}\n{HOOK_END}\n"
    init.parent.mkdir(parents=True, exist_ok=True)
    init.write_text(txt, encoding="utf-8")
    print(f"{a.action}ed: {init}")
    if a.action == "install":
        print("Every Vivado GUI you open now starts the easy-fpga bridge (Tcl console shows 'easy-fpga: bridge listening').")
    return 0


def cmd_skill(a) -> int:
    src = Path(__file__).resolve().parent.parent / "skills" / "easy-fpga"
    dst = Path(a.dest) if a.dest else Path.home() / ".claude" / "skills" / "easy-fpga"
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    print(f"skill installed to {dst}")
    return 0


def cmd_config(a) -> int:
    cfg = locator.load_config()
    if a.vivado:
        root = locator._root_from_any(a.vivado)
        if not root:
            print(f"not a Vivado install: {a.vivado}")
            return 1
        cfg["vivado"] = str(root)
        locator.save_config(cfg)
    print(json.dumps(cfg, indent=2))
    return 0


def cmd_tcl(a) -> int:
    from .bridge import Session
    s = Session()
    s.connect(a.mode)
    r = s.eval(a.script, check=False)
    print(r.get("result"))
    for m in r.get("messages", []):
        print(m)
    if s.mode == "managed":
        s.stop()
    return 0 if r.get("ok") else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="easy-fpga", description="Open-source AI-native FPGA toolkit for Vivado")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("serve", help="run the MCP server on stdio (default)")
    d = sub.add_parser("doctor", help="check the installation")
    d.add_argument("--live", action="store_true", help="also start Vivado once")
    m = sub.add_parser("install-mcp", help="register the MCP server in an AI client")
    m.add_argument("--client", default="claude", choices=["claude", "cursor", "codex", "claude-desktop", "antigravity"])
    m.add_argument("--scope", default="user", choices=["user", "project", "local"])
    g = sub.add_parser("gui-hook", help="auto-start the bridge in every Vivado GUI")
    g.add_argument("action", choices=["install", "uninstall", "status"])
    s = sub.add_parser("install-skill", help="install the Claude Code skill")
    s.add_argument("--dest", default="")
    c = sub.add_parser("config", help="show / set configuration")
    c.add_argument("--vivado", default="")
    t = sub.add_parser("tcl", help="evaluate Tcl in Vivado (debug)")
    t.add_argument("script")
    t.add_argument("--mode", default="auto")
    a = ap.parse_args(argv)
    if a.cmd in (None, "serve"):
        from .server import run
        run()
        return 0
    return {"doctor": cmd_doctor, "install-mcp": cmd_install_mcp, "gui-hook": cmd_gui_hook,
            "install-skill": cmd_skill, "config": cmd_config, "tcl": cmd_tcl}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
