"""Installer of the Windows package, started by 安装.bat / 卸载.bat with the Python inside the package.  MIT License.

install:   copies this folder to %LOCALAPPDATA%\\Programs\\easy-fpga, connects the AI clients, Vivado GUI hook, checks the result
uninstall: takes back exactly these steps.   No administrator rights, no PATH, no system files."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from easyfpga import __version__, clients, guihook, locator  # noqa: E402

REG = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\easy-fpga"
SKILL = Path.home() / ".claude" / "skills" / "easy-fpga"


class Stop(Exception):
    """ends the installation with a text for the user"""


# ---------------------------------------------------------------- helpers
def ask(text: str, quiet: bool, default: str = "") -> str:
    if quiet:
        return default
    try:
        return input(text).strip().strip('"').strip() or default
    except EOFError:
        return default


def yes(text: str, default: bool = True) -> bool:
    while True:
        a = ask(f"{text} [{'Y/n' if default else 'y/N'}] ", False).lower()
        if a in ("", "y", "n", "yes", "no", "是", "否"):
            return default if not a else a in ("y", "yes", "是")


def in_use(folder: Path) -> list[int]:
    """Processes (not this one) whose program lies in the folder: AI clients keep the server running."""
    import ctypes
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype, k.OpenProcess.argtypes = w.HANDLE, (w.DWORD, w.BOOL, w.DWORD)
    k.QueryFullProcessImageNameW.argtypes = (w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD))
    k.CloseHandle.argtypes = (w.HANDLE,)
    ids, n, out = (w.DWORD * 16384)(), w.DWORD(), []
    k.K32EnumProcesses(ids, ctypes.sizeof(ids), ctypes.byref(n))
    root = os.path.normcase(str(folder)) + os.sep
    for pid in ids[:n.value // 4]:
        h = k.OpenProcess(0x1000, False, pid) if pid not in (0, os.getpid()) else None
        if h:
            buf, size = ctypes.create_unicode_buffer(32768), w.DWORD(32768)
            if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) and os.path.normcase(buf.value).startswith(root):
                out.append(pid)
            k.CloseHandle(h)
    return out


def wait_free(folder: Path, quiet: bool) -> None:
    while folder.exists() and (p := in_use(folder)):
        text = f"easy-fpga 正在被 AI 客户端使用（{len(p)} 个进程）。请先退出 Claude / Cursor 等 AI 客户端"
        if quiet:
            raise Stop(text + "，再重新运行。")
        ask(text + "，然后按回车重试。", False)


def retry(f, *a):
    """virus scanners hold new files for a moment"""
    for k in range(20):
        try:
            return f(*a)
        except PermissionError:
            if k == 19:
                raise
            time.sleep(0.5)


def ours(d: Path) -> bool:
    return (d / "installer.py").is_file() and (d / "easyfpga" / "__init__.py").is_file()


def handshake(py: Path) -> int:
    """Starts the installed server like an AI client does; returns the number of tools."""
    p = subprocess.Popen(clients.server_cmd(py), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd=Path.home())
    say = lambda **m: (p.stdin.write((json.dumps({"jsonrpc": "2.0", **m}) + "\n").encode()), p.stdin.flush())
    try:
        say(id=1, method="initialize", params={"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "installer", "version": __version__}})
        n = 0
        for line in p.stdout:
            m = json.loads(line)
            if m.get("id") == 1:
                say(method="notifications/initialized")
                say(id=2, method="tools/list", params={})
            elif m.get("id") == 2:
                n = len(m["result"]["tools"])
                break
        return n
    except (OSError, ValueError, KeyError):
        return 0
    finally:
        p.stdin.close()
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()


# ---------------------------------------------------------------- install
def copy_files(dest: Path, quiet: bool) -> None:
    if dest == HERE:  # started inside the installed folder: repair the settings only
        return
    if dest.exists() and not ours(dest) and any(dest.iterdir()):
        raise Stop(f"{dest} 里已经有别的文件，请换一个文件夹。")
    new, old = dest.with_name(dest.name + ".new"), dest.with_name(dest.name + ".old")
    for d in (new, old):
        if d.exists():
            retry(shutil.rmtree, d)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(HERE, new, ignore=shutil.ignore_patterns("__pycache__"))
    wait_free(dest, quiet)
    if dest.exists():
        retry(os.rename, dest, old)
    try:
        retry(os.rename, new, dest)
    except OSError:
        if old.exists():
            os.rename(old, dest)
        raise
    shutil.rmtree(old, ignore_errors=True)


def find_vivado(given: str, quiet: bool) -> str:
    """Text for the plan; asks for the folder if Vivado is not found."""
    def use(p: str) -> bool:
        root = next((r for q in [p, *sorted(map(str, Path(p).glob("*")), reverse=True), *sorted(map(str, Path(p).glob("Vivado/*")), reverse=True)] if (r := locator._root_from_any(q))), None) if p and Path(p).exists() else None
        if root:
            locator.save_config({**locator.load_config(), "vivado": str(root)})
        return bool(root)
    if given and not use(given):
        raise Stop(f"{given} 不是 Vivado 的安装文件夹。")
    while not locator.candidates():
        p = ask("没有自动找到 Vivado。请输入它的文件夹，例如 D:\\Xilinx\\Vivado\\2022.1（直接回车 = 以后再说）：", quiet)
        if not p:
            return "没有找到，安装后请先装 Vivado 或重新运行安装"
        if not use(p):
            print("  这里没有 bin\\vivado.bat，请再检查一下。")
    r = locator.find()
    return f"{r['version']}  {r['root']}"


def add_registry(dest: Path) -> None:
    import winreg
    size = sum(f.stat().st_size for f in dest.rglob("*") if f.is_file()) // 1024
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, REG, 0, winreg.KEY_WRITE) as k:
        for n, v in {"DisplayName": "easy-fpga", "DisplayVersion": __version__, "Publisher": "easy-fpga (open source, MIT)", "InstallLocation": str(dest),
                     "URLInfoAbout": "https://github.com/vericoder-lmy/easy-fpga",
                     "UninstallString": f'"{dest / "python" / "python.exe"}" -X utf8 "{dest / "installer.py"}" uninstall'}.items():
            winreg.SetValueEx(k, n, 0, winreg.REG_SZ, v)
        for n, v in {"NoModify": 1, "NoRepair": 1, "EstimatedSize": size}.items():
            winreg.SetValueEx(k, n, 0, winreg.REG_DWORD, v)


def install(a) -> int:
    print(f"\neasy-fpga {__version__} 安装\n" + "=" * 40)
    base = Path(a.dest) if a.dest else Path(os.environ["LOCALAPPDATA"]) / "Programs"
    found = clients.detect()
    chosen = found if a.clients == "auto" else [c for c in a.clients.split(",") if c and c != "none"]
    if bad := [c for c in chosen if c not in clients.CLIENTS]:
        raise Stop(f"不认识的客户端：{', '.join(bad)}。可选：{', '.join(clients.CLIENTS)}")
    hook = not a.no_hook
    viv = find_vivado(a.vivado, a.quiet)
    names = lambda l: "、".join(clients.CLIENTS[c] for c in l) or "没有找到，稍后手动添加（见 使用说明.txt）"
    where = lambda b: b if b.name.lower() == "easy-fpga" else b / "easy-fpga"
    print(f"将要做的事（不需要管理员权限，随时可以卸载）：\n"
          f"  1. 程序放到    {where(base)}\n"
          f"  2. 使用 Vivado {viv}\n"
          f"  3. 接到 AI     {names(chosen)}\n"
          f"  4. Vivado 窗口 {'以后打开的 Vivado 自动接入 AI，它的操作你能实时看到（在 Vivado_init.tcl 里加一小段）' if hook else '不改'}\n")
    if not a.quiet and ask("按回车开始安装；输入 c 逐项选择；关闭窗口 = 取消：", False).lower() == "c":
        base = Path(ask(f"  安装位置（回车 = {where(base)}）：", False, str(base)))
        chosen = [c for c in found if yes(f"  接到 {clients.CLIENTS[c]}？")]
        hook = yes("  以后打开的 Vivado 窗口自动接入 AI？")
    dest = where(base.expanduser().resolve())
    if dest != HERE and HERE.is_relative_to(dest):
        raise Stop("安装位置不能是安装包自己所在的文件夹。")

    print("\n[1/4] 复制文件 ...", flush=True)
    copy_files(dest, a.quiet)
    py = dest / "python" / "python.exe"
    print("[2/4] 检查程序 ...", flush=True)
    n = handshake(py)
    if not n:
        raise Stop(f"程序已复制，但是没有启动成功。请把这个窗口的内容和下面命令的输出发给作者：\n\"{dest / 'easy-fpga.cmd'}\" doctor")
    print(f"      正常，{n} 个工具")
    print("[3/4] 接到 AI 客户端 ...", flush=True)
    problems = []
    for c in chosen:
        try:
            clients.register(c, clients.server_cmd(py))
            print(f"      {clients.CLIENTS[c]}  完成")
        except (clients.ClientError, OSError, subprocess.SubprocessError) as e:
            problems.append(clients.CLIENTS[c])
            print(f"      {clients.CLIENTS[c]}  没有成功：{e}")
    if "claude" in chosen and not a.no_skill:
        shutil.rmtree(SKILL, ignore_errors=True)
        shutil.copytree(dest / "skills" / "easy-fpga", SKILL)
        print("      Claude Code 使用指南  完成")
    print("[4/4] Vivado 窗口接入 ...", flush=True)
    if hook:
        print(f"      完成：{guihook.install(dest / 'easyfpga' / 'tcl')}")
    else:
        print("      跳过")
    (dest / "mcp.json").write_text(json.dumps({"mcpServers": {clients.NAME: {"command": str(py), "args": clients.server_cmd(py)[1:]}}}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    add_registry(dest)

    if not a.quiet and locator.candidates() and yes("\n要不要现在启动一次 Vivado，测试能不能连上？大约一分钟", False):
        r = subprocess.run([str(py), "-m", "easyfpga", "doctor", "--live"], capture_output=True, text=True, encoding="utf-8", errors="replace", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        print("      连接成功" if "echo test: 42" in r.stdout else "      没有连上：\n" + r.stdout[-1500:])
    print("\n" + "=" * 40 + "\n安装完成。" + (f"（{'、'.join(problems)} 需要手动添加，见 使用说明.txt）" if problems else ""))
    print("下一步：退出并重新打开 AI 客户端，然后对它说：\n\n    用 easy-fpga 检查一下 Vivado 的状态\n")
    print("卸载：Windows 设置 → 应用 → easy-fpga，或者双击安装文件夹里的 卸载.bat")
    return 0


# ---------------------------------------------------------------- uninstall
def uninstall(a) -> int:
    dest = HERE
    print(f"\neasy-fpga {__version__} 卸载\n" + "=" * 40 + f"\n{dest}\n")
    if (dest / "python" / "python313._pth").exists() and not (dest / "mcp.json").exists():
        raise Stop("这里是下载的安装包，不是安装好的程序。请从 Windows 设置 → 应用 里卸载，或者运行安装文件夹里的 卸载.bat。")
    if not a.quiet and not yes("确定卸载？Vivado、你的工程和 AI 客户端不受影响", True):
        return 1
    wait_free(dest, a.quiet)
    for c in clients.CLIENTS:
        try:
            if clients.unregister(c, dest):
                print(f"  已从 {clients.CLIENTS[c]} 移除")
        except (clients.ClientError, OSError, subprocess.SubprocessError) as e:
            print(f"  {clients.CLIENTS[c]} 没有移除，请在它的 MCP 设置里手动删掉 easy-fpga：{e}")
    if guihook.tcl_word(dest / "easyfpga" / "tcl" / "ef_gui_hook.tcl") in guihook.block() and guihook.remove():
        print("  已删除 Vivado_init.tcl 里加的那一段")
    if (SKILL / "SKILL.md").exists() and (SKILL / "SKILL.md").read_bytes() == (dest / "skills" / "easy-fpga" / "SKILL.md").read_bytes():
        shutil.rmtree(SKILL, ignore_errors=True)
        print("  已删除 Claude Code 使用指南")
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG) as k:
            mine = os.path.normcase(winreg.QueryValueEx(k, "InstallLocation")[0]) == os.path.normcase(str(dest))
        if mine:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, REG)
    except OSError:
        pass
    print(f"\n卸载完成，程序文件夹会在这个窗口关闭后自动删除。\n设置、板卡档案和日志还留在 {locator.ef_home()}，不需要的话可以自己删除。")
    ask("按回车关闭。", a.quiet)
    # this Python lies in the folder: a separate process deletes it as soon as this one has ended
    d = str(dest)
    subprocess.Popen(f'cmd.exe /d /c "for /l %i in (1,1,20) do @(ping -n 2 127.0.0.1 >nul & rmdir /s /q "{d}" 2>nul & if not exist "{d}" exit)"',
                     cwd=os.environ.get("TEMP") or os.environ["SystemRoot"], creationflags=0x08000000 | 0x00000200)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("action", nargs="?", default="install", choices=["install", "uninstall"])
    ap.add_argument("--quiet", action="store_true", help="no questions")
    ap.add_argument("--dest", default="", help="folder for the program")
    ap.add_argument("--vivado", default="", help="folder of Vivado, e.g. D:\\Xilinx\\Vivado\\2022.1")
    ap.add_argument("--clients", default="auto", help="auto, none or a list: " + ",".join(clients.CLIENTS))
    ap.add_argument("--no-hook", action="store_true", help="do not touch Vivado_init.tcl")
    ap.add_argument("--no-skill", action="store_true", help="do not install the Claude Code skill")
    a = ap.parse_args()
    try:
        rc = (install if a.action == "install" else uninstall)(a)
    except Stop as e:
        print(f"\n没有完成：{e}")
        rc = 1
    except KeyboardInterrupt:
        print("\n已取消。")
        rc = 1
    except Exception:
        traceback.print_exc()
        print("\n没有完成。请把上面的内容截图发到 https://github.com/vericoder-lmy/easy-fpga/issues")
        rc = 1
    if a.action == "install" or rc:
        ask("\n按回车关闭。", a.quiet)
    return rc


if __name__ == "__main__":
    sys.exit(main())
