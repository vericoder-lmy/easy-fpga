"""Synthesis / implementation / bitstream runs, strategy exploration.  MIT License."""
from __future__ import annotations

import re
import time
from pathlib import Path

from .. import sysmem
from ..analysis import failure_lines, parse_messages
from .core import E, IMPL_STEPS, ToolError, tlist, tq

POLL_S = 3.0


def _terminal(run: dict, target: str | None, started: float) -> bool:
    st = run.get("STATUS", "")
    if "ERROR" in st.upper() or "Cancelled" in st or "cancelled" in st:
        return True
    m = re.match(r"(\w+) Complete[!,]", st)  # also "route_design Complete, Failed Timing!"
    if m:
        if target and target in IMPL_STEPS and m.group(1) in IMPL_STEPS:
            return IMPL_STEPS.index(m.group(1)) >= IMPL_STEPS.index(target)
        return True
    if st.startswith("Not started") and time.time() - started > 45:
        return True
    return False


def _wait(names: list[str], targets: dict, timeout_s: float) -> tuple[list[dict], bool]:
    t0, n = time.time(), 0
    low: int | None = None                      # least free memory seen
    crashes: dict = {x: set() for x in names}   # collected while running: Vivado deletes .Xil when it exits
    stopped: set = set()
    while True:
        runs = E.q(f"::ef::q_runs {tlist(names)}", 120)
        pending = [r for r in runs if not _terminal(r, targets.get(r["NAME"]), t0)]
        free = sysmem.memory().get("free_mb")
        if free is not None:
            low = free if low is None else min(low, free)
        late = time.time() - t0 > timeout_s
        if n % 5 == 0 or not pending or late:
            for r in runs:
                if r.get("DIRECTORY"):
                    crashes[r["NAME"]].update(sysmem.crash_files(r["DIRECTORY"], t0 - 5))
            for r in pending:
                if r["NAME"] not in stopped and sysmem.hung(r["DIRECTORY"], crashes[r["NAME"]], time.time()):
                    stopped.add(r["NAME"])
                    sysmem.stop_steps(r["DIRECTORY"])
        if not pending or late:
            for r in runs:
                r["_watch"] = {"min_free_mb": low, "crashes": sorted(crashes[r["NAME"]]), "stopped": r["NAME"] in stopped}
            return runs, not pending
        n += 1
        time.sleep(POLL_S)


def _diagnosis(run: dict) -> dict:
    """{'diagnosis': ...} when a run failed because a Vivado process crashed, not because of the design."""
    w = run.get("_watch", {})
    log = Path(run.get("DIRECTORY", "")) / "runme.log"
    x = sysmem.explain(log.read_text(errors="replace") if log.is_file() else "", w.get("crashes", []), w.get("min_free_mb"))
    if not x:
        return {}
    if w.get("stopped"):
        x["stopped"] = "the run was waiting for the crashed process and has been stopped"
    if x.get("min_free_memory_mb", sysmem.LOW_MB) < sysmem.LOW_MB:
        x["largest_processes"] = sysmem.top_consumers()
    return {"diagnosis": x}


def _room(need_mb: int, least_mb: int = sysmem.MIN_MB, what: str = "starting Vivado") -> dict:
    """Memory check before Vivado processes are started. Refuses below least_mb: it would endanger the whole machine."""
    free = sysmem.memory().get("free_mb")
    if free is None or free >= need_mb + sysmem.RESERVE_MB:
        return {}
    big = sysmem.top_consumers()
    if free < least_mb:
        raise ToolError(f"only {free} MB of memory can still be allocated, {what} needs about {least_mb} MB: it would crash and "
                        f"possibly take other programs down. Largest processes: {big}. Close some of them, then retry.")
    return {"memory_warning": f"{free} MB of memory left, about {need_mb + sysmem.RESERVE_MB} MB recommended: Vivado child "
                              f"processes may crash. Largest processes: {big}"}


def _run_errors(run: dict, limit: int = 40) -> list[dict]:
    d = Path(run.get("DIRECTORY", ""))
    out = []
    for log in (d / "runme.log",):
        if log.exists():
            out += parse_messages(log.read_text(errors="replace"), ("ERROR", "CRITICAL WARNING"), limit)
    return out


def _failed_children() -> list[dict]:
    """IP out-of-context runs that failed (their errors explain a failed synth_1)."""
    runs = E.q("::ef::q_runs", 120)
    out = []
    for r in runs:
        if r["NAME"] not in ("synth_1", "impl_1") and "ERROR" in r.get("STATUS", "").upper():
            out.append({"run": r["NAME"], "status": r["STATUS"], "messages": _run_errors(r, 15)})
    return out


def quick_flow(timeout_s: int = 3600) -> dict:
    """Synthesize, place, route and write a bitstream inside the running Vivado session. Saves two Vivado start-ups and
    the report/checkpoint overhead of project runs; synth_1/impl_1 and their results are not touched. The design stays
    open under the name 'quick'."""
    from .project import _ensure_ip_runs
    p = E.require_project()
    if any(f.endswith("/ef_debug.xdc") for f in _impl_only()):
        raise ToolError("an ILA is inserted: use run_implementation (or ila_remove first), the quick flow does not build probes")
    top = next((fs["top"] for fs in p["filesets"] if fs["name"] == "sources_1"), "")
    if not top:
        raise ToolError("no top module: use set_top")
    _ensure_ip_runs()
    room = _room(sysmem.PER_JOB_MB)
    E.close_designs()
    bit = E.ef_dir() / "quick" / f"{top}.bit"
    bit.parent.mkdir(exist_ok=True)
    bit.unlink(missing_ok=True)
    out: dict = {"ok": False, "steps": {}, "errors": [], "critical_warnings": [], **room}
    E.tcl(E.threads(), 60)
    for name, cmd in (("synth_design", f"synth_design -name quick -top {tq(top)} -part {tq(p['part'])} -directive RuntimeOptimized"),
                      ("opt_design", "opt_design -directive RuntimeOptimized"), ("place_design", "place_design -directive Quick"),
                      ("route_design", "route_design -directive Quick"),
                      ("write_bitstream", f"write_bitstream -force {tq(str(bit).replace(chr(92), '/'))}")):
        t = time.time()
        r = E.S.eval(cmd, timeout_s, check=False)
        out["steps"][name] = round(time.time() - t, 1)
        msgs = "\n".join(r.get("messages", []))
        out["critical_warnings"] += parse_messages(msgs, ("CRITICAL WARNING",), 20)
        if not r.get("ok"):
            out["failed_step"] = name
            out["errors"] = parse_messages(msgs, ("ERROR",), 40) or [{"text": x} for x in [r.get("result"), *failure_lines(msgs)]]
            return out
    out.update(ok=True, bitstream=str(bit))
    return out


def _impl_only() -> list[str]:
    """Constraint files that synthesis does not read (e.g. ILA probes): editing them must not re-run synthesis."""
    r = E.tcl("join [get_files -quiet -of_objects [get_filesets constrs_1] -filter {USED_IN_SYNTHESIS == 0}] \\n", 60)
    return [x for x in r.splitlines() if x]


def _sources_newer_than(marker: Path) -> bool:
    if not marker.exists():
        return True
    skip = set(_impl_only())
    srcs = [f for f in E.project_sources(("sources_1", "constrs_1")) if f not in skip]
    return E.newest_mtime(srcs) > marker.stat().st_mtime


def _summ(run: dict) -> dict:
    st = run.get("STATS", {})
    return {"run": run["NAME"], "status": run["STATUS"], "progress": run.get("PROGRESS"),
            "strategy": run.get("STRATEGY"), "directory": run.get("DIRECTORY"),
            **({"timing": {k.replace("STATS.", ""): v for k, v in st.items()
                           if k in ("STATS.WNS", "STATS.TNS", "STATS.WHS", "STATS.THS", "STATS.TPWS")}} if st else {})}


def _drop_stale_checkpoint() -> None:
    """Auto-incremental synthesis keeps pointing at the checkpoint of the previous top after set_top / a rename;
    Vivado then ignores it with CRITICAL WARNING Synth 8-6895 on every build. Detach it."""
    E.S.eval("set r [get_runs synth_1]\n"
             "set c [get_property INCREMENTAL_CHECKPOINT $r]\n"
             "if {$c ne {} && [file rootname [file tail $c]] ne [get_property TOP [get_property SRCSET $r]]} {\n"
             "  set_property INCREMENTAL_CHECKPOINT {} $r\n"
             "  remove_files -quiet -fileset utils_1 $c\n}", 120, check=False)


# ===================================================================== tools
def run_synthesis(force: bool = False, jobs: int = 0, wait: bool = True, timeout_s: int = 1800,
                  options: str = "") -> dict:
    """Run synthesis (synth_1) including IP out-of-context runs. Skips work if results are up to date
    (force=True to rerun). wait=True blocks until done and returns status, errors/critical warnings with
    file:line and resource utilization. options: extra synth_design args, e.g. '-retiming' or
    '-flatten_hierarchy none' (stored in the run as MORE OPTIONS)."""
    p = E.require_project()
    run = E.run("synth_1")
    marker = Path(run["DIRECTORY"]) / "__synthesis_is_complete__"
    if options:
        E.mut(f"set_property -name {{STEPS.SYNTH_DESIGN.ARGS.MORE OPTIONS}} -value {tq(options)} -objects [get_runs synth_1]",
              "synth options")
        force = True
    fresh = E.run_done_ok(run) and run.get("NEEDS_REFRESH") in ("0", "") and not _sources_newer_than(marker)
    if fresh and not force:
        out = _summ(run)
        out["skipped"] = "synthesis results are up to date (force=True to rerun)"
        return out
    room = _room(sysmem.PER_JOB_MB)
    E.close_designs()
    _drop_stale_checkpoint()
    E.mut(f"{E.threads()}reset_run synth_1\nlaunch_runs synth_1 -jobs {E.jobs(jobs)}", "run_synthesis", 600)
    if not wait:
        return {"launched": "synth_1", "hint": "poll with run_status"}
    runs, done = _wait(["synth_1"], {}, timeout_s)
    run = runs[0]
    out = {**_summ(run), **room}
    out["finished"] = done
    if not done:
        out["hint"] = "still running - call run_status(wait=True) to keep waiting"
        return out
    if "ERROR" in run["STATUS"].upper() or not E.run_done_ok(run):
        out["ok"] = False
        out["errors"] = _run_errors(run)
        out["failed_ip_runs"] = _failed_children()
        out.update(_diagnosis(run))
        return out
    out["ok"] = True
    out["critical_warnings"] = [m for m in _run_errors(run) if m["severity"] == "CRITICAL WARNING"][:20]
    from .report import utilization
    try:
        out["utilization"] = utilization(design="synth")["summary"]
    except Exception as e:  # noqa
        out["utilization_error"] = str(e)
    return out


def run_implementation(to_step: str = "write_bitstream", force: bool = False, jobs: int = 0, wait: bool = True,
                       timeout_s: int = 3600, strategy: str = "") -> dict:
    """Run implementation (opt/place/route) and by default the bitstream. Runs synthesis first if needed.
    Returns run status, WNS/TNS/WHS/THS, errors with file:line, and the .bit path. strategy: optional
    Vivado strategy name (e.g. 'Performance_Explore'). to_step: route_design | write_bitstream."""
    E.require_project()
    if to_step not in IMPL_STEPS:
        raise ToolError(f"to_step must be one of {IMPL_STEPS}")
    synth = E.run("synth_1")
    if not E.run_done_ok(synth) or _sources_newer_than(Path(synth["DIRECTORY"]) / "__synthesis_is_complete__"):
        s = run_synthesis(jobs=jobs, timeout_s=timeout_s)
        if not s.get("ok") and not s.get("skipped"):
            return {"ok": False, "stage": "synthesis", **s}
    if strategy:
        E.mut(f"set_property strategy {tq(strategy)} [get_runs impl_1]", "impl strategy")
        force = True
    impl = E.run("impl_1")
    done = sorted(Path(impl["DIRECTORY"]).glob("*_routed.dcp"), key=lambda f: f.stat().st_mtime) if impl.get("DIRECTORY") else []
    if done and E.newest_mtime(_impl_only()) > done[-1].stat().st_mtime:
        force = True
    if E.run_done_ok(impl, to_step) and not force and impl.get("NEEDS_REFRESH") in ("0", ""):
        out = _summ(impl)
        out.update(skipped="implementation is up to date (force=True to rerun)", bitstream=_bitfile(impl))
        return out
    ila = any(f.endswith("/ef_debug.xdc") for f in _impl_only())
    room = _room(sysmem.ILA_MB, sysmem.ILA_MB, "building the ILA debug cores") if ila else _room(sysmem.PER_JOB_MB)
    E.close_designs()
    reset = "" if E.run_done_ok(impl, "route_design") and to_step == "write_bitstream" and not force \
        and impl.get("NEEDS_REFRESH") in ("0", "") else "reset_run impl_1\n"
    # more than one thread makes Vivado synthesize the debug cores in parallel, which needs much more memory
    threads = E.tcl("get_param general.maxThreads", 60) if ila else ""
    try:
        E.mut(("set_param general.maxThreads 1\n" if ila else E.threads()) + "current_run -implementation [get_runs impl_1]\n"
              f"{reset}launch_runs impl_1 -to_step {to_step} -jobs {E.jobs(jobs)}", "run_implementation", 600)
    finally:
        if ila:   # the run has its own copy of the setting
            E.tcl(f"set_param general.maxThreads {threads}", 60)
    if not wait:
        return {"launched": "impl_1", "to_step": to_step}
    runs, done = _wait(["impl_1"], {"impl_1": to_step}, timeout_s)
    run = runs[0]
    out = {**_summ(run), **room}
    out["finished"] = done
    if not done:
        out["hint"] = "still running - call run_status(wait=True)"
        return out
    ok = E.run_done_ok(run, to_step)
    out["ok"] = ok
    if not ok:
        out["errors"] = _run_errors(run)
        out.update(_diagnosis(run))
        return out
    out["critical_warnings"] = [m for m in _run_errors(run) if m["severity"] == "CRITICAL WARNING"][:20]
    t = out.get("timing", {})
    if t:
        wns, whs = t.get("WNS"), t.get("WHS")
        out["timing_met"] = (not isinstance(wns, (int, float)) or wns >= 0) and (not isinstance(whs, (int, float)) or whs >= 0)
    if to_step == "write_bitstream":
        out["bitstream"] = _bitfile(run)
    return out


def _bitfile(run: dict) -> str | None:
    d = Path(run.get("DIRECTORY", ""))
    bits = sorted(d.glob("*.bit"), key=lambda f: f.stat().st_mtime, reverse=True) if d.exists() else []
    return str(bits[0]) if bits else None


def run_status(runs: list[str] | None = None, wait: bool = False, timeout_s: int = 1800) -> dict:
    """Status/progress/timing of runs (default: all). wait=True blocks until the given runs finish."""
    names = runs or [r["NAME"] for r in E.q("::ef::q_runs", 120)]
    if wait:
        rs, done = _wait(names, {}, timeout_s)
    else:
        rs, done = E.q(f"::ef::q_runs {tlist(names)}", 120), None
    out = {"runs": [_summ(r) for r in rs]}
    for r, s in zip(rs, out["runs"]):
        if "ERROR" in r["STATUS"].upper():
            s["errors"] = _run_errors(r, 20)
    if done is not None:
        out["finished"] = done
    return out


def run_cancel(runs: list[str] | None = None) -> dict:
    """Stop running runs (default synth_1 and impl_1)."""
    names = runs or ["synth_1", "impl_1"]
    E.S.eval(f"foreach r {tlist(names)} {{catch {{reset_run $r}}}}", 300, check=False)
    return {"cancelled": names}


def run_messages(run: str = "synth_1", severity: str = "error,critical", limit: int = 80) -> dict:
    """Errors / critical warnings / warnings of a run's log, de-duplicated, with source file:line."""
    r = E.run(run)
    if not r:
        raise ToolError(f"run {run} not found")
    sev = [{"error": "ERROR", "critical": "CRITICAL WARNING", "warning": "WARNING", "info": "INFO"}[s.strip()]
           for s in severity.split(",") if s.strip()]
    log = Path(r["DIRECTORY"]) / "runme.log"
    if not log.exists():
        return {"run": run, "messages": [], "note": "run has no log yet"}
    return {"run": run, "status": r["STATUS"], "messages": parse_messages(log.read_text(errors="replace"), tuple(sev), limit)}


def strategy_list() -> dict:
    """List implementation strategies available in this Vivado version."""
    s = E.tcl("list_property_value strategy [get_runs impl_1]", 60).split()
    return {"strategies": s}


DEFAULT_STRATEGIES = ["Performance_Explore", "Performance_ExplorePostRoutePhysOpt",
                      "Performance_ExtraTimingOpt", "Performance_NetDelay_high"]


def strategy_explore(strategies: list[str] | None = None, jobs: int = 0, adopt_best: bool = True,
                     timeout_s: int = 5400) -> dict:
    """Timing closure helper: implement the current synthesis result with several strategies IN PARALLEL,
    rank them by WNS/TNS and (adopt_best) make the winner the active implementation run.
    Default strategies: Performance_Explore, Performance_ExplorePostRoutePhysOpt, Performance_ExtraTimingOpt,
    Performance_NetDelay_high."""
    E.require_project()
    synth = E.run("synth_1")
    if not E.run_done_ok(synth):
        s = run_synthesis(timeout_s=timeout_s)
        if not s.get("ok") and not s.get("skipped"):
            return {"ok": False, "stage": "synthesis", **s}
    avail = set(E.tcl("list_property_value strategy [get_runs impl_1]", 60).split())
    strategies = [s for s in (strategies or DEFAULT_STRATEGIES) if s in avail]
    if not strategies:
        raise ToolError("none of the requested strategies exist; see strategy_list")
    flow = E.tcl("get_property FLOW [get_runs impl_1]", 60)
    names = []
    script = ""
    for s in strategies:
        n = "ef_" + re.sub(r"[^A-Za-z0-9]", "", s.replace("Performance_", "P"))[:24]
        names.append(n)
        script += (f"if {{[llength [get_runs -quiet {n}]]}} {{reset_run {n}; set_property strategy {tq(s)} [get_runs {n}]}}"
                   f" else {{create_run {n} -parent_run synth_1 -flow {tq(flow)} -strategy {tq(s)}}}\n")
    parallel = min(len(names), E.jobs(jobs))   # as many at a time as the memory allows, the others wait
    room = _room(sysmem.PER_JOB_MB * parallel)
    E.close_designs()
    script += E.threads(parallel) + f"launch_runs {' '.join(names)} -jobs {parallel}"
    E.mut(script, "strategy_explore", 600)
    runs, done = _wait(names, {n: "route_design" for n in names}, timeout_s)
    rows = []
    for r, s in zip(runs, strategies):
        st = r.get("STATS", {})
        rows.append({"run": r["NAME"], "strategy": s, "status": r["STATUS"], "ok": E.run_done_ok(r, "route_design"),
                     "WNS": st.get("STATS.WNS"), "TNS": st.get("STATS.TNS"), "WHS": st.get("STATS.WHS"),
                     "THS": st.get("STATS.THS"),
                     **({} if E.run_done_ok(r, "route_design") else {"errors": _run_errors(r, 5), **_diagnosis(r)})})

    def key(x):
        num = lambda v: v if isinstance(v, (int, float)) else -1e9
        return (x["ok"], min(num(x["WNS"]), 0) + min(num(x["WHS"]), 0), num(x["TNS"]), num(x["WNS"]))

    rows.sort(key=key, reverse=True)
    out = {"finished": done, "parallel": parallel, "ranking": rows, **room}
    if rows and rows[0]["ok"]:
        out["best"] = rows[0]
        if adopt_best:
            # the winner becomes the active run now, and impl_1 uses its strategy in every later build
            E.mut(f"current_run -implementation [get_runs {rows[0]['run']}]\n"
                  f"set_property strategy {tq(rows[0]['strategy'])} [get_runs impl_1]", "adopt best strategy")
            out["active_impl_run"] = rows[0]["run"]
            out["hint"] = (f"{rows[0]['run']} is now the active implementation run. Use run_bitstream(run='{rows[0]['run']}') "
                           "to write its bitstream, or timing_summary(design='" + rows[0]['run'] + "'). Later builds use its strategy.")
    return out


def run_bitstream(run: str = "impl_1", jobs: int = 0, timeout_s: int = 1800) -> dict:
    """Write the bitstream for a completed implementation run (e.g. the winner of strategy_explore)."""
    r = E.run(run)
    if not E.run_done_ok(r, "route_design"):
        raise ToolError(f"{run} is not routed (status {r and r.get('STATUS')})")
    E.close_designs()
    E.mut(f"launch_runs {tq(run)} -to_step write_bitstream -jobs {E.jobs(jobs)}", "write_bitstream", 600)
    runs, done = _wait([run], {run: "write_bitstream"}, timeout_s)
    ok = E.run_done_ok(runs[0], "write_bitstream")
    out = {"run": run, "ok": ok, "status": runs[0]["STATUS"], "finished": done}
    if ok:
        out["bitstream"] = _bitfile(runs[0])
    else:
        out["errors"] = _run_errors(runs[0])
        out.update(_diagnosis(runs[0]))
    return out
