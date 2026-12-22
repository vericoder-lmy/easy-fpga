"""Standalone HDL lint + simulation through xvlog/xvhdl/xelab/xsim.  MIT License.

Runs OUTSIDE the Vivado session (separate processes), so:
  * a syntax check takes ~2-5 s instead of a 1-minute synthesis,
  * a hanging testbench is killed by a wall-clock timeout without ever
    blocking the main Vivado session.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .analysis import parse_messages
from .bridge import kill_tree

VERILOG = {".v", ".vh", ".verilog"}
SV = {".sv", ".svh"}
VHDL = {".vhd", ".vhdl"}
IS_WIN = sys.platform == "win32"


def tool_env(viv: dict | None) -> dict:
    """Environment Vivado itself gives to its simulator scripts (PATH + XILINX_VIVADO)."""
    env = dict(os.environ)
    if viv:
        root = Path(viv["root"])
        env["XILINX_VIVADO"] = str(root)
        extra = [str(root / "bin"), str(root / "lib" / ("win64.o" if IS_WIN else "lnx64.o"))]
        env["PATH"] = os.pathsep.join(extra + [env.get("PATH", "")])
    return env


def _run(cmd: list[str], cwd: Path, timeout: float, env: dict | None = None) -> tuple[int, str, bool]:
    kw = {"creationflags": 0x08000000} if IS_WIN else {"start_new_session": True}
    p = subprocess.Popen(cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, env=env, **kw)
    try:
        out, _ = p.communicate(timeout=timeout)
        return p.returncode, out.decode("utf-8", "replace"), False
    except subprocess.TimeoutExpired:
        kill_tree(p.pid)
        try:
            out, _ = p.communicate(timeout=10)
        except Exception:
            out = b""
        return -1, out.decode("utf-8", "replace"), True


def classify(files) -> dict[str, list[str]]:
    g: dict[str, list[str]] = {"verilog": [], "sv": [], "vhdl": []}
    for f in files:
        ext = Path(f).suffix.lower()
        if ext in SV:
            g["sv"].append(str(f))
        elif ext in VHDL:
            g["vhdl"].append(str(f))
        elif ext in VERILOG:
            g["verilog"].append(str(f))
    return g


def _compile(viv: dict, files, cwd: Path, include_dirs=(), defines=(), timeout=180) -> dict:
    g = classify(files)
    logs, rc_all = [], 0
    common = []
    for d in include_dirs:
        common += ["-i", str(d)]
    for d in defines:
        common += ["-d", str(d)]
    # headers (.vh/.svh) are include-only, never compiled directly
    vlog = [f for f in g["verilog"] if not f.lower().endswith(".vh")]
    svs = [f for f in g["sv"] if not f.lower().endswith(".svh")]
    if vlog:
        rc, out, _ = _run([viv["xvlog"], "--relax", *common, *vlog], cwd, timeout)
        rc_all |= rc != 0
        logs.append(out)
    if svs:
        rc, out, _ = _run([viv["xvlog"], "--sv", "--relax", *common, *svs], cwd, timeout)
        rc_all |= rc != 0
        logs.append(out)
    if g["vhdl"]:
        rc, out, _ = _run([viv["xvhdl"], "--relax", *g["vhdl"]], cwd, timeout)
        rc_all |= rc != 0
        logs.append(out)
    text = "\n".join(logs)
    errors = parse_messages(text, ("ERROR",), 80)
    warnings = parse_messages(text, ("WARNING", "CRITICAL WARNING"), 80)
    return {"ok": not rc_all and not errors, "errors": errors, "warnings": warnings,
            "compiled": {k: len(v) for k, v in g.items()}, "raw_tail": text[-1500:] if rc_all and not errors else ""}


def lint(viv: dict, files, workdir: Path, include_dirs=(), defines=()) -> dict:
    workdir.mkdir(parents=True, exist_ok=True)
    t = time.time()
    r = _compile(viv, files, workdir, include_dirs, defines)
    r["seconds"] = round(time.time() - t, 1)
    return r


# ----------------------------------------------------------------- simulation
_NOISE = re.compile(r"^(INFO:|WARNING: \[|\s*\*\*|Vivado Simulator|Time resolution|source |#|"
                    r"Start of session|End of session|Running|Built simulation|Copyright|Tool Version|"
                    r"Build \d|Using|Loading|xsim |run |quit|exit|Phase|\s*$|Compiling|Waiting|Starting static|"
                    r"Completed static|Starting simulation|Pass Through|Multi-threading|Determining|Static elaboration)")
_FAIL = re.compile(r"(\bFAIL(ED|URE)?\b|\bMISMATCH\b|^(Error|Failure|Fatal)\b|Assertion .*fail|\$fatal)", re.I | re.M)
_FAIL_STRICT = re.compile(r"(\bFAIL(ED)?\b|\bMISMATCH\b|^(Error|Failure|Fatal):|\$fatal)", re.M)
_PASS = re.compile(r"\b(PASS(ED)?|ALL TESTS PASSED|TEST OK|SUCCESS)\b", re.I)


def judge(user_lines: list[str], finished: bool, timed_out: bool) -> str:
    txt = "\n".join(user_lines)
    if _FAIL_STRICT.search(txt):
        return "fail"
    if _PASS.search(txt):
        return "pass"
    if timed_out:
        return "timeout"
    return "finished-no-verdict" if finished else "unknown"


def summarize_sim_output(text: str, timed_out: bool) -> dict:
    user, finish_time = [], None
    for line in text.splitlines():
        m = re.search(r"\$finish called at time\s*:\s*([\d.]+\s*\w+)", line)
        if m:
            finish_time = m.group(1)
            continue
        m = re.search(r"\$stop called at time\s*:\s*([\d.]+\s*\w+)", line)
        if m:
            finish_time = m.group(1)
            continue
        if _NOISE.match(line):
            continue
        user.append(line.rstrip())
    finished = finish_time is not None or "exit" in text[-200:]
    verdict = judge(user, finished, timed_out)
    if len(user) > 200:
        user = user[:60] + [f"... ({len(user) - 120} lines omitted) ..."] + user[-60:]
    return {"verdict": verdict, "finish_time": finish_time, "output": user, "timed_out": timed_out}


def simulate(viv: dict, files, top: str, workdir: Path, runtime: str = "all", timeout: float = 300,
             include_dirs=(), defines=(), generics: dict | None = None, unisim: bool = False,
             timescale: str = "1ns/1ps", wave: bool = False, data_files=(), saif: bool = False) -> dict:
    if workdir.exists():
        shutil.rmtree(workdir, ignore_errors=True)
    workdir.mkdir(parents=True, exist_ok=True)
    for d in data_files:  # memory init files next to the snapshot so $readmemh("x.mem") works
        try:
            shutil.copy2(d, workdir / Path(d).name)
        except OSError:
            pass
    t0 = time.time()
    comp = _compile(viv, files, workdir, include_dirs, defines)
    if not comp["ok"]:
        return {"stage": "compile", "verdict": "compile-error", **comp, "seconds": round(time.time() - t0, 1)}
    tops = [top]
    libs = []
    if unisim:
        glbl = Path(viv["root"]) / "data" / "verilog" / "src" / "glbl.v"
        if glbl.exists():
            _run([viv["xvlog"], str(glbl)], workdir, 120)
            tops.append("glbl")
        libs = ["-L", "unisims_ver", "-L", "unimacro_ver", "-L", "secureip", "-L", "xpm"]
    gen = []
    for k, v in (generics or {}).items():
        gen += ["-generic_top", f"{k}={v}"]
    rc, out, to = _run([viv["xelab"], "--relax", "--timescale", timescale, "-debug", "typical" if wave or saif else "off",
                        *libs, *gen, *[f"work.{t}" for t in tops], "-s", f"{top}_snap"], workdir, timeout)
    if rc != 0:
        return {"stage": "elaborate", "verdict": "elaborate-error", "ok": False,
                "errors": parse_messages(out, ("ERROR",), 60) or [{"text": out[-2000:]}],
                "seconds": round(time.time() - t0, 1)}
    tcl = workdir / "run.tcl"
    lines = []
    if wave:
        lines += ["open_vcd wave.vcd", "log_vcd [get_objects -r /*]"]
    if saif:
        lines.append("catch {open_saif toggles.saif; log_saif [get_objects -r /*]}")
    lines.append("run all" if runtime in ("all", "", None) else f"run {runtime}")
    if wave:
        lines += ["close_vcd"]
    if saif:
        lines.append("catch {close_saif}")
    lines.append("quit")
    tcl.write_text("\n".join(lines) + "\n", encoding="utf-8")
    remaining = max(10.0, timeout - (time.time() - t0))
    rc, out, to = _run([viv["xsim"], f"{top}_snap", "-tclbatch", "run.tcl", "-log", "sim.log"], workdir, remaining)
    res = summarize_sim_output(out, to)
    res.update(stage="simulate", ok=res["verdict"] == "pass", exit_code=rc, workdir=str(workdir),
               seconds=round(time.time() - t0, 1), compile_warnings=comp["warnings"][:20])
    if wave and (workdir / "wave.vcd").exists():
        res["vcd"] = str(workdir / "wave.vcd")
    if saif and (workdir / "toggles.saif").exists():
        res["saif"] = str(workdir / "toggles.saif")
    return res


def run_generated_scripts(sim_dir: Path, timeout: float = 600, viv: dict | None = None) -> dict:
    """Run Vivado-generated compile/elaborate/simulate scripts (project-mode sim incl. IP)."""
    ext = ".bat" if IS_WIN else ".sh"
    env = tool_env(viv)
    t0 = time.time()
    for n in ("compile.log", "elaborate.log", "simulate.log"):
        try:
            (sim_dir / n).unlink()
        except OSError:
            pass
    for step in ("compile", "elaborate"):
        script = sim_dir / f"{step}{ext}"
        if not script.exists():
            return {"stage": step, "verdict": "error", "ok": False, "errors": [{"text": f"{script} not generated"}]}
        cmd = ["cmd", "/c", str(script)] if IS_WIN else ["bash", str(script)]
        rc, out, to = _run(cmd, sim_dir, max(10.0, timeout - (time.time() - t0)), env)
        log = sim_dir / f"{step}.log"
        text = (log.read_text(errors="replace") if log.exists() else "") + "\n" + out
        if rc != 0 or to:
            return {"stage": step, "verdict": "timeout" if to else f"{step}-error", "ok": False,
                    "errors": parse_messages(text, ("ERROR",), 60) or [{"text": text.strip()[-2000:]}],
                    "seconds": round(time.time() - t0, 1)}
    script = sim_dir / f"simulate{ext}"
    cmd = ["cmd", "/c", str(script)] if IS_WIN else ["bash", str(script)]
    rc, out, to = _run(cmd, sim_dir, max(10.0, timeout - (time.time() - t0)), env)
    log = sim_dir / "simulate.log"
    text = log.read_text(errors="replace") if log.exists() else out
    res = summarize_sim_output(text, to)
    res.update(stage="simulate", ok=res["verdict"] == "pass", exit_code=rc, workdir=str(sim_dir),
               seconds=round(time.time() - t0, 1))
    return res
