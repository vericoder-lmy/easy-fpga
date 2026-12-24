"""Register the MCP server in AI clients: Claude Code, Claude Desktop, Cursor, Codex, Antigravity.  MIT License.

Settings files belong to the user: only our own entry is changed, a copy <file>.easy-fpga.bak is kept, and a file that
cannot be understood is never overwritten."""
from __future__ import annotations

import functools
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import tomllib
except ImportError:  # Python 3.10
    tomllib = None

IS_WIN = sys.platform == "win32"
NAME = "easy-fpga"
CLIENTS = {"claude": "Claude Code", "claude-desktop": "Claude Desktop", "cursor": "Cursor", "codex": "Codex",
           "antigravity": "Antigravity"}


class ClientError(Exception):
    pass


def server_cmd(python: str | Path | None = None) -> list[str]:
    return [str(python or sys.executable), "-m", "easyfpga", "serve"]


def _env(name: str) -> Path | None:
    return Path(os.environ[name]) if os.environ.get(name) else None


@functools.lru_cache(None)
def claude_cli() -> str | None:
    """A claude command that works: on PATH, in its usual folders, or the copy inside the VS Code extension."""
    home, names = Path.home(), ("claude.exe", "claude.cmd") if IS_WIN else ("claude",)
    dirs = [Path(d) for d in os.environ.get("PATH", "").split(os.pathsep) if d] + [home / ".local" / "bin", home / ".claude" / "local"]
    if _env("APPDATA"):
        dirs.append(_env("APPDATA") / "npm")
    spots = [d / n for d in dirs for n in names]
    ext = [p for d in (".vscode", ".vscode-insiders", ".cursor", ".windsurf")
           for p in (home / d / "extensions").glob("anthropic.claude-code-*/resources/native-binary/claude*") if p.suffix in ("", ".exe")]
    for p in dict.fromkeys(map(str, spots + sorted(ext, key=lambda p: p.stat().st_mtime, reverse=True))):
        try:  # left-overs of removed versions exist, so try it
            if os.path.isfile(p) and subprocess.run([p, "--version"], stdin=subprocess.DEVNULL, capture_output=True, timeout=30).returncode == 0:
                return p
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def files(client: str) -> list[Path]:
    """Settings files of a client (Claude Desktop can exist twice: normal version and Microsoft Store version)."""
    home = Path.home()
    if client == "claude":
        return [(_env("CLAUDE_CONFIG_DIR") or home) / ".claude.json"]
    if client == "cursor":
        return [home / ".cursor" / "mcp.json"]
    if client == "codex":
        return [(_env("CODEX_HOME") or home / ".codex") / "config.toml"]
    if client == "antigravity":
        spots = [home / ".gemini" / x / "mcp_config.json" for x in ("antigravity", "config")]
        return [next((x for x in spots if x.exists()), spots[0])]
    if client == "claude-desktop":
        f = "claude_desktop_config.json"
        if not IS_WIN:
            return [home / "Library" / "Application Support" / "Claude" / f]
        normal = (_env("APPDATA") or home / "AppData" / "Roaming") / "Claude"
        store = sorted((_env("LOCALAPPDATA") or home / "AppData" / "Local").glob("Packages/Claude_*/LocalCache/Roaming/Claude"))
        return [d / f for d in store] + ([normal / f] if not store or (normal / f).exists() else [])
    raise ClientError(f"unknown client {client}; known: {', '.join(CLIENTS)}")


def detect() -> list[str]:
    """Clients that seem to be installed for this user."""
    found = []
    for c in CLIENTS:
        if c == "claude":
            ok = bool(claude_cli())
        elif c == "antigravity":
            ok = files(c)[0].exists() or (Path.home() / ".gemini" / "antigravity").is_dir()
        else:
            ok = any(f.parent.is_dir() for f in files(c))
        if ok:
            found.append(c)
    return found


# ---------------------------------------------------------------- files
def _read(f: Path) -> tuple[str, bool]:
    raw = f.read_bytes() if f.exists() else b""
    bom = raw.startswith(b"\xef\xbb\xbf")
    try:
        return raw.decode("utf-8-sig"), bom
    except UnicodeDecodeError as e:
        raise ClientError(f"{f} is not UTF-8 text, nothing was changed ({e})") from None


def _write(f: Path, txt: str, bom: bool) -> None:
    f = f.resolve()  # keeps a link of the user a link
    f.parent.mkdir(parents=True, exist_ok=True)
    if f.exists():
        shutil.copy2(f, f.with_name(f.name + ".easy-fpga.bak"))
    tmp = f.with_name(f.name + ".easy-fpga.tmp")
    tmp.write_bytes((b"\xef\xbb\xbf" if bom else b"") + txt.encode("utf-8"))
    os.replace(tmp, f)


def _json(f: Path) -> tuple[dict, bool]:
    txt, bom = _read(f)
    try:
        cfg = json.loads(txt) if txt.strip() else {}
    except ValueError as e:
        raise ClientError(f"{f} is not valid JSON, nothing was changed ({e})") from None
    if not isinstance(cfg, dict) or not isinstance(cfg.get("mcpServers", {}), dict):
        raise ClientError(f"{f} has an unexpected structure, nothing was changed")
    return cfg, bom


_HEAD = r'^[ \t]*\[[ \t]*mcp_servers[ \t]*\.[ \t]*(?:"easy-fpga"|\'easy-fpga\'|easy-fpga)[ \t]*%s\][^\n]*(?:\n|\Z)'


def _toml_check(f: Path, txt: str) -> dict:
    if not tomllib:
        return {}
    try:
        return tomllib.loads(txt)
    except tomllib.TOMLDecodeError as e:
        raise ClientError(f"{f} is not valid TOML, nothing was changed ({e})") from None


def _section(txt: str, sub: str = "") -> tuple[int, int, int] | None:
    """start of the header, start of the body, end of our TOML table"""
    m = re.search(_HEAD % sub, txt, re.M)
    if not m:
        return None
    n = re.compile(r"^[ \t]*\[", re.M).search(txt, m.end())
    return m.start(), m.end(), n.start() if n else len(txt)


def _toml_set(txt: str, cmd: list[str]) -> str:
    q = lambda s: json.dumps(s, ensure_ascii=False)
    new = f"command = {q(cmd[0])}\nargs = [{', '.join(map(q, cmd[1:]))}]\n"
    s = _section(txt)
    if s:  # keep other settings of the user in this table
        body = re.sub(r"^[ \t]*args[ \t]*=[ \t]*\[.*?\][ \t]*(?:#[^\n]*)?(?:\n|\Z)|^[ \t]*command[ \t]*=[^\n]*(?:\n|\Z)", "", txt[s[1]:s[2]], flags=re.M | re.S)
        return txt[:s[1]] + new + body + txt[s[2]:]
    gap = "" if not txt else "\n" if txt.endswith("\n") else "\n\n"
    return f"{txt}{gap}[mcp_servers.{NAME}]\n{new}startup_timeout_sec = 60\ntool_timeout_sec = 7200\n"


def _toml_drop(txt: str) -> str:
    while s := _section(txt, r"(?:\.[^\]]+)?"):
        txt = txt[:s[0]].rstrip("\n") + ("\n" if txt[:s[0]].strip() else "") + ("\n" if txt[:s[0]].strip() and txt[s[2]:] else "") + txt[s[2]:]
    return txt


# ---------------------------------------------------------------- public
def current(client: str) -> list[str]:
    """Commands that are registered now (user scope)."""
    out = []
    for f in files(client):
        if not f.exists():
            continue
        try:
            if client == "codex":
                txt, _ = _read(f)
                s = _section(txt)
                m = re.search(r'^[ \t]*command[ \t]*=[ \t]*("(?:[^"\\]|\\.)*"|\'[^\']*\')', txt[s[1]:s[2]], re.M) if s else None
                c = (m[1][1:-1] if m[1][0] == "'" else json.loads(m[1])) if m else None
            else:
                c = (_json(f)[0].get("mcpServers", {}).get(NAME) or {}).get("command")
        except (ClientError, ValueError, AttributeError):
            continue
        if c:
            out.append(c)
    return out


def _claude(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([claude_cli(), "mcp", *args], stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)


def register(client: str, cmd: list[str] | None = None, scope: str = "user") -> str:
    """Adds or updates our entry; returns where."""
    cmd = cmd or server_cmd()
    if client == "claude":
        if not claude_cli():
            raise ClientError("claude command not found. By hand: claude mcp add easy-fpga --scope user -- " + subprocess.list2cmdline(cmd))
        _claude("remove", NAME, "--scope", scope)
        r = _claude("add", NAME, "--scope", scope, "--", *cmd)
        if r.returncode:
            raise ClientError("claude mcp add failed: " + (r.stderr or r.stdout).strip()[-400:])
        return f"claude mcp ({scope})"
    done = []
    for f in files(client):
        if client == "codex":
            txt, bom = _read(f)
            crlf = "\r\n" in txt
            _toml_check(f, txt)
            new = _toml_set(txt.replace("\r\n", "\n"), cmd)
            t = _toml_check(f, new)
            if t and t["mcp_servers"][NAME].get("command") != cmd[0]:
                raise ClientError(f"{f}: could not add the entry, nothing was changed")
            _write(f, new.replace("\n", "\r\n") if crlf else new, bom)
        else:
            cfg, bom = _json(f)
            old = cfg.setdefault("mcpServers", {}).get(NAME)
            cfg["mcpServers"][NAME] = {**(old if isinstance(old, dict) else {}), "command": cmd[0], "args": cmd[1:]}
            _write(f, json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", bom)
        done.append(str(f))
    return ", ".join(done)


def unregister(client: str, folder: Path | None = None) -> bool:
    """Removes our entry; with folder only if it starts a program inside this folder."""
    now = current(client)
    inside = lambda c: folder is None or os.path.normcase(os.path.abspath(c)).startswith(os.path.normcase(os.path.abspath(folder)) + os.sep)
    if not any(map(inside, now)):
        return False
    if client == "claude" and claude_cli():
        r = _claude("remove", NAME, "--scope", "user")
        if r.returncode:
            raise ClientError("claude mcp remove failed: " + (r.stderr or r.stdout).strip()[-400:])
        return True
    for f in files(client):
        if not f.exists():
            continue
        if client == "codex":
            txt, bom = _read(f)
            crlf = "\r\n" in txt
            _toml_check(f, txt)
            new = _toml_drop(txt.replace("\r\n", "\n"))
            _toml_check(f, new)
            _write(f, new.replace("\n", "\r\n") if crlf else new, bom)
        else:
            cfg, bom = _json(f)
            e = cfg.get("mcpServers", {}).get(NAME)
            if not isinstance(e, dict) or not inside(e.get("command", "")):
                continue
            del cfg["mcpServers"][NAME]
            _write(f, json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", bom)
        f.resolve().with_name(f.resolve().name + ".easy-fpga.bak").unlink(missing_ok=True)
    return True
