"""Build standalone Windows executable (dist/XCOM-Studio.exe) using PyInstaller."""

from pathlib import Path
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parent


def generate_ico(ico_path: Path) -> None:
    """Render our crisp SVG app icon to a multi-size Windows .ico file using Qt."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtWidgets import QApplication
    from xcom_studio.ui.icons import build_app_icon

    app = QApplication.instance() or QApplication([])
    icon = build_app_icon("#D97757")

    sizes = [16, 32, 48, 64, 128, 256]
    png_blobs = []
    for sz in sizes:
        pm = icon.pixmap(sz, sz)
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        pm.save(buf, "PNG")
        png_blobs.append((sz, bytes(buf.data())))

    # Pack standard PNG-inside-ICO header
    header = struct.pack("<HHH", 0, 1, len(png_blobs))
    dir_entries = b""
    offset = 6 + 16 * len(png_blobs)
    image_data = b""
    for sz, blob in png_blobs:
        w = 0 if sz == 256 else sz
        h = 0 if sz == 256 else sz
        dir_entries += struct.pack("<BBBBHHII", w, h, 0, 0, 1, 32, len(blob), offset)
        image_data += blob
        offset += len(blob)

    ico_path.parent.mkdir(parents=True, exist_ok=True)
    ico_path.write_bytes(header + dir_entries + image_data)
    app.quit()


def build() -> int:
    ico_path = ROOT / "assets" / "xcom_studio.ico"
    print(f"[1/2] Generating Windows icon -> {ico_path}")
    generate_ico(ico_path)

    # Exclude heavy unused Qt modules so the single-file .exe stays lean & fast to launch
    excludes = [
        "PySide6.QtWebEngine",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebChannel",
        "PySide6.QtQuick",
        "PySide6.QtQuickWidgets",
        "PySide6.QtQuick3D",
        "PySide6.QtQml",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "PySide6.Qt3DInput",
        "PySide6.Qt3DLogic",
        "PySide6.Qt3DExtras",
        "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets",
        "PySide6.QtCharts",
        "PySide6.QtDataVisualization",
        "PySide6.QtGraphs",
        "PySide6.QtPdf",
        "PySide6.QtPdfWidgets",
        "PySide6.QtBluetooth",
        "PySide6.QtNfc",
        "PySide6.QtPositioning",
        "PySide6.QtLocation",
        "PySide6.QtSensors",
        "PySide6.QtSql",
        "PySide6.QtTest",
        "PySide6.QtOpenGL",
        "PySide6.QtOpenGLWidgets",
        "PySide6.QtDesigner",
        "PySide6.QtHelp",
        "PySide6.QtRemoteObjects",
        "PySide6.QtScxml",
        "PySide6.QtStateMachine",
        "PySide6.QtTextToSpeech",
        "PySide6.QtSpatialAudio",
        "PySide6.QtHttpServer",
        "PySide6.QtWebSockets",
        "PySide6.QtNetwork",
        "PySide6.QtDBus",
        "PySide6.QtPrintSupport",
        "PySide6.QtConcurrent",
        "PySide6.QtXml",
        "tkinter",
        "unittest",
    ]

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name",
        "XCOM-Studio",
        "--icon",
        str(ico_path),
        "--distpath",
        str(ROOT / "dist"),
        "--workpath",
        str(ROOT / "build"),
        "--specpath",
        str(ROOT),
    ]
    for mod in excludes:
        cmd.extend(["--exclude-module", mod])
    cmd.append(str(ROOT / "main.py"))

    print("[2/2] Running PyInstaller...")
    proc = subprocess.run(cmd, cwd=str(ROOT))
    if proc.returncode == 0:
        exe_path = ROOT / "dist" / "XCOM-Studio.exe"
        size_mb = exe_path.stat().st_size / (1024 * 1024)
        print(f"\nSUCCESS! Standalone executable ready: {exe_path} ({size_mb:.1f} MB)")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(build())
