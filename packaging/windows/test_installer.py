"""Installs dist/easy-fpga-windows.zip like a new user, updates it and removes it again, in an isolated user folder whose
name has Chinese characters and a space, without any Python on PATH. The settings of the real user are not touched (only
the entry in the list of Windows apps is written and removed again).

    python packaging/windows/test_installer.py [--live]        --live also starts Vivado (about a minute)"""
import json
import os
import shutil
import subprocess
import sys
import time
import winreg
import zipfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parent.parent.parent
T = ROOT / "build" / "pkg" / "测试 install"
HOME, SRC = T / "测试 用户", T / "下载 (1)" / "easy-fpga"
REG = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\easy-fpga"
BAD = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  -> {str(detail)[-1500:]}"), flush=True)
    if not ok:
        BAD.append(name)
    return ok


def registry():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG) as k:
            return winreg.QueryValueEx(k, "InstallLocation")[0]
    except OSError:
        return None


def run(cmd, **kw):
    r = subprocess.run(cmd, env=ENV, cwd=kw.pop("cwd", HOME), stdin=subprocess.DEVNULL, capture_output=True, timeout=400, **kw)
    return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")


def tools(cmd):
    """Speaks to the server with exactly the command an AI client has in its settings."""
    code = ("import asyncio,sys,json\nfrom mcp import ClientSession, StdioServerParameters\nfrom mcp.client.stdio import stdio_client\n"
            "async def m():\n    c=json.loads(sys.argv[1])\n    async with stdio_client(StdioServerParameters(command=c[0],args=c[1:])) as (r,w):\n"
            "        async with ClientSession(r,w) as s:\n            i=await s.initialize(); l=await s.list_tools(); q=await s.call_tool('board_list',{}); print(i.serverInfo.name,len(l.tools),not q.isError)\nasyncio.run(m())")
    return run([str(DEST / "python" / "python.exe"), "-c", code, json.dumps(cmd)])


if (registry() or "").startswith(str(T)):
    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, REG)  # of a test that was stopped
if registry():
    sys.exit(f"easy-fpga is installed for this user ({registry()}): not tested, to leave it alone")
if T.exists():
    shutil.rmtree(T)
roaming, local = HOME / "AppData" / "Roaming", HOME / "AppData" / "Local"
DEST = local / "Programs" / "easy-fpga"
sysroot = os.environ["SystemRoot"]
ENV = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS", "USERNAME", "WINDIR")}
ENV |= {"USERPROFILE": str(HOME), "APPDATA": str(roaming), "LOCALAPPDATA": str(local), "TEMP": str(local / "Temp"), "TMP": str(local / "Temp"), "HOMEDRIVE": HOME.drive, "HOMEPATH": str(HOME)[2:],
        "PATH": f"{sysroot}\\System32;{sysroot};{sysroot}\\System32\\Wbem;{sysroot}\\System32\\WindowsPowerShell\\v1.0"}
sys.path.insert(0, str(ROOT))
from easyfpga.clients import claude_cli  # noqa: E402
claude, node = claude_cli(), shutil.which("node")
if claude:  # the real command line tool, with the settings of the test user; before it one that does not work
    broken = T / "broken"
    broken.mkdir(parents=True)
    (broken / "claude.cmd").write_text("@nothing_here.exe %*\n")
    ENV["PATH"] += f";{broken};{Path(claude).parent}" + (f";{Path(node).parent}" if node else "")
print("claude command:", claude)
(local / "Temp").mkdir(parents=True)

# ---- settings a user may already have
files = {
    "cursor": (HOME / ".cursor" / "mcp.json", b"\xef\xbb\xbf" + json.dumps({"mcpServers": {"别的": {"command": "x", "env": {"KEY": "密钥"}}}, "other": 1}, ensure_ascii=False, indent=4).encode()),
    "codex": (HOME / ".codex" / "config.toml", 'model = "o"\r\n\r\n[mcp_servers.easy-fpga]\r\ncommand = "C:\\\\old\\\\python.exe"\r\nargs = [\r\n  "-m",\r\n  "easyfpga",\r\n]\r\ntool_timeout_sec = 99\r\n\r\n[mcp_servers.easy-fpga.env]\r\nA = "1"\r\n\r\n[mcp_servers.other]\r\ncommand = "y" # 注释\r\n'.encode()),
    "claude-desktop": (roaming / "Claude" / "claude_desktop_config.json", b'{"mcpServers": {}, "theme": "dark"}'),
    "antigravity": (HOME / ".gemini" / "antigravity" / "mcp_config.json", b'{"mcpServers": {broken'),
    "init": (roaming / "Xilinx" / "Vivado" / "Vivado_init.tcl", "# 我的设置\r\nset a 1".encode("gbk")),
}
for f, b in files.values():
    f.parent.mkdir(parents=True)
    f.write_bytes(b)
store = local / "Packages" / "Claude_test" / "LocalCache" / "Roaming" / "Claude"
store.mkdir(parents=True)

SRC.parent.mkdir(parents=True)
zipfile.ZipFile(ROOT / "dist" / "easy-fpga-windows.zip").extractall(SRC.parent)
bat = lambda name, folder, *a: run(f'cmd.exe /d /c ""{folder / name}" {" ".join(a)}"')

# ---- double-click inside the zip: Windows unpacks this one file only
(T / "single").mkdir()
shutil.copy(SRC / "安装.bat", T / "single")
rc, out = bat("安装.bat", T / "single")
check("started inside the zip: says that it has to be unpacked first", rc == 1 and "请先把整个压缩包解压出来，再双击解压后文件夹里的 安装.bat" in out, out)

# ---- install
rc, out = bat("安装.bat", SRC, "--quiet")
print("\n".join("    | " + x for x in out.splitlines()))
py = DEST / "python" / "python.exe"
want = [str(py), "-m", "easyfpga", "serve"]
check("installation ends without error", rc == 0 and py.exists(), out)
cur = json.loads(files["cursor"][0].read_bytes().decode("utf-8-sig"))
check("Cursor: entry added, the other settings are still there", [cur["mcpServers"]["easy-fpga"]["command"], *cur["mcpServers"]["easy-fpga"]["args"]] == want and cur["mcpServers"]["别的"]["env"] == {"KEY": "密钥"} and cur["other"] == 1, cur)
toml = lambda: json.loads(run([str(py), "-X", "utf8", "-c", "import tomllib,json,sys; print(json.dumps(tomllib.load(open(sys.argv[1],'rb'))))", str(files["codex"][0])])[1])
c = toml()
e = c["mcp_servers"]["easy-fpga"]
check("Codex: old path replaced, own settings kept", [e["command"], *e["args"]] == want and e["tool_timeout_sec"] == 99 and e["env"] == {"A": "1"} and c["mcp_servers"]["other"]["command"] == "y" and c["model"] == "o" and "注释" in files["codex"][0].read_bytes().decode(), c)
for f in (files["claude-desktop"][0], store / "claude_desktop_config.json"):
    d = json.loads(f.read_text(encoding="utf-8"))
    check(f"Claude Desktop ({'Store' if 'Packages' in str(f) else 'normal'} version)", d["mcpServers"]["easy-fpga"]["command"] == str(py), d)
check("damaged settings file is reported and left alone", files["antigravity"][0].read_bytes() == files["antigravity"][1] and "Antigravity  没有成功" in out, out)
if claude:
    d = json.loads((HOME / ".claude.json").read_text(encoding="utf-8"))["mcpServers"]["easy-fpga"]
    check("Claude Code: registered by its own command", [d["command"], *d["args"]] == want, d)
    check("Claude Code: skill", (HOME / ".claude" / "skills" / "easy-fpga" / "SKILL.md").exists())
init = files["init"][0].read_bytes()
check("Vivado_init.tcl: GBK text unchanged, block is ASCII", init.startswith(files["init"][1]) and init[len(files["init"][1]):].isascii() and b"gui-hook" in init, init)
check("listed in the Windows apps", registry() == str(DEST), registry())
rc, out = tools(want)
check("an AI client can start it, 80 tools, a tool answers", "easy-fpga 80 True" in out, out)
rc, out = bat("easy-fpga.cmd", DEST, "doctor")
check("doctor finds Vivado", rc == 0 and "[ok] Vivado installations" in out, out)
script = T / "串口 test" / "t.py"
script.parent.mkdir()
(script.parent / "neighbour.py").write_text("X = 5", encoding="utf-8")
script.write_text("import sys, serial, neighbour\nprint(__name__, __file__ == sys.argv[0], sys.argv[1:], neighbour.X)", encoding="utf-8")
rc, out = run([str(py), "-X", "utf8", "-c", "import subprocess,sys,pathlib; from easyfpga.ops.hw import _python_for as p; print(subprocess.run([*p(pathlib.Path(sys.argv[1])),'--port','COM1'],capture_output=True,text=True))", str(script)])
check("test scripts of the user run with it", "__main__ True ['--port', 'COM1'] 5" in out, out)
rc, out = run([str(py), "-c", "import sys; print([p for p in sys.path if not p.lower().startswith(sys.argv[1].lower())])", str(DEST)])
check("no other Python is mixed in", out.strip() == "[]", out)

if "--live" in sys.argv:
    t = time.time()
    rc, out = run([str(py), "-m", "easyfpga", "doctor", "--live"])
    check(f"managed Vivado starts and answers ({time.time() - t:.0f} s)", "echo test: 42" in out, out)
    viv = [x.split(None, 1)[1] for x in run([str(py), "-m", "easyfpga", "doctor"])[1].splitlines() if x.startswith("     20")][0]
    t = time.time()
    gui = subprocess.Popen([str(Path(viv) / "bin" / "vivado.bat"), "-mode", "gui", "-nojournal", "-log", "gui.log"], env=ENV, cwd=T, creationflags=0x08000000)
    code = ("import time,subprocess\nfrom easyfpga.bridge import Session\ns=Session()\nfor k in range(150):\n    i=s.discover()\n    if i: break\n    time.sleep(1)\n"
            "st=s.connect('gui'); print(st['mode'], s.tcl('expr {6*7}'), s.tcl('join [list a \u4e2d\u6587 b] -')); subprocess.run(['taskkill','/f','/t','/pid',str(i[0]['pid'])],capture_output=True)")
    rc, out = run([str(py), "-X", "utf8", "-c", code])
    check(f"Vivado window connects by itself through Vivado_init.tcl ({time.time() - t:.0f} s)", "gui 42 a-中文-b" in out, out + (T / "gui.log").read_text(errors="replace")[-600:] if (T / "gui.log").exists() else out)
    subprocess.run(["taskkill", "/f", "/t", "/pid", str(gui.pid)], capture_output=True)

# ---- update while the old version is running, then with free files
p = subprocess.Popen(want, env=ENV, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(3)
rc, out = bat("安装.bat", SRC, "--quiet")
check("update: a running client is noticed, nothing is broken", rc == 1 and "正在被 AI 客户端使用" in out and py.exists(), out)
rc, out = bat("卸载.bat", DEST, "--quiet")
check("uninstall: a running client is noticed", rc == 1 and py.exists(), out)
p.stdin.close()
p.wait(20)
(DEST / "easyfpga" / "old_file.py").write_text("")
rc, out = bat("安装.bat", SRC, "--quiet")
check("update replaces the old version", rc == 0 and not (DEST / "easyfpga" / "old_file.py").exists() and not DEST.with_name("easy-fpga.old").exists() and not DEST.with_name("easy-fpga.new").exists(), out)
init2 = files["init"][0].read_bytes()
check("update: only one block in Vivado_init.tcl", init2 == init, init2)

# ---- uninstall
rc, out = bat("卸载.bat", SRC, "--quiet")
check("the downloaded folder cannot be uninstalled by mistake", rc == 1 and py.exists(), out)
rc, out = bat("卸载.bat", DEST, "--quiet")
print("\n".join("    | " + x for x in out.splitlines()))
for _ in range(60):
    if not DEST.exists():
        break
    time.sleep(0.5)
check("uninstall removes the program folder", rc == 0 and not DEST.exists(), out)
check("uninstall: Vivado_init.tcl is byte for byte as before", files["init"][0].read_bytes() == files["init"][1], files["init"][0].read_bytes())
cur = json.loads(files["cursor"][0].read_bytes().decode("utf-8-sig"))
check("uninstall: Cursor settings as before", cur == json.loads(files["cursor"][1].decode("utf-8-sig")), cur)
check("uninstall: Codex", b"easy-fpga" not in files["codex"][0].read_bytes() and "[mcp_servers.other]\r\ncommand = \"y\" # 注释".encode() in files["codex"][0].read_bytes(), files["codex"][0].read_bytes())
check("uninstall: no entry, copy or skill left", not registry() and not list(HOME.rglob("*.easy-fpga.*")) and not (HOME / ".claude" / "skills" / "easy-fpga").exists()
      and "easy-fpga" not in files["claude-desktop"][0].read_text() and not (claude and "easy-fpga" in json.loads((HOME / ".claude.json").read_text(encoding="utf-8")).get("mcpServers", {})), [registry(), list(HOME.rglob("*.easy-fpga.*"))])
print(f"\n{'ALL PASSED' if not BAD else 'FAILED: ' + ', '.join(BAD)}")
sys.exit(bool(BAD))
