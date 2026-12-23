"""Offline parser tests (no Vivado needed): python tests/test_parsers.py

The fixtures are real Vivado 2022.1 report excerpts from board projects.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from easyfpga import analysis as A  # noqa: E402

BAR = "-" * 96
HEAD12 = ("Clock             WNS(ns)      TNS(ns)  TNS Failing Endpoints  TNS Total Endpoints      WHS(ns)      THS(ns)"
          "  THS Failing Endpoints  THS Total Endpoints     WPWS(ns)     TPWS(ns)  TPWS Failing Endpoints"
          "  TPWS Total Endpoints  ")
DASH12 = ("-----             -------      -------  ---------------------  -------------------      -------      -------"
          "  ---------------------  -------------------     --------     --------  ----------------------"
          "  --------------------  ")
ROW12 = ("clk_50m            12.598        0.000                      0                 5659        0.036        0.000"
         "                      0                 5659        8.870        0.000                       0"
         "                  1377  ")


def pulse_only(name):
    """A clock with only a pulse-width check: the setup/hold cells are blank."""
    cells = {HEAD12.index("WPWS(ns)") + 8: "3.000", HEAD12.index("TPWS(ns)") + 8: "0.000",
             HEAD12.index("TPWS Failing Endpoints") + 22: "0", HEAD12.index("TPWS Total Endpoints") + 20: "1"}
    line = list(name.ljust(len(HEAD12)))
    for end, txt in cells.items():
        line[end - len(txt):end] = txt
    return "".join(line)


SUMMARY = "\n".join([
    "| Design Timing Summary", "| ---------------------", BAR, "",
    "    WNS(ns)      TNS(ns)  TNS Failing Endpoints  TNS Total Endpoints      WHS(ns)",
    "    -------      -------  ---------------------  -------------------      -------",
    "     12.598        0.000                      0                 6555        0.036", "",
    BAR, "| Intra Clock Table", "| -----------------", BAR, "", HEAD12, DASH12, ROW12, pulse_only("  clkfbout"), "", "",
    BAR, "| Inter Clock Table", "| -----------------", BAR, "",
    "From Clock    To Clock          WNS(ns)      TNS(ns)  TNS Failing Endpoints  TNS Total Endpoints",
    "----------    --------          -------      -------  ---------------------  -------------------",
    "clk_a         clk_b              -0.512       -3.100                      7                   12", "",
    BAR, "| Other Path Groups Table", "| -----------------------", BAR, "",
    "Path Group         From Clock         To Clock               WNS(ns)      TNS(ns)",
    "----------         ----------         --------               -------      -------",
    "**async_default**  clk_50m            clk_50m                 14.749        0.000", "",
    "5. checking no_input_delay (2)", "------------------------------",
    " There are 3 input ports with no input delay specified. (HIGH)", "",
    " There are 2 input ports with no input delay but user has a false path constraint. (MEDIUM)", "",
    " There are 2 ports with no output delay but user has a false path constraint (MEDIUM)", "",
    " There are 0 ports with no output delay specified.", ""])

METHODOLOGY = """
LUTAR-1#1 Warning
LUT drives async reset alert
LUT cell i_cgu_ctrl/rst_sync_d1_i_1, with 2 or more inputs, drives asynchronous preset/clear pin(s) a/PRE, b/PRE.
Related violations: <none>

"""


def test_timing_summary():
    r = A.parse_timing_summary(SUMMARY)
    assert r["design"]["WNS"] == 12.598 and r["design"]["WHS"] == 0.036
    main, fb = r["clocks"]
    assert (main["clock"], main["WNS"], main["WHS"], main["TPWS_total"]) == ("clk_50m", 12.598, 0.036, 1377)
    assert fb == {"clock": "clkfbout", "WPWS": 3.0, "TPWS": 0.0, "TPWS_failing": 0.0, "TPWS_total": 1.0}
    x = r["inter_clocks"][0]
    assert (x["from"], x["to"], x["WNS"], x["TNS_failing"]) == ("clk_a", "clk_b", -0.512, 7)
    assert r["path_groups"][0]["group"] == "**async_default**" and r["path_groups"][0]["WNS"] == 14.749


def test_check_timing_waived():
    r = A.parse_timing_summary(SUMMARY)
    assert r["check_timing"] == [{"count": 3, "issue": "input ports with no input delay specified"}]
    assert [w["count"] for w in r["waived"]] == [2, 2]


def test_methodology():
    v = A.parse_drc(METHODOLOGY)[0]
    assert (v["rule"], v["severity"]) == ("LUTAR-1", "Warning") and v["detail"].endswith("b/PRE.")


def test_report_with_mmcm_clock():
    from easyfpga.ops import auto
    clocks = [{"clock": "clk", "WNS": 1.775, "TNS": 0.0, "WHS": 0.061}, {"clock": "clkfbout", "WPWS": 17.845}]
    md = auto._markdown({"project": "p", "verdict": "ok", "stages": [{"stage": "timing", "ok": True, "seconds": 1, "design": {},
                                                                      "clocks": clocks}]})
    assert "| clk | 1.775 | 0.0 | 0.061 |" in md and "| clkfbout | - | - | - |" in md


def test_failure_without_error_tag():
    log = ("Command: synth_design -rtl\nStarting synth_design\nTop: t\nINFO: [Device 21-403] Loading part x\n"
           "couldn't read file \"D:/V/unimacro_verilog.tcl\": No error\nsynth_design failed\n")
    assert A.failure_lines(log) == ["couldn't read file \"D:/V/unimacro_verilog.tcl\": No error", "synth_design failed"]


def test_run_status_with_failed_timing():
    """A routed design that misses timing is finished, and exactly the one that needs timing analysis."""
    from easyfpga.ops import flow
    from easyfpga.ops.core import E
    bad = {"STATUS": "route_design Complete, Failed Timing!"}
    assert E.run_done_ok(bad, "route_design") and not E.run_done_ok(bad, "write_bitstream")
    assert flow._terminal(bad, "route_design", 0.0) and not flow._terminal(bad, "write_bitstream", 0.0)
    assert E.run_done_ok({"STATUS": "route_design Complete!"}) and not E.run_done_ok({"STATUS": "Running Route Design..."})


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
