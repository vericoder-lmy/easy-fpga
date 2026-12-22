"""Session, project, file management, lint/elaboration, snapshots.  MIT License."""
from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

from .. import arm, hdl
from ..analysis import failure_lines, parse_messages
from .core import E, ToolError, TclError, now, tlist, tpath, tq, locator

HDL_EXT = {".v", ".sv", ".vhd", ".vhdl", ".vh", ".svh"}
DATA_EXT = {".mem", ".coe", ".hex", ".dat", ".mif", ".txt"}


def _norm(p) -> str:
    return str(Path(p).resolve()).replace("\\", "/").lower()


# ===================================================================== session
def vivado_status() -> dict:
    """Show the Vivado connection (mode gui/managed, version, open project), available GUI sessions
    and detected Vivado installations. Call this first in a new conversation."""
    st = E.S.status()
    st["gui_sessions_available"] = [{"pid": i["pid"], "vivado": i.get("vivado"), "port": i["port"]}
                                    for i in E.S.discover()]
    st["installations"] = [str(c) for c in locator.candidates()]
    if st.get("connected"):
        try:
            p = E.project()
            st["project"] = {k: p.get(k) for k in ("open", "name", "directory", "part", "current_design")}
            st["runs"] = [{"name": r["NAME"], "status": r["STATUS"]} for r in p.get("runs", [])]
        except Exception as e:  # noqa
            st["project_error"] = str(e)
    return st


def vivado_connect(mode: str = "auto") -> dict:
    """Connect to Vivado. mode='gui' attaches to a Vivado GUI you opened (bridge started by the gui-hook),
    'managed' launches a headless Vivado supervised by easy-fpga, 'auto' prefers a GUI session."""
    if mode not in ("auto", "gui", "managed"):
        raise ToolError("mode must be auto, gui or managed")
    return E.S.connect(mode)


def vivado_restart() -> dict:
    """Kill and restart the managed Vivado session (use when Vivado hangs). The last project is re-opened."""
    return E.S.restart()


def run_tcl(script: str, timeout_s: int = 600) -> dict:
    """Execute arbitrary Tcl in Vivado (full power - nothing is locked). Returns result, new ERROR/CRITICAL
    WARNING counts and the Vivado messages produced by the command. The script is recorded in the project
    journal. Prefer the structured tools when one exists; use this for anything they don't cover."""
    res = E.S.eval(script, timeout_s, check=False)
    if res.get("ok"):
        E.journal(script, "run_tcl")
    out = {k: res.get(k) for k in ("ok", "result", "ms", "new_errors", "new_critical", "new_warnings")}
    if len(out["result"] or "") > 20000:
        out["result"] = out["result"][:20000] + f"\n... truncated ({len(res['result'])} chars)"
    out["messages"] = res.get("messages", [])
    if not res.get("ok"):
        out["error"] = res.get("errorinfo") or res.get("result")
    return out


# ===================================================================== project
def part_search(keyword: str, limit: int = 30) -> dict:
    """Search installed FPGA parts (e.g. 'xc7a35t', 'xc7z020', 'xcku040'). Returns part names with
    LUT/FF/BRAM/DSP/IO counts and speed grade so you can pick the right -part for project_create."""
    script = (f"set o {{}}; set n 0; foreach p [get_parts -quiet {tq('*' + keyword.strip('*') + '*')}] {{"
              f" lappend o [::ef::jobj part [::ef::jstr $p] family [::ef::jstr [::ef::gp FAMILY $p]]"
              f" luts [::ef::jnum [::ef::gp LUT_ELEMENTS $p]] ffs [::ef::jnum [::ef::gp FLIPFLOPS $p]]"
              f" bram [::ef::jnum [::ef::gp BLOCK_RAMS $p]] dsp [::ef::jnum [::ef::gp DSP $p]]"
              f" io [::ef::jnum [::ef::gp IO_PIN_COUNT $p]] speed [::ef::jstr [::ef::gp SPEED $p]]"
              f" package [::ef::jstr [::ef::gp PACKAGE $p]]];"
              f" if {{[incr n] >= {int(limit)}}} break }}; ::ef::jarr $o")
    return {"parts": E.q(script, 120)}


def project_create(name: str, directory: str, part: str = "", language: str = "Verilog",
                   board_part: str = "", overwrite: bool = False, board: str = "") -> dict:
    """Create a new Vivado RTL project. directory = folder that will contain <name>.xpr.
    part e.g. 'xc7a35tcsg324-1'. language Verilog|VHDL. Creates src/, sim/, constrs/ sub-folders.
    board: name of an easy-fpga board profile (board_list) - it supplies the part; then use board_apply for the pins."""
    if board:
        from .board import _load
        b = _load(board)
        if part and part.lower() != b["part"].lower():
            raise ToolError(f"part {part} does not match board {b['name']} ({b['part']})")
        part = b["part"]
    if not part:
        raise ToolError("give part=... (see part_search) or board=... (see board_list)")
    d = Path(directory)
    if (d / f"{name}.xpr").exists() and not overwrite:
        raise ToolError(f"{d / (name + '.xpr')} already exists. Use project_open, or overwrite=True to replace it.")
    E.S.connect()
    E.tcl("catch {close_project}", 120)
    for sub in ("src", "sim", "constrs"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    script = f"create_project {'-force ' if overwrite else ''}{tq(name)} {tpath(d)} -part {tq(part)}"
    E.S.eval(script, 600)
    extra = f"set_property target_language {tq(language)} [current_project]\n" \
            f"set_property simulator_language Mixed [current_project]\n"
    if board_part:
        extra += f"set_property board_part {tq(board_part)} [current_project]\n"
    E.S.eval(extra, 120)
    E.journal(script + "\n" + extra, f"project_create {name}")
    p = E.project()
    return {"created": str(d / f"{name}.xpr"), "part": p.get("part"), "folders": ["src", "sim", "constrs"]}


def project_open(path: str) -> dict:
    """Open an existing .xpr project (closes the current one)."""
    p = Path(path)
    if p.is_dir():
        xprs = list(p.glob("*.xpr"))
        if not xprs:
            raise ToolError(f"No .xpr in {p}")
        p = xprs[0]
    if not p.exists():
        raise ToolError(f"{p} not found")
    E.S.connect()
    E.tcl("catch {close_project}", 120)
    E.tcl(f"open_project {tpath(p)}", 900)
    return project_info()


def project_close() -> dict:
    """Close the current project."""
    E.tcl("catch {close_project}", 120)
    E._proj_cache = None
    return {"closed": True}


def project_info() -> dict:
    """Full project state: part, filesets with files and tops, IPs (locked/upgrade), block designs,
    runs with status and timing stats (WNS/TNS...) and the currently open design."""
    p = E.project()
    if p.get("open"):
        for r in p.get("runs", []):
            st = r.pop("STATS", {})
            keep = {k.replace("STATS.", ""): v for k, v in st.items()
                    if k in ("STATS.WNS", "STATS.TNS", "STATS.WHS", "STATS.THS", "STATS.TPWS")}
            if keep:
                r["timing"] = keep
            for k in ("IS_IMPLEMENTATION", "IS_SYNTHESIS", "FLOW", "PART"):
                r.pop(k, None)
    return p


# ===================================================================== files
def _resolve(path: str) -> Path:
    p = Path(path)
    if not p.is_absolute():
        p = E.proj_dir() / p
    return p


def _fileset_for(p: Path, fileset: str) -> str:
    if fileset and fileset != "auto":
        return {"sim": "sim_1", "src": "sources_1", "xdc": "constrs_1", "constrs": "constrs_1"}.get(fileset, fileset)
    ext = p.suffix.lower()
    if ext == ".xdc":
        return "constrs_1"
    stem = p.stem.lower()
    if stem.startswith("tb_") or stem == "tb" or stem.endswith(("_tb", "_test")) or p.parent.name.lower() == "sim":
        return "sim_1"
    return "sources_1"


def _add_to_project(paths: list[Path], fileset: str) -> list[str]:
    p = E.project()
    existing = set()
    for fs in p.get("filesets", []):
        existing |= {_norm(f["path"]) for f in fs["files"]}
    added = []
    groups: dict[str, list[Path]] = {}
    for path in paths:
        if _norm(path) in existing:
            continue
        groups.setdefault(_fileset_for(path, fileset), []).append(path)
    for fs, files in groups.items():
        script = f"add_files -norecurse -fileset {tq(fs)} {tlist([str(f).replace(chr(92), '/') for f in files])}"
        E.mut(script, f"add files to {fs}")
        if fs == "constrs_1":
            E.tcl(f"set_property target_constrs_file {tpath(files[-1])} [current_fileset -constrset]", 60)
        added += [f"{f} -> {fs}" for f in files]
    return added


def file_write(path: str, content: str, fileset: str = "auto", add_to_project: bool = True,
               lint: bool = True) -> dict:
    """Write an HDL/XDC/memory file and (by default) add it to the project and syntax-check it within
    seconds using xvlog/xvhdl - no synthesis needed. Relative paths are relative to the project directory
    (use src/, sim/, constrs/). fileset: auto|sources_1|sim_1|constrs_1 (auto: tb_*/*_tb -> sim_1, .xdc -> constrs_1)."""
    p = _resolve(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    existed = p.exists()
    p.write_text(content, encoding="utf-8", newline="\n")
    out = {"path": str(p), "bytes": len(content.encode()), "overwritten": existed}
    if add_to_project and p.suffix.lower() not in arm.SW_EXT:  # C programs belong to ps_app_build, not to Vivado
        try:
            out["added"] = _add_to_project([p], fileset)
        except ToolError as e:
            out["added_error"] = str(e)
    if lint and p.suffix.lower() in HDL_EXT - {".vh", ".svh"}:
        r = hdl.lint(E.viv, [str(p)], _lint_dir())
        if not r["ok"] and any("package" in e["text"].lower() or "not declared" in e["text"].lower()
                               for e in r["errors"]):
            r = _lint_project()  # needs other compilation units
        out["lint"] = r
    return out


def file_read(path: str, start_line: int = 1, max_lines: int = 400) -> dict:
    """Read a text file (HDL, XDC, reports, logs) with line numbers."""
    p = _resolve(path)
    if not p.exists():
        raise ToolError(f"{p} not found")
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    s = max(1, start_line)
    seg = lines[s - 1:s - 1 + max_lines]
    return {"path": str(p), "total_lines": len(lines),
            "text": "\n".join(f"{i:5d}| {l}" for i, l in enumerate(seg, s))}


def files_add(paths: list[str], fileset: str = "auto") -> dict:
    """Add existing files (HDL, XDC, .xci, .bd, .mem ...) to the project. Directories are scanned for sources."""
    files: list[Path] = []
    for x in paths:
        p = _resolve(x)
        if p.is_dir():
            files += [f for f in p.rglob("*") if f.suffix.lower() in HDL_EXT | {".xdc", ".xci", ".bd"} | DATA_EXT]
        elif p.exists():
            files.append(p)
        else:
            raise ToolError(f"{p} not found")
    return {"added": _add_to_project(files, fileset)}


def files_remove(paths: list[str], delete_from_disk: bool = False) -> dict:
    """Remove files from the project (optionally delete them from disk)."""
    done = []
    for x in paths:
        p = _resolve(x)
        E.mut(f"remove_files {tpath(p)}", "remove file")
        if delete_from_disk and p.exists():
            p.unlink()
        done.append(str(p))
    return {"removed": done, "deleted_from_disk": delete_from_disk}


def files_move(moves: dict) -> dict:
    """Move or rename project files in one step: {"src/uart_rx.v": "src/ulbus/uart_rx.v", "src/a.v": "src/cgu/"}. The
    file is moved on disk and stays in its fileset with its properties (library, file type, used_in); the top module is
    kept. Files that are not part of the project are only moved on disk. Nothing happens if any entry is invalid."""
    p = E.require_project()
    where = {_norm(f["path"]): fs["name"] for fs in p["filesets"] for f in fs["files"]}
    plan, targets = [], set()
    for old, new in moves.items():
        a, b = _resolve(old), _resolve(new)
        if str(new).endswith(("/", "\\")) or b.is_dir():
            b = b / a.name
        if not a.is_file():
            raise ToolError(f"nothing was moved: {a} is not a file")
        if b.exists() or _norm(b) in targets:
            raise ToolError(f"nothing was moved: {b} already exists")
        targets.add(_norm(b))
        plan.append((a, b, where.get(_norm(a))))
    for a, b, fs in plan:
        b.parent.mkdir(parents=True, exist_ok=True)
        if not fs:
            shutil.move(str(a), str(b))
            continue
        E.mut(f"set ef_f [get_files -of_objects [get_filesets {tq(fs)}] {tpath(a)}]\nset ef_p {{}}\n"
              "foreach k {FILE_TYPE LIBRARY USED_IN IS_GLOBAL_INCLUDE IS_ENABLED PROCESSING_ORDER} "
              "{catch {lappend ef_p $k [get_property $k $ef_f]}}\n"
              f"remove_files -fileset {tq(fs)} {tpath(a)}\nfile rename {tpath(a)} {tpath(b)}\n"
              f"add_files -norecurse -fileset {tq(fs)} {tpath(b)}\n"
              f"foreach {{k v}} $ef_p {{if {{$v ne {{}}}} {{catch {{set_property $k $v [get_files {tpath(b)}]}}}}}}", "move file")
    for fs in p["filesets"]:
        if fs.get("top") and any(x[2] == fs["name"] for x in plan):
            E.mut(f"set_property top {tq(fs['top'])} [get_filesets {tq(fs['name'])}]", "keep top")
    return {"moved": {str(a): str(b) for a, b, _ in plan}, "in_project": sum(1 for x in plan if x[2])}


def project_export(file: str = "rebuild.tcl") -> dict:
    """Write one Tcl script that re-creates this Vivado project (files, filesets, runs, strategies, IP, block designs)
    from the source folders - commit src/, sim/, constrs/ and this script instead of the .xpr and run directories."""
    p = E.require_project()
    dst = _resolve(file)
    E.tcl(f"write_project_tcl -force -use_bd_files -paths_relative_to {tpath(p['directory'])} {tpath(dst)}", 300)
    return {"file": str(dst), "rebuild": f"vivado -mode batch -source \"{dst}\" -tclargs --origin_dir \"{p['directory']}\"",
            "note": "creates ./<project name>/ below the current directory"}


def files_list(fileset: str = "") -> dict:
    """List project files per fileset with their type, plus the top module of each fileset."""
    p = E.require_project()
    fss = [fs for fs in p["filesets"] if not fileset or fs["name"] == fileset]
    return {"filesets": fss}


def set_top(top: str, fileset: str = "sources_1") -> dict:
    """Set the top module of a fileset (sources_1 for synthesis, sim_1 for the testbench)."""
    E.mut(f"set_property top {tq(top)} [get_filesets {tq(fileset)}]\nupdate_compile_order -fileset {tq(fileset)}",
          f"set_top {top}")
    return {"fileset": fileset, "top": top}


# ===================================================================== lint / elaborate
def _lint_dir() -> Path:
    try:
        return E.ef_dir() / "lint"
    except ToolError:
        return locator.ef_home() / "lint"


def _user_hdl(script: str) -> list[str]:
    files = E.tcl(script, 120).split()
    out = []
    for f in files:
        lf = f.lower()
        if Path(f).suffix.lower() not in HDL_EXT:
            continue
        if "/ip/" in lf or ".gen/" in lf or "/bd/" in lf or lf.endswith("_stub.v"):
            continue
        out.append(f)
    return out


def _lint_project() -> dict:
    E.require_project()
    srcs = _user_hdl("get_files -quiet -compile_order sources -used_in synthesis")
    sims = _user_hdl("get_files -quiet -compile_order sources -used_in simulation -of_objects [get_filesets sim_1]")
    allf = list(dict.fromkeys(srcs + sims))
    if not allf:
        return {"ok": True, "errors": [], "warnings": [], "note": "no user HDL files in project"}
    r = hdl.lint(E.viv, allf, _lint_dir())
    r["files"] = len(allf)
    return r


def hdl_lint(files: list[str] | None = None, elaborate: bool = False) -> dict:
    """Fast syntax/semantic check. files=None checks all project HDL (synthesis + simulation sources) with
    xvlog/xvhdl in a few seconds. elaborate=True additionally elaborates the RTL in Vivado (synth_design -rtl)
    which finds unresolved modules, width/port mismatches, multi-driven nets and returns the top-level ports."""
    if files:
        r = hdl.lint(E.viv, [str(_resolve(f)) for f in files], _lint_dir())
    else:
        r = _lint_project()
    if elaborate:
        r["elaboration"] = elaborate_design()
        r["ok"] = r["ok"] and r["elaboration"]["ok"]
    return r


def _ensure_ip_runs(timeout_s: int = 1800) -> list[dict]:
    """IP cores synthesized out-of-context are black boxes for RTL elaboration only once their OOC run
    produced a stub, so make sure those runs are done (they are needed for synthesis anyway)."""
    names = E.tcl("get_runs -quiet -filter {IS_SYNTHESIS && NAME != synth_1}", 60).split()
    if not names:
        return []
    runs = E.q(f"::ef::q_runs {tlist(names)}", 120)
    todo = [r for r in runs if not E.run_done_ok(r) or r.get("NEEDS_REFRESH") == "1"]
    if not todo:
        return []
    script = "".join(f"catch {{reset_run {r['NAME']}}}\n" for r in todo if not r["STATUS"].startswith("Not started"))
    script += E.threads(len(todo)) + f"launch_runs {' '.join(r['NAME'] for r in todo)} -jobs {E.jobs()}"
    E.mut(script, "IP out-of-context synthesis", 600)
    from .flow import _wait
    runs, _ = _wait([r["NAME"] for r in todo], {}, timeout_s)
    bad = [r for r in runs if not E.run_done_ok(r)]
    if bad:
        from .flow import _run_errors
        raise ToolError("IP out-of-context synthesis failed: " + "; ".join(
            f"{r['NAME']}: {r['STATUS']} {[m['text'] for m in _run_errors(r, 5)]}" for r in bad))
    return [{"run": r["NAME"], "status": r["STATUS"]} for r in runs]


def elaborate_design() -> dict:
    """Elaborate the RTL (no synthesis) and return errors/critical warnings, top-level ports and the module
    hierarchy. Takes ~10-40 s. Use before writing constraints to get the exact port names."""
    E.require_project()
    t0 = time.time()
    ip_runs = _ensure_ip_runs()
    E.tcl("foreach d [get_designs -quiet rtl] {catch {current_design $d; close_design}}", 120)
    retried = False
    while True:
        res = E.S.eval("synth_design -rtl -rtl_skip_mlo -name rtl", 1200, check=False)
        msgs = "\n".join(res.get("messages", []))
        # Windows sometimes refuses a file of the Vivado installation for a moment (seen right after a reboot): try once more
        if res.get("ok") or retried or not re.search(r'couldn\'t (read|open) (file )?"', msgs):
            break
        retried = True
        time.sleep(2)
    out = {"ok": bool(res.get("ok")), "seconds": round(time.time() - t0, 1),
           **({"ip_ooc_runs": ip_runs} if ip_runs else {}),
           "errors": parse_messages(msgs, ("ERROR",)), "critical_warnings": parse_messages(msgs, ("CRITICAL WARNING",)),
           "warnings": parse_messages(msgs, ("WARNING",), 40)}
    if not res.get("ok"):
        out["tcl_error"] = res.get("result")
        if not out["errors"]:
            out["log"] = failure_lines(msgs)
        return out
    if retried:
        out["note"] = "the first attempt could not read a file of the Vivado installation; the second one succeeded"
    out["ports"] = E.q("::ef::q_ports", 120)
    out["hierarchy"] = E.q(
        "set o {}; foreach c [lrange [get_cells -quiet -hierarchical -filter {IS_PRIMITIVE==0}] 0 79] {"
        " lappend o [::ef::jobj inst [::ef::jstr $c] module [::ef::jstr [::ef::gp REF_NAME $c]]]}; ::ef::jarr $o", 120)
    out["top"] = E.tcl("get_property TOP [current_fileset]", 60)
    E.tcl("catch {close_design}", 120)
    return out


# ===================================================================== snapshots
def snapshot_create(label: str = "") -> dict:
    """Save a copy of all user sources (HDL, XDC, IP .xci, .bd, memory files) before a risky change.
    Restore with snapshot_restore. Lets the AI try timing fixes safely."""
    p = E.require_project()
    files = []
    for fs in p["filesets"]:
        files += [f["path"] for f in fs["files"]]
    files = [f for f in dict.fromkeys(files) if Path(f).exists()]
    sid = time.strftime("%Y%m%d-%H%M%S") + (f"-{''.join(c for c in label if c.isalnum() or c in '-_')[:30]}" if label else "")
    root = E.ef_dir() / "snapshots" / sid
    manifest = []
    for i, f in enumerate(files):
        dst = root / f"{i:04d}_{Path(f).name}"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dst)
        manifest.append({"src": f, "copy": str(dst)})
    (root / "manifest.json").write_text(json.dumps({"label": label, "time": now(), "files": manifest}, indent=1),
                                        encoding="utf-8")
    return {"snapshot": sid, "files": len(manifest)}


def snapshot_list() -> dict:
    """List saved source snapshots."""
    root = E.ef_dir() / "snapshots"
    out = []
    for d in sorted(root.glob("*")) if root.exists() else []:
        try:
            m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
            out.append({"snapshot": d.name, "label": m.get("label"), "time": m.get("time"), "files": len(m["files"])})
        except Exception:
            pass
    return {"snapshots": out}


def snapshot_restore(snapshot: str) -> dict:
    """Restore all files of a snapshot (overwrites current versions). Runs become out-of-date."""
    d = E.ef_dir() / "snapshots" / snapshot
    if not (d / "manifest.json").exists():
        raise ToolError(f"snapshot {snapshot} not found")
    m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    for f in m["files"]:
        Path(f["src"]).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f["copy"], f["src"])
    return {"restored": len(m["files"]), "snapshot": snapshot}
