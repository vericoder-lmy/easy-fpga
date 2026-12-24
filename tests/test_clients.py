"""Offline tests: settings files of AI clients and Vivado_init.tcl are changed without damage."""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from easyfpga import clients, guihook  # noqa: E402

CMD = [r"C:\Users\张 三\python.exe", "-m", "easyfpga", "serve"]


def test_toml_new_entry():
    for old in ("", 'a = 1', 'a = 1\n', '[x]\nb = "y"\n'):
        new = clients._toml_set(old, CMD)
        assert new.startswith(old) and new.count("[mcp_servers.easy-fpga]") == 1
        assert clients._toml_drop(new).strip() == old.strip()
        if clients.tomllib:
            assert clients.tomllib.loads(new)["mcp_servers"]["easy-fpga"]["command"] == CMD[0]


def test_toml_update_keeps_the_rest():
    old = ('# top\n[mcp_servers."easy-fpga"]\nargs = [ # old\n "-m", "x" ]\ncommand = \'C:\\old.exe\'\nenabled = true\n\n'
           '[mcp_servers.easy-fpga-2]\ncommand = "no"\n\n[mcp_servers.easy-fpga.env]\nK = "v"\n\n[z]\nq = [1,\n 2]\n')
    new = clients._toml_set(old, CMD)
    assert "old.exe" not in new and '"x"' not in new and "enabled = true" in new and 'command = "no"' in new and 'K = "v"' in new
    assert clients._toml_set(new, CMD) == new
    left = clients._toml_drop(new)
    assert "張" not in left and "张" not in left and 'K = "v"' not in left and 'command = "no"' in left and "q = [1,\n 2]" in left and "# top" in left


def test_tcl_word():
    assert guihook.tcl_word(r"C:\a b\x.tcl") == "{C:/a b/x.tcl}"
    w = guihook.tcl_word("C:/张 [三]$/😀.tcl")
    assert w.isascii() and w == '"C:/\\u5f20\\u0020\\u005b\\u4e09\\u005d\\u0024/\\ud83d\\ude00.tcl"', w


def test_hook_round_trip():
    keep = guihook.init_file
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "sub" / "Vivado_init.tcl"
        guihook.init_file = lambda: f
        try:
            assert not guihook.block() and not guihook.remove()
            guihook.install(Path("C:/x"))
            assert guihook.block() and guihook.remove() and not f.exists()  # only our text: the file goes away again
            for old in (b"set a 1", b"set a 1\n", "# 中文\r\nset a 1\r\n".encode("gbk"), b"\n\n# x\n\n"):
                f.write_bytes(old)
                guihook.install(Path("C:/x"))
                once = f.read_bytes()
                guihook.install(Path("C:/x"))
                assert f.read_bytes() == once and once.startswith(old)
                f.write_bytes(once + b"set later 1\n")
                assert guihook.remove() and f.read_bytes() == old + b"set later 1\n"
        finally:
            guihook.init_file = keep


def test_json_is_never_overwritten_when_damaged():
    with tempfile.TemporaryDirectory() as d:
        keep = {k: os.environ.get(k) for k in ("USERPROFILE", "HOME")}
        os.environ["USERPROFILE"] = os.environ["HOME"] = d
        try:
            f = clients.files("cursor")[0]
            f.parent.mkdir()
            for bad in (b"{oops", b"[1]", b'{"mcpServers": []}', "{\"a\": \"中\"}".encode("gbk")):
                f.write_bytes(bad)
                try:
                    clients.register("cursor", CMD)
                    raise AssertionError(bad)
                except clients.ClientError:
                    assert f.read_bytes() == bad
            f.write_bytes(b"")
            clients.register("cursor", CMD)
            assert clients.current("cursor") == [CMD[0]]
            assert not clients.unregister("cursor", Path(r"C:\Users\other")) and clients.current("cursor")
            assert clients.unregister("cursor", Path(CMD[0]).parent) and not clients.current("cursor")
        finally:
            for k, v in keep.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


if __name__ == "__main__":
    for n, t in list(globals().items()):
        if n.startswith("test_"):
            t()
            print("PASS", n)
