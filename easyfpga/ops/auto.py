"""Fully automated, gated build pipeline with a written report.  MIT License."""
from __future__ import annotations

import json
import time
from pathlib import Path

from . import flow, project, report, sim
from .core import E, ToolError, now


def build_all(to: str = "bitstream", sim_top: str = "", strict_constraints: bool = True, jobs: int = 0,
              timeout_s: int = 5400, coverage: bool = True, effort: str = "default") -> dict:
    """ONE-CALL AUTOMATED FLOW with quality gates, stopping at the first failing gate with a diagnosis:
    1 lint all HDL (seconds) -> 2 optional testbench sim_top must PASS -> 3 synthesis -> 4 constraint audit
    (pins/IOSTANDARD/clocks; blocks bitstream if strict_constraints) -> 5 implementation (+bitstream if
    to='bitstream', or to='route') -> 6 timing summary; if timing fails, the worst paths with fix advice ->
    7 utilization + power -> 8 review list: critical warnings, DRC and methodology findings (never blocks, but
    read it: "timing met" alone does not mean the design is clean). coverage=True also
    lists modules/signals the testbench never exercised. effort='quick' builds inside the running session (about half the
    time on small designs, less timing optimization, bitstream in .easyfpga/quick/, project runs untouched): use it for
    try-outs on the board and 'default' for the final build. Writes a Markdown report to <project>/.easyfpga/reports/."""
    p = E.require_project()
    if effort not in ("default", "quick"):
        raise ToolError("effort must be 'default' or 'quick'")
    quick = effort == "quick"
    t0 = time.time()
    stages: list[dict] = []
    result: dict = {"project": p["name"], "stages": stages}

    def stage(name, ok, data):
        stages.append({"stage": name, "ok": ok, "seconds": round(time.time() - t0, 1), **data})
        return ok

    # 1 lint
    lint = project._lint_project()
    if not stage("lint", lint["ok"], {"errors": lint["errors"][:30], "warnings": len(lint.get("warnings", []))}):
        return _finish(result, "lint failed: fix the syntax errors listed (file:line)")
    # 2 simulation gate
    if sim_top:
        s = sim.sim_run(sim_top, timeout_s=min(900, timeout_s), coverage=coverage)
        if not stage("simulation", s.get("verdict") == "pass",
                     {"verdict": s.get("verdict"), "output_tail": (s.get("output") or [])[-25:],
                      "errors": s.get("errors", [])[:20], **({"coverage": s["coverage"]} if s.get("coverage") else {})}):
            return _finish(result, f"testbench {sim_top} did not PASS ({s.get('verdict')})")
    if quick:
        q = flow.quick_flow(timeout_s)
        im = {"bitstream": q.get("bitstream")}
        if not stage("quick build", q["ok"], {k: v for k, v in q.items() if v and k not in ("ok", "bitstream")}):
            return _finish(result, f"quick build failed in {q['failed_step']}")
    else:
        # 3 synthesis
        sy = flow.run_synthesis(jobs=jobs, timeout_s=timeout_s)
        ok = bool(sy.get("ok") or sy.get("skipped"))
        if not stage("synthesis", ok, {k: sy.get(k) for k in ("status", "errors", "failed_ip_runs", "critical_warnings",
                                                              "utilization", "skipped", "diagnosis", "memory_warning") if sy.get(k)}):
            return _finish(result, "synthesis failed" + _why(sy))
    # 4 constraints
    au = report.constraints_audit(design="quick" if quick else "synth")
    gate = au["ok_for_bitstream"] or not strict_constraints or to != "bitstream"
    stage("constraints", gate, {"issues": au["issues"], "waived": au["waived"],
                                "ok_for_bitstream": au["ok_for_bitstream"]})
    if not gate:
        return _finish(result, "constraints incomplete: assign PACKAGE_PIN/IOSTANDARD for every port (xdc_set)")
    # 5 implementation
    if not quick:
        im = flow.run_implementation(to_step="write_bitstream" if to == "bitstream" else "route_design",
                                     jobs=jobs, timeout_s=timeout_s)
        if not stage("implementation", bool(im.get("ok") or im.get("skipped")),
                     {k: im.get(k) for k in ("status", "errors", "timing", "bitstream", "critical_warnings", "diagnosis",
                                                "memory_warning") if im.get(k)}):
            return _finish(result, "implementation failed" + _why(im))
    design = "quick" if quick else "impl"
    # 6 timing
    ts = report.timing_summary(design=design)
    met = ts.get("all_met", False)
    tdata = {k: ts[k] for k in ("design", "clocks", "inter_clocks", "path_groups", "check_timing")}
    if not met:
        tp = report.timing_paths(n=8, design=design, only_violated=True, detail=1)
        tdata["worst_paths"] = [{k: v for k, v in x.items() if k != "report"} for x in tp["paths"]]
        tdata["dominant_problem"] = tp.get("dominant_problem")
        hp = report.timing_paths(n=5, delay_type="min", design=design, only_violated=True, detail=0)
        if hp["paths"]:
            tdata["worst_hold_paths"] = hp["paths"]
    stage("timing", met, tdata)
    # 7 resources / power
    try:
        ut = report.utilization(design=design)
        pw = {} if quick else report.power_report(design="impl")
        stage("resources", True, {"utilization": ut["summary"], "power": pw})
    except Exception as e:  # noqa
        stage("resources", False, {"error": str(e)})
    # 8 review list (informational)
    try:
        findings = _coverage_findings(stages, sim_top) + report.run_review(live="quick" if quick else "")
        stage("review", True, {"findings": findings})
    except Exception as e:  # noqa
        findings = []
        stage("review", False, {"error": str(e)})
    if im.get("bitstream"):
        result["bitstream"] = im["bitstream"]
    note = f", {len(findings)} finding(s) to review" if findings else ""
    kind = "quick build complete (try-out, not a final build)" if quick else "build complete"
    if quick and not met:
        return _finish(result, "quick build done but TIMING FAILED: quick mode optimizes less, repeat with effort='default'")
    return _finish(result, f"timing met - {kind}{note}" if met else
                   "build complete but TIMING FAILED: apply the advice of worst_paths, or try strategy_explore")


def _coverage_findings(stages: list[dict], sim_top: str) -> list[dict]:
    """Turn 'the testbench never looked at this' into review items."""
    if not sim_top:
        return [{"source": "simulation", "rule": "SIM-NONE", "severity": "Warning", "count": 1,
                 "detail": "no testbench was run in this build", "advice": "pass sim_top=<testbench>"}]
    c = next((s.get("coverage") for s in stages if s["stage"] == "simulation"), None) or {}
    out = []
    lost = [m["module"] for m in c.get("never_simulated", [])]
    if lost:
        out.append({"source": "simulation", "rule": "SIM-UNTESTED", "severity": "Warning", "count": len(lost),
                    "detail": f"modules never simulated by {sim_top}: {', '.join(lost)}",
                    "advice": "the PASS verdict does not cover them: instantiate the design top in the testbench, or write a "
                              "unit testbench per module"})
    dead = c.get("never_toggled", [])
    n = sum(len(m["signals"]) + m.get("more", 0) for m in dead)
    if n:
        out.append({"source": "simulation", "rule": "SIM-TOGGLE", "severity": "Warning", "count": n,
                    "detail": f"signals that never changed in simulation ({c.get('signal_toggle_pct')}% did): "
                              + "; ".join(f"{m['module']}: {', '.join(m['signals'][:8])}" for m in dead[:8]),
                    "advice": "either the test misses a case or the logic can never activate: check each one"})
    return out


def _why(run: dict) -> str:
    d = run.get("diagnosis")
    return f": {d['what']}; likely cause: {d.get('likely_cause', 'unknown')}" if d else ""


def _finish(result: dict, verdict: str) -> dict:
    result["verdict"] = verdict
    result["ok"] = all(s["ok"] for s in result["stages"])
    try:
        d = E.ef_dir() / "reports"
        d.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        (d / f"build-{stamp}.json").write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
        md = _markdown(result)
        f = d / f"build-{stamp}.md"
        f.write_text(md, encoding="utf-8")
        result["report"] = str(f)
    except Exception as e:  # noqa
        result["report_error"] = str(e)
    return result


def _markdown(r: dict) -> str:
    L = [f"# easy-fpga build report - {r['project']}", "", f"*{now()}*", "", f"**Verdict:** {r['verdict']}", "",
         "| Stage | Result | t (s) |", "|---|---|---|"]
    for s in r["stages"]:
        res = "PASS" if s["ok"] else "FAIL"
        if s.get("findings"):
            res = f"{len(s['findings'])} TO REVIEW"
        L.append(f"| {s['stage']} | {res} | {s['seconds']} |")
    for s in r["stages"]:
        if s["stage"] == "timing":
            d = s.get("design", {})
            L += ["", "## Timing", "", f"WNS {d.get('WNS')} ns, TNS {d.get('TNS')} ns, WHS {d.get('WHS')} ns, "
                  f"THS {d.get('THS')} ns, WPWS {d.get('WPWS')} ns", ""]
            if s.get("clocks"):
                L += ["| Clock | WNS | TNS | WHS |", "|---|---|---|---|"]
                L += [f"| {c['clock']} | {c.get('WNS', '-')} | {c.get('TNS', '-')} | {c.get('WHS', '-')} |" for c in s["clocks"]]
            for p in s.get("worst_paths", [])[:5]:
                L += ["", f"- **{p['from']} -> {p['to']}** slack {p['slack_ns']} ns, {p['logic_levels']} levels, "
                      f"route {p.get('route_pct')}%"]
                L += [f"  - [{a['category']}] {a['advice']}" for a in p["advice"][:3]]
        if s["stage"] == "resources" and s.get("utilization"):
            L += ["", "## Resources", "", "| Resource | Used | Available | Util% |", "|---|---|---|---|"]
            L += [f"| {k} | {v['used']} | {v['available']} | {v['util_pct']} |" for k, v in s["utilization"].items()]
            pw = s.get("power") or {}
            L += [] if not pw else ["", f"Power: total {pw.get('total_w')} W (dynamic {pw.get('dynamic_w')} W, static {pw.get('static_w')} W), "
                  f"junction {pw.get('junction_c')} C"]
        if s["stage"] == "constraints" and s.get("issues"):
            L += ["", "## Constraint audit", ""] + [f"- ({i['severity']}) {i['issue']}" for i in s["issues"]]
        if s.get("findings"):
            L += ["", "## To review", "", "| Source | Rule | Severity | Count |", "|---|---|---|---|"]
            L += [f"| {f['source']} | {f['rule']} | {f['severity']} | {f['count']} |" for f in s["findings"]]
            L += [""] + [f"- **{f['rule']}** {f['detail'][:300]}" + (f"  \n  -> {f['advice']}" if f.get("advice") else "")
                         for f in s["findings"]]
        if s.get("errors"):
            L += ["", f"## Errors in {s['stage']}", ""] + [f"- {e.get('file', '')}:{e.get('line', '')} {e.get('text', e)}"
                                                           for e in s["errors"][:30]]
    if r.get("bitstream"):
        L += ["", f"Bitstream: `{r['bitstream']}`"]
    return "\n".join(L) + "\n"
