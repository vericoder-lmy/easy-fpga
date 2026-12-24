"""Builds dist/easy-fpga-windows.zip: the tool + the official embeddable Python + all packages, so that the user needs no Python.

    python packaging/windows/build.py            build the zip
    python packaging/windows/build.py --lock     first write requirements.txt again with the newest package versions
Needs Windows, a Python with pip and internet access. Downloads are kept in build/pkg.   MIT License."""
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
WORK = ROOT / "build" / "pkg"
PY, PY_SHA = "3.13.17", "9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38"  # = sha256 in the official .spdx.json
WANTED = ["mcp>=1.2.0,<2", "anyio>=4", "pyserial>=3.5"]  # = pyproject.toml with [serial]
LOCK = HERE / "requirements.txt"
APP = WORK / "easy-fpga"
RUN_PIP = "import sys; sys.path.insert(0, sys.argv.pop(1)); from pip._internal.cli.main import main; sys.exit(main())"


def python() -> Path:
    """Official embeddable Python of python.org, checked, with its search path set to our folders."""
    z = WORK / f"python-{PY}-embed-amd64.zip"
    if not z.exists():
        print("download", z.name)
        z.write_bytes(urllib.request.urlopen(f"https://www.python.org/ftp/python/{PY}/{z.name}", timeout=120).read())
    if hashlib.sha256(z.read_bytes()).hexdigest() != PY_SHA:
        sys.exit(f"{z}: wrong checksum")
    d = APP / "python"
    zipfile.ZipFile(z).extractall(d)
    tag = "python" + "".join(PY.split(".")[:2])
    # only these folders are searched: a Python, PYTHONPATH or packages of the user cannot disturb the tool
    (d / f"{tag}._pth").write_text(f"{tag}.zip\n.\nLib\\site-packages\n..\nimport site\n", encoding="ascii")
    return d / "python.exe"


def pip(exe: Path, *args):
    import pip as p
    subprocess.run([str(exe), "-X", "utf8", "-c", RUN_PIP, str(Path(p.__file__).parent.parent), *args], check=True)


def lock(exe: Path):
    rep = WORK / "report.json"
    pip(exe, "install", "--quiet", "--dry-run", "--ignore-installed", "--only-binary", ":all:", "--report", str(rep), *WANTED)
    lines = []
    for x in json.loads(rep.read_text(encoding="utf-8"))["install"]:
        m, h = x["metadata"], x["download_info"]["archive_info"]["hashes"]["sha256"]
        lines.append(f"{m['name'].lower()}=={m['version']} --hash=sha256:{h}")
    LOCK.write_text("# Packages of the Windows installer, written by build.py --lock\n" + "\n".join(sorted(lines)) + "\n", encoding="utf-8")
    print(LOCK.name, len(lines), "packages")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lock", action="store_true")
    a = ap.parse_args()
    version = re.search(r'__version__\s*=\s*"([^"]+)"', (ROOT / "easyfpga" / "__init__.py").read_text(encoding="utf-8"))[1]
    if f'version = "{version}"' not in (ROOT / "pyproject.toml").read_text(encoding="utf-8"):
        sys.exit("version of pyproject.toml and easyfpga/__init__.py differ")
    WORK.mkdir(parents=True, exist_ok=True)
    if APP.exists():
        shutil.rmtree(APP)
    exe = python()
    if a.lock:
        lock(exe)
    site = exe.parent / "Lib" / "site-packages"
    pip(exe, "install", "--quiet", "--no-compile", "--only-binary", ":all:", "--require-hashes", "--no-deps", "-r", str(LOCK), "--target", str(site))
    shutil.rmtree(site / "bin", ignore_errors=True)  # command wrappers with paths of this computer
    for x in ("pythonwin", "PyWin32.chm", "win32/Demos", "win32/test", "win32com/demos", "win32com/test"):  # not used
        p = site / x
        if p.is_dir():
            shutil.rmtree(p)
        else:
            p.unlink(missing_ok=True)
    skip = shutil.ignore_patterns("__pycache__", "*.pyc")
    shutil.copytree(ROOT / "easyfpga", APP / "easyfpga", ignore=skip)
    shutil.copytree(ROOT / "skills", APP / "skills", ignore=skip)
    shutil.copy2(ROOT / "LICENSE", APP)
    for f in ("installer.py", "安装.bat", "卸载.bat", "easy-fpga.cmd", "使用说明.txt"):
        t = (HERE / f).read_text(encoding="utf-8").replace("@VERSION@", version)
        if not f.endswith(".py"):
            t = t.replace("\n", "\r\n")
        (APP / f).write_bytes(t.encode("utf-8-sig" if f.endswith(".txt") else "utf-8"))
    out = ROOT / "dist" / "easy-fpga-windows.zip"
    out.parent.mkdir(exist_ok=True)
    files = sorted(p for p in APP.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p in files:
            z.write(p, f"easy-fpga/{p.relative_to(APP).as_posix()}")
    print(f"{out.name}  v{version}  {len(files)} files  {out.stat().st_size / 1e6:.1f} MB (unpacked {sum(p.stat().st_size for p in files) / 1e6:.0f} MB)")
    print("sha256", hashlib.sha256(out.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
