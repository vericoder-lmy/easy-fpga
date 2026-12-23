"""Automated verification tests for XCOM Studio core logic, themes, simulators, and UI."""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# The window saves its theme and presets there: never use the settings of the person who runs the tests
_SETTINGS = tempfile.TemporaryDirectory(prefix="xcomtest_")
os.environ["APPDATA"] = _SETTINGS.name

from xcom_studio.protocol import (
    append_checksum,
    checksum_sum8,
    checksum_xor8,
    crc8_maxim,
    crc16_modbus,
    format_hex_bytes,
    format_mixed_dump,
    parse_hex_string,
    parse_waveform_line,
)
from xcom_studio.themes import THEME_IDS, build_stylesheet, get_theme


class TestProtocol(unittest.TestCase):
    def test_hex_roundtrip(self) -> None:
        raw = parse_hex_string("0xAA, 55 01 02 ff")
        self.assertEqual(raw, bytes([0xAA, 0x55, 0x01, 0x02, 0xFF]))
        self.assertEqual(format_hex_bytes(raw), "AA 55 01 02 FF")

    def test_hex_odd_length_raises(self) -> None:
        with self.assertRaises(ValueError):
            parse_hex_string("ABC")

    def test_checksums(self) -> None:
        # Standard Modbus RTU frame: 01 03 00 00 00 02 -> CRC16 = C4 0B
        frame = bytes.fromhex("01 03 00 00 00 02")
        self.assertEqual(crc16_modbus(frame), bytes.fromhex("C4 0B"))
        self.assertEqual(append_checksum(frame, "CRC16-Modbus"), bytes.fromhex("01 03 00 00 00 02 C4 0B"))
        self.assertEqual(checksum_sum8(bytes([0x10, 0x20, 0xF0])), bytes([0x20]))
        self.assertEqual(checksum_xor8(bytes([0xAA, 0x55])), bytes([0xFF]))
        self.assertEqual(len(crc8_maxim(frame)), 1)

    def test_mixed_dump(self) -> None:
        dump = format_mixed_dump(b"Hello\x00World")
        self.assertIn("48 65 6C 6C 6F", dump)
        self.assertIn("Hello.World", dump)

    def test_waveform_parsers(self) -> None:
        self.assertEqual(
            parse_waveform_line("temp:25.4, pwm:60.0, current:-1.25"),
            {"temp": 25.4, "pwm": 60.0, "current": -1.25},
        )
        self.assertEqual(
            parse_waveform_line("1.5, 2.5, -3.5"),
            {"CH1": 1.5, "CH2": 2.5, "CH3": -3.5},
        )
        self.assertEqual(
            parse_waveform_line("d:10.0, 20.5, 30.2"),
            {"CH1": 10.0, "CH2": 20.5, "CH3": 30.2},
        )
        self.assertIsNone(parse_waveform_line("[INFO] Boot complete"))


class TestThemes(unittest.TestCase):
    def test_all_six_themes_valid(self) -> None:
        for tid in THEME_IDS:
            for mode in ("light", "dark"):
                t = get_theme(tid, mode)
                self.assertEqual(t.id, tid)
                self.assertEqual(t.mode, mode)
                qss = build_stylesheet(t)
                self.assertIn(t.bg_window, qss)
                self.assertIn(t.accent_gradient, qss)
                self.assertGreaterEqual(len(t.plot_channels), 6)


class TestGuiAndSimulator(unittest.TestCase):
    def test_mainwindow_and_simulators(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from xcom_studio.serial_engine import SIM_PORT_LOOPBACK, SIM_PORT_WAVEFORM
        from xcom_studio.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        win = MainWindow()
        win.show()
        app.processEvents()

        # Connect Tab 0 to waveform simulator and let it stream real points
        tab0 = win.tabs.widget(0)
        idx = tab0.combo_port.findData(SIM_PORT_WAVEFORM)
        self.assertGreaterEqual(idx, 0)
        tab0.combo_port.setCurrentIndex(idx)
        tab0.toggle_connection()

        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            app.processEvents()
            if len(tab0.waveform.canvas.channels) >= 3 and len(tab0.waveform.canvas.channels["temp"]) >= 5:
                break
            time.sleep(0.02)

        self.assertTrue(tab0.engine.is_connected)
        self.assertGreaterEqual(len(tab0.waveform.canvas.channels), 3)
        self.assertGreater(tab0.rx_bytes, 0)

        # Open a second tab on Loopback simulator and verify TX->RX echo
        tab1 = win.add_session_tab(default_port=SIM_PORT_LOOPBACK)
        tab1.toggle_connection()
        app.processEvents()
        time.sleep(0.08)
        app.processEvents()
        tab1.composer.editor.setPlainText("HELLO_XCOM")
        tab1.composer.trigger_send()

        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            app.processEvents()
            if tab1.tx_bytes > 0 and tab1.rx_bytes > 40:
                break
            time.sleep(0.02)

        self.assertGreater(tab1.tx_bytes, 0)
        self.assertGreater(tab1.rx_bytes, 0)

        # Cycle through all 3 skins x 2 modes to guarantee no stylesheet or icon errors
        for tid in ("claude", "chatgpt", "gemini"):
            for mode in ("light", "dark"):
                win.apply_theme(tid, mode)
                app.processEvents()

        win.close()
        app.processEvents()

    def test_fpga_register_monitor_and_ulbus_sim(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from xcom_studio.fpga_regs import (
            CS_BLOCKS,
            build_default_register_table,
            decode_hw_cfg,
            parse_fpga_response,
        )
        from xcom_studio.serial_engine import SIM_PORT_FPGA
        from xcom_studio.ui.main_window import MainWindow

        # Verify register map counts: CS0..CS6 = 896 RW/SYS regs, CS7 = 128 timeout regs
        regs = build_default_register_table()
        self.assertEqual(len(CS_BLOCKS), 8)
        self.assertEqual(len(regs), 1024)
        self.assertEqual(sum(1 for a in regs if 0x000 <= a <= 0xDFC), 896)
        self.assertEqual(sum(1 for a in regs if 0xE00 <= a <= 0xFFC), 128)
        self.assertEqual(decode_hw_cfg(0x00010880), (1, 8, 128))
        self.assertEqual(parse_fpga_response("55AA0002"), ("VALUE", 0x55AA0002, "55AA0002"))
        self.assertEqual(parse_fpga_response("ERR_RD_TIMEOUT"), ("ERROR", None, "ERR_RD_TIMEOUT"))
        self.assertEqual(parse_fpga_response("OK"), ("OK", None, "OK"))

        app = QApplication.instance() or QApplication([])
        win = MainWindow()
        win.show()
        tab = win.tabs.widget(0)
        idx = tab.combo_port.findData(SIM_PORT_FPGA)
        self.assertGreaterEqual(idx, 0)
        tab.combo_port.setCurrentIndex(idx)
        tab.set_view_mode("fpga")
        tab.toggle_connection()
        deadline_conn = time.monotonic() + 1.0
        while time.monotonic() < deadline_conn and not tab.engine.is_connected:
            app.processEvents()
            time.sleep(0.01)
        self.assertTrue(tab.engine.is_connected)

        # Run built-in one-click self-test (CS0, CS1, CS6 RW + CS7 0xE00 ERR_RD_TIMEOUT)
        tab.fpga_reg.run_selftest()
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline:
            app.processEvents()
            if not tab.fpga_reg._selftest_active and tab.fpga_reg._selftest_results:
                break
            time.sleep(0.02)

        self.assertFalse(tab.fpga_reg._selftest_active)
        self.assertEqual(len(tab.fpga_reg._selftest_results), 9)
        self.assertTrue(all(ok for _, ok, _ in tab.fpga_reg._selftest_results), tab.fpga_reg._selftest_results)
        self.assertEqual(tab.fpga_reg._regs[0x000].value, 0x55AA0002)
        self.assertEqual(tab.fpga_reg._regs[0x1FC].value, 0xA1B2C3D4)
        self.assertEqual(tab.fpga_reg._regs[0xDFC].value, 0x55AA5A5A)
        self.assertEqual(tab.fpga_reg._regs[0xE00].status, "ERR_RD_TIMEOUT")

        # Test continuous live polling
        tab.fpga_reg.toggle_polling()
        t_end = time.monotonic() + 0.6
        while time.monotonic() < t_end:
            app.processEvents()
            time.sleep(0.02)
        self.assertTrue(tab.fpga_reg._polling_active)
        self.assertGreater(tab.rx_bytes, 0)
        tab.fpga_reg.stop_polling()

        win.close()
        app.processEvents()

    def test_terminal_joins_packets_of_one_line(self) -> None:
        from PySide6.QtWidgets import QApplication

        from xcom_studio.ui.terminal_widget import TerminalWidget

        app = QApplication.instance() or QApplication([])
        term = TerminalWidget(get_theme("claude", "dark"))

        def wait(seconds: float) -> None:
            t_end = time.monotonic() + seconds
            while time.monotonic() < t_end:
                app.processEvents()
                time.sleep(0.005)

        # 32 byte packets, as a CH340 delivers them
        text = b"Write + read     10000 x, 0 errors\r\nMultiply in PL   10000 x, 0 errors\r\nPASS\r\n"
        for i in range(0, len(text), 32):
            term.append_rx(text[i:i + 32])
            wait(0.05)
        wait(0.1)
        self.assertEqual([e.data for e in term._entries], text.splitlines(keepends=True))
        self.assertEqual(len(term.view.toPlainText().splitlines()), 3)
        # a prompt without line end still appears, and an answer after a command starts a new entry
        term.append_rx(b"login: ")
        wait(0.25)
        self.assertIn("login:", term.view.toPlainText())
        term.append_tx(b"root\r\n")
        term.append_rx(b"ok\r\n")
        self.assertEqual([e.direction for e in term._entries][-3:], ["RX", "TX", "RX"])
        # HEX mode keeps the packets as they are
        term.set_display_mode("hex")
        term.append_rx(b"\x01\x0a\x02")
        self.assertEqual(term._entries[-1].data, b"\x01\x0a\x02")


if __name__ == "__main__":
    unittest.main()
