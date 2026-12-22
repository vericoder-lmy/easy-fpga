"""GUI-mode test: open a real Vivado GUI with the easy-fpga hook, attach to it, drive it, close it."""
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from easyfpga import locator  # noqa: E402
from easyfpga.bridge import Session, TCL_DIR, pid_alive  # noqa: E402
from easyfpga.ops import project, report  # noqa: E402
from easyfpga.ops.core import E  # noqa: E402

T0 = time.time()
ok_all = True


def check(name, cond, detail=""):
    global ok_all
    ok_all &= bool(cond)
    print(f"[{time.time() - T0:6.1f}s] {'PASS' if cond else 'FAIL'} {name} {'' if cond else detail}", flush=True)


viv = locator.find()
before = {i["pid"] for i in Session.discover()}
hook = str(TCL_DIR / "ef_gui_hook.tcl").replace("\\", "/")
work = locator.ef_home() / "work" / "gui-test"
work.mkdir(parents=True, exist_ok=True)
proc = subprocess.Popen([viv["vivado"], "-mode", "gui", "-nojournal", "-source", hook], cwd=str(work))
info = None
for _ in range(240):
    new = [i for i in Session.discover() if i["pid"] not in before]
    if new:
        info = new[0]
        break
    time.sleep(1)
check("Vivado GUI started and the hook opened the bridge", info, "no session file")
if info:
    st = E.S.connect("gui")
    check("attached in gui mode", st.get("mode") == "gui", st)
    p = project.project_open(str(ROOT / "build" / "ef_demo" / "ef_demo.xpr"))
    check("project opened inside the GUI", p.get("name") == "ef_demo", p.get("name"))
    u = report.utilization(design="synth")
    check("utilization read from the GUI session", "LUT" in u["summary"], u)
    print("   LUT/FF/DSP:", {k: u["summary"][k]["used"] for k in ("LUT", "FF", "DSP") if k in u["summary"]})
    time.sleep(5)  # leave the opened design visible for a moment
    E.S.conn.request("EVAL", "::ef::stop; after 1500 {exit}", 30)
    E.S.disconnect()
    for _ in range(60):
        if not pid_alive(info["pid"]):
            break
        time.sleep(1)
    check("GUI closed cleanly", not pid_alive(info["pid"]))
print("GUI TEST", "OK" if ok_all else "FAILED")
sys.exit(0 if ok_all else 1)
