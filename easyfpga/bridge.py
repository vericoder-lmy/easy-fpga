"""Vivado session management over the EF1 bridge.  MIT License.

Two kinds of sessions share ONE protocol:
  * gui     - a Vivado GUI you opened yourself (bridge auto-started by the
              gui-hook).  The AI edits the project you are looking at.
  * managed - a headless Vivado (batch mode) spawned and supervised by
              easy-fpga.  Crashes are detected and the session is restarted
              with the last project re-opened automatically.
"""
from __future__ import annotations

import atexit
import ctypes
import itertools
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import locator

TCL_DIR = Path(__file__).parent / "tcl"
IS_WIN = sys.platform == "win32"


# ----------------------------------------------------------------- Tcl quoting
_SAFE = re.compile(r"[A-Za-z0-9_\-./:*@+=,<>%]+")


def tq(s) -> str:
    """Quote any Python value as a single Tcl word (no substitution possible)."""
    s = str(s)
    if s == "":
        return "{}"
    if _SAFE.fullmatch(s):
        return s
    return '"' + re.sub(r'([\\"$\[\]])', r"\\\1", s) + '"'


def tpath(p) -> str:
    return tq(str(p).replace("\\", "/"))


def tlist(items) -> str:
    return "[list " + " ".join(tq(i) for i in items) + "]"


# ----------------------------------------------------------------- errors
class BridgeError(RuntimeError):
    pass


class BridgeTimeout(BridgeError):
    pass


class TclError(BridgeError):
    def __init__(self, res: dict, script: str = ""):
        self.res = res
        self.script = script
        msg = res.get("result") or "Tcl error"
        extra = [m for m in res.get("messages", []) if m.startswith(("ERROR", "CRITICAL"))]
        if extra:
            msg += "\n" + "\n".join(extra[-10:])
        super().__init__(msg)


# ----------------------------------------------------------------- utilities
def pid_alive(pid: int) -> bool:
    if not pid:
        return False
    if IS_WIN:
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        h = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def kill_tree(pid: int) -> None:
    if not pid:
        return
    if IS_WIN:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
    else:
        try:
            os.killpg(os.getpgid(pid), 9)
        except Exception:
            try:
                os.kill(pid, 9)
            except Exception:
                pass


# ----------------------------------------------------------------- connection
class Connection:
    def __init__(self, port: int, token: str, timeout: float = 15.0):
        self.port = port
        self.sock = socket.create_connection(("127.0.0.1", int(port)), timeout=timeout)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._ids = itertools.count(1)
        self._buf = b""
        self.broken = False
        self.hello = self.request("AUTH", token, timeout)

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass

    def _recv_until(self, n_or_nl, deadline):
        while True:
            if n_or_nl == "\n":
                i = self._buf.find(b"\n")
                if i >= 0:
                    line, self._buf = self._buf[:i], self._buf[i + 1:]
                    return line
            elif len(self._buf) >= n_or_nl:
                data, self._buf = self._buf[:n_or_nl], self._buf[n_or_nl:]
                return data
            remaining = None if deadline is None else deadline - time.time()
            if remaining is not None and remaining <= 0:
                self.broken = True
                raise BridgeTimeout("Vivado did not answer in time (it may still be running the command)")
            self.sock.settimeout(1.0 if remaining is None else min(1.0, remaining))
            try:
                chunk = self.sock.recv(1 << 20)
            except socket.timeout:
                continue
            if not chunk:
                self.broken = True
                raise ConnectionError("Vivado closed the bridge connection")
            self._buf += chunk

    def request(self, kind: str, payload: str, timeout: float | None):
        if self.broken:
            raise ConnectionError("connection is stale")
        rid = next(self._ids)
        data = payload.encode("utf-8")
        try:
            self.sock.sendall(f"EF1 {rid} {kind} {len(data)}\n".encode() + data)
        except OSError as e:
            self.broken = True
            raise ConnectionError(str(e))
        deadline = None if timeout is None else time.time() + timeout
        hdr = self._recv_until("\n", deadline).decode("ascii", "replace").split()
        if len(hdr) != 4 or hdr[0] != "EF1":
            self.broken = True
            raise BridgeError(f"bad response header {hdr!r}")
        body = self._recv_until(int(hdr[3]), deadline).decode("utf-8", "replace")
        try:
            obj = json.loads(body)
        except json.JSONDecodeError:
            obj = {"ok": False, "result": body}
        if hdr[2] != "OK":
            raise BridgeError(obj.get("error", body))
        return obj


# ----------------------------------------------------------------- session
def lib_version_on_disk() -> str:
    txt = (TCL_DIR / "ef_lib.tcl").read_text(encoding="utf-8")
    m = re.search(r'lib_version "([^"]+)"', txt)
    return m.group(1) if m else "?"


class Session:
    """Thread-safe single Vivado session with auto-connect and recovery."""

    def __init__(self):
        self.lock = threading.RLock()
        self.conn: Connection | None = None
        self.info: dict = {}
        self.mode: str | None = None
        self.proc: subprocess.Popen | None = None
        self.vivado_pid = 0
        self.last_project: str | None = None
        self.prefer_mode = os.environ.get("EASYFPGA_MODE", "auto")  # auto | gui | managed
        self.workdir: Path | None = None
        self.logfile: Path | None = None
        atexit.register(self.stop)

    # ---------------------------------------------------------- discovery
    @staticmethod
    def discover() -> list[dict]:
        out = []
        sess = locator.ef_home() / "sessions"
        if not sess.exists():
            return out
        for f in sess.glob("vivado-*.json"):
            try:
                info = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not pid_alive(info.get("pid", 0)):
                try:
                    f.unlink()
                except Exception:
                    pass
                continue
            info["infofile"] = str(f)
            out.append(info)
        out.sort(key=lambda i: i.get("started", 0), reverse=True)
        return out

    @staticmethod
    def reap_orphans() -> list[int]:
        """Shut down headless Vivados whose easy-fpga server was killed (atexit never ran). The session token proves
        that the process is really ours, so a recycled PID can never be hit. Returns the PIDs shut down."""
        reaped = []
        for f in (locator.ef_home() / "sessions").glob("managed-*.json"):
            m = re.match(r"managed-(\d+)-", f.name)
            if not m or pid_alive(int(m.group(1))):
                continue
            try:
                info = json.loads(f.read_text(encoding="utf-8"))
                if pid_alive(info.get("pid", 0)):
                    conn = Connection(info["port"], info["token"], 10)
                    try:
                        conn.request("EVAL", "catch {close_project}; ::ef::shutdown", 30)
                    finally:
                        conn.close()
                    reaped.append(info["pid"])
            except BridgeTimeout:
                continue  # still busy: leave it alone
            except Exception:
                pass
            try:
                f.unlink()
            except OSError:
                pass
        return reaped

    def _attach(self, info: dict, mode: str):
        conn = Connection(info["port"], info["token"])
        self.conn, self.info, self.mode = conn, info, mode
        self.vivado_pid = conn.hello.get("pid", 0)
        if conn.hello.get("lib_version") != lib_version_on_disk():
            self._raw(f"source {tpath(TCL_DIR / 'ef_lib.tcl')}", 60)

    def connect(self, mode: str | None = None) -> dict:
        with self.lock:
            mode = mode or self.prefer_mode
            if self.conn and not self.conn.broken:
                if mode in ("auto", self.mode):
                    return self.status()
                self.disconnect()
            if mode in ("auto", "gui"):
                for info in self.discover():
                    try:
                        self._attach(info, "gui")
                        return self.status()
                    except Exception:
                        continue
                if mode == "gui":
                    raise BridgeError(
                        "No Vivado GUI with the easy-fpga bridge was found. Open Vivado after running "
                        "`easy-fpga gui-hook install`, or type `source <easy-fpga>/easyfpga/tcl/ef_gui_hook.tcl` "
                        "in the Vivado Tcl console.")
            self._start_managed()
            return self.status()

    def _start_managed(self):
        viv = locator.find()
        self.reap_orphans()
        token = secrets.token_hex(20)
        sid = f"managed-{os.getpid()}-{int(time.time())}"
        home = locator.ef_home()
        infofile = home / "sessions" / f"{sid}.json"
        infofile.parent.mkdir(parents=True, exist_ok=True)
        self.workdir = home / "work" / sid
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.logfile = self.workdir / "vivado.log"
        env = dict(os.environ, EASYFPGA_MANAGED="1")
        fwd = lambda p: str(p).replace("\\", "/")
        cmd = [viv["vivado"], "-mode", "batch", "-nojournal", "-notrace", "-log", fwd(self.logfile),
               "-source", fwd(TCL_DIR / "ef_batch.tcl"), "-tclargs", fwd(infofile), token, fwd(self.logfile)]
        kw = {}
        if IS_WIN:
            kw["creationflags"] = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | NEW_PROCESS_GROUP
        else:
            kw["start_new_session"] = True
        console = open(self.workdir / "console.log", "wb")
        self.proc = subprocess.Popen(cmd, cwd=str(self.workdir), env=env, stdin=subprocess.DEVNULL,
                                     stdout=console, stderr=subprocess.STDOUT, **kw)
        deadline = time.time() + 240
        while time.time() < deadline:
            if infofile.exists():
                try:
                    info = json.loads(infofile.read_text(encoding="utf-8"))
                    info["infofile"] = str(infofile)
                    self._attach(info, "managed")
                    return
                except (json.JSONDecodeError, OSError):
                    pass
            if self.proc.poll() is not None:
                tail = (self.workdir / "console.log").read_text(errors="replace")[-3000:]
                raise BridgeError(f"Vivado exited during start-up (code {self.proc.returncode}).\n{tail}")
            time.sleep(0.5)
        self.stop()
        raise BridgeError("Timed out waiting for Vivado to start (240 s)")

    # ---------------------------------------------------------- evaluation
    def _raw(self, script: str, timeout: float | None) -> dict:
        return self.conn.request("EVAL", script, timeout)

    def eval(self, script: str, timeout: float | None = 600, check: bool = True) -> dict:
        with self.lock:
            if not self.conn or self.conn.broken:
                self._recover()
            try:
                res = self._raw(script, timeout)
            except BridgeTimeout:
                raise
            except (ConnectionError, OSError):
                self._recover()
                res = self._raw(script, timeout)
            if check and not res.get("ok"):
                raise TclError(res, script)
            return res

    def tcl(self, script: str, timeout: float | None = 600) -> str:
        return self.eval(script, timeout)["result"]

    def q(self, script: str, timeout: float | None = 600):
        """Evaluate a ::ef::q_* query and decode its JSON result."""
        r = self.tcl(script, timeout)
        try:
            return json.loads(r)
        except json.JSONDecodeError:
            return r

    def _recover(self):
        info, mode = dict(self.info or {}), self.mode
        was_managed = mode == "managed"
        self.disconnect()
        if info.get("port") and pid_alive(info.get("pid", 0)):
            # same Vivado still alive: re-attach instead of spawning a second one
            try:
                self._attach(info, mode)
                return
            except BridgeTimeout:
                raise BridgeError("Vivado is still busy with a previous long command. Wait and retry, "
                                  "or call vivado_restart to kill it.")
            except Exception:
                if was_managed:
                    kill_tree(info.get("pid", 0))
        self.mode = None
        self.connect("managed" if was_managed else None)
        if self.last_project and self.mode == "managed":
            cur = self._raw("current_project -quiet", 60).get("result", "")
            if not cur and Path(self.last_project).exists():
                self._raw(f"open_project {tpath(self.last_project)}", 600)

    # ---------------------------------------------------------- lifecycle
    def status(self) -> dict:
        if not self.conn or self.conn.broken:
            return {"connected": False, "gui_sessions": len(self.discover())}
        h = self.conn.request("PING", "", 30)
        return {"connected": True, "mode": self.mode, "vivado": h.get("vivado"), "pid": h.get("pid"),
                "project": h.get("project"), "tcl": h.get("tcl"), "lib_version": h.get("lib_version"),
                "logfile": h.get("logfile")}

    def disconnect(self):
        if self.conn:
            self.conn.close()
        self.conn = None

    def stop(self):
        with self.lock:
            if self.mode == "managed":
                try:
                    if self.conn and not self.conn.broken:
                        self.conn.request("EVAL", "catch {close_project}; ::ef::shutdown", 30)
                except Exception:
                    pass
                if self.proc:
                    try:
                        self.proc.wait(20)
                    except Exception:
                        pass
                    if self.proc.poll() is None:
                        kill_tree(self.proc.pid)
                if self.vivado_pid and pid_alive(self.vivado_pid):
                    kill_tree(self.vivado_pid)
                try:
                    Path(self.info.get("infofile", "")).unlink()
                except Exception:
                    pass
            self.disconnect()
            self.mode, self.proc, self.vivado_pid = None, None, 0

    def restart(self) -> dict:
        with self.lock:
            proj = self.last_project
            self.stop()
            self.connect("managed")
            if proj and Path(proj).exists():
                self.eval(f"open_project {tpath(proj)}", 600)
            return self.status()
