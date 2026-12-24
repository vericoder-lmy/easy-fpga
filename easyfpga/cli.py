"""easy-fpga command line.  MIT License."""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from . import __version__, clients, guihook, locator
from .bridge import TCL_DIR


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
    hooked = guihook.block()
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
    try:
        print("registered in " + clients.register(a.client, scope=a.scope))
        return 0
    except clients.ClientError as e:
        print(e)
        return 1


def cmd_gui_hook(a) -> int:
    f = guihook.init_file()
    if a.action == "status":
        print("installed" if guihook.block() else "not installed", f)
    elif a.action == "uninstall":
        print(f"uninstalled: {f}" if guihook.remove() else f"was not installed: {f}")
    else:
        print(f"installed: {guihook.install(TCL_DIR)}")
        print("Every Vivado GUI you open now starts the easy-fpga bridge (Tcl console shows 'easy-fpga: bridge listening').")
    return 0


def cmd_skill(a) -> int:
    src = Path(__file__).resolve().parent.parent / "skills" / "easy-fpga"
    dst = Path(a.dest) if a.dest else Path.home() / ".claude" / "skills" / "easy-fpga"
    if not src.exists():
        print(f"{src} not found: install from the git repository (pip install -e .) or with the Windows installer")
        return 1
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
    if a.python:
        if not Path(a.python).is_file():
            print(f"not a file: {a.python}")
            return 1
        cfg["python"] = a.python
    if a.vivado or a.python:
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
    m.add_argument("--client", default="claude", choices=list(clients.CLIENTS))
    m.add_argument("--scope", default="user", choices=["user", "project", "local"])
    g = sub.add_parser("gui-hook", help="auto-start the bridge in every Vivado GUI")
    g.add_argument("action", choices=["install", "uninstall", "status"])
    s = sub.add_parser("install-skill", help="install the Claude Code skill")
    s.add_argument("--dest", default="")
    c = sub.add_parser("config", help="show / set configuration")
    c.add_argument("--vivado", default="")
    c.add_argument("--python", default="", help="Python for the test scripts of your projects (hw_verify script=...)")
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
