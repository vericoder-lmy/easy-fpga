"""Serial port engine with real PySerial worker, built-in virtual simulators, USB hot-plug watcher, and auto-reconnect."""

from dataclasses import dataclass
import math
import queue
import random
import time
from typing import List, Optional

from PySide6.QtCore import QObject, QThread, QTimer, Signal
import serial
import serial.tools.list_ports

from .protocol import format_hex_bytes


SIM_PORT_FPGA = "SIM://FPGA-ULBUS"
SIM_PORT_WAVEFORM = "SIM://SENSOR-WAVE"
SIM_PORT_AT_LOG = "SIM://EMBEDDED-AT"
SIM_PORT_LOOPBACK = "SIM://LOOPBACK"

VIRTUAL_PORTS = [
    (SIM_PORT_FPGA, "[SIM] FPGA 寄存器总线模拟器 (CS0~CS6 896×32b + CS7超时)"),
    (SIM_PORT_WAVEFORM, "[SIM] 多通道传感器波形模拟 (20Hz 实时曲线 + 指令控制)"),
    (SIM_PORT_AT_LOG, "[SIM] 嵌入式启动日志 & AT 指令模拟器"),
    (SIM_PORT_LOOPBACK, "[SIM] 虚拟回环测试 (发送即回显，测 HEX/CRC/文件)"),
]


@dataclass
class SerialConfig:
    port: str = SIM_PORT_WAVEFORM
    baudrate: int = 115200
    bytesize: int = 8
    stopbits: float = 1.0
    parity: str = "N"  # N, E, O, M, S
    flow_control: str = "None"  # None, RTS/CTS, XON/XOFF
    dtr: bool = True
    rts: bool = False
    auto_reconnect: bool = True


@dataclass
class PortInfo:
    device: str
    label: str
    is_virtual: bool = False
    hwid: str = ""


def list_all_ports() -> List[PortInfo]:
    """Return physical COM ports + built-in virtual simulator ports."""
    items: List[PortInfo] = []
    try:
        ports = sorted(serial.tools.list_ports.comports(), key=lambda p: p.device)
        for p in ports:
            desc = p.description or p.device
            if p.device not in desc:
                label = f"{p.device}  —  {desc}"
            else:
                label = desc
            items.append(PortInfo(device=p.device, label=label, is_virtual=False, hwid=p.hwid or ""))
    except Exception:
        pass

    for dev, desc in VIRTUAL_PORTS:
        items.append(PortInfo(device=dev, label=desc, is_virtual=True, hwid="VIRTUAL"))

    return items


class PortWatcher(QObject):
    """Polls system COM ports periodically to emit hot-plug add/remove notifications."""

    ports_changed = Signal(list)  # List[PortInfo]
    port_plugged = Signal(str)
    port_unplugged = Signal(str)

    def __init__(self, interval_ms: int = 1200, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._last_physical: set[str] = set()
        self._timer = QTimer(self)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self.scan_now)
        self._initialized = False

    def start(self) -> None:
        self.scan_now()
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def scan_now(self) -> List[PortInfo]:
        all_ports = list_all_ports()
        current_physical = {p.device for p in all_ports if not p.is_virtual}
        if not self._initialized:
            self._last_physical = current_physical
            self._initialized = True
            self.ports_changed.emit(all_ports)
            return all_ports

        if current_physical != self._last_physical:
            added = current_physical - self._last_physical
            removed = self._last_physical - current_physical
            self._last_physical = current_physical
            for dev in sorted(added):
                self.port_plugged.emit(dev)
            for dev in sorted(removed):
                self.port_unplugged.emit(dev)
            self.ports_changed.emit(all_ports)
        return all_ports


class _SerialWorker(QThread):
    """Background I/O worker for either real PySerial ports or built-in virtual simulators."""

    data_received = Signal(bytes)
    data_sent = Signal(bytes)
    connected = Signal(str)
    disconnected = Signal(str)
    error_occurred = Signal(str)
    connection_lost = Signal(str)

    def __init__(self, config: SerialConfig, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.config = config
        self._tx_queue: queue.Queue[bytes] = queue.Queue()
        self._running = True
        self._serial: Optional[serial.Serial] = None
        self._dtr_state = config.dtr
        self._rts_state = config.rts

    def enqueue_tx(self, payload: bytes) -> None:
        if payload:
            self._tx_queue.put(payload)

    def set_dtr(self, value: bool) -> None:
        self._dtr_state = value
        if self._serial and self._serial.is_open:
            try:
                self._serial.dtr = value
            except Exception:
                pass

    def set_rts(self, value: bool) -> None:
        self._rts_state = value
        if self._serial and self._serial.is_open:
            try:
                self._serial.rts = value
            except Exception:
                pass

    def stop_worker(self) -> None:
        self._running = False

    def run(self) -> None:
        if self.config.port.startswith("SIM://"):
            self._run_simulator()
        else:
            self._run_real_serial()

    def _run_real_serial(self) -> None:
        stopbits_map = {
            1.0: serial.STOPBITS_ONE,
            1.5: serial.STOPBITS_ONE_POINT_FIVE,
            2.0: serial.STOPBITS_TWO,
        }
        bytesize_map = {
            5: serial.FIVEBITS,
            6: serial.SIXBITS,
            7: serial.SEVENBITS,
            8: serial.EIGHTBITS,
        }
        try:
            ser = serial.Serial()
            ser.port = self.config.port
            ser.baudrate = self.config.baudrate
            ser.bytesize = bytesize_map.get(self.config.bytesize, serial.EIGHTBITS)
            ser.stopbits = stopbits_map.get(self.config.stopbits, serial.STOPBITS_ONE)
            ser.parity = self.config.parity
            ser.timeout = 0.02
            ser.write_timeout = 0.5
            ser.rtscts = self.config.flow_control == "RTS/CTS"
            ser.xonxoff = self.config.flow_control == "XON/XOFF"
            ser.open()
            try:
                ser.dtr = self._dtr_state
                ser.rts = self._rts_state
            except Exception:
                pass
            self._serial = ser
            self.connected.emit(self.config.port)
        except Exception as exc:
            self.error_occurred.emit(f"打开串口 {self.config.port} 失败: {exc}")
            self.disconnected.emit(self.config.port)
            return

        lost = False
        try:
            while self._running and self._serial and self._serial.is_open:
                # Drain TX queue
                while not self._tx_queue.empty():
                    try:
                        chunk = self._tx_queue.get_nowait()
                    except queue.Empty:
                        break
                    self._serial.write(chunk)
                    self.data_sent.emit(chunk)

                # Read RX
                waiting = self._serial.in_waiting
                if waiting > 0:
                    data = self._serial.read(min(waiting, 4096))
                    if data:
                        self.data_received.emit(data)
                else:
                    # Short blocking read catches surprise USB unplug promptly
                    data = self._serial.read(1)
                    if data:
                        extra = self._serial.in_waiting
                        if extra > 0:
                            data += self._serial.read(min(extra, 4095))
                        self.data_received.emit(data)
        except (serial.SerialException, OSError) as exc:
            if self._running:
                lost = True
                self.error_occurred.emit(f"串口 {self.config.port} 连接中断: {exc}")
        finally:
            if self._serial:
                try:
                    self._serial.close()
                except Exception:
                    pass
                self._serial = None
            if lost:
                self.connection_lost.emit(self.config.port)
            else:
                self.disconnected.emit(self.config.port)

    def _run_simulator(self) -> None:
        port = self.config.port
        self.connected.emit(port)
        t0 = time.monotonic()
        sim_rate_hz = 20.0
        sim_streaming = True
        last_emit = 0.0
        step = 0
        # Virtual FPGA ULBUS memory: CS0..CS6 populated (0x000..0xDFC), CS7 (0xE00..0xFFC) unpopulated
        fpga_mem: dict[int, int] = {
            0x004: 0x12345678,
            0x008: 0x00000000,
            0x014: 0xCAFEBABE,
            0x200: 0x00000001,
            0x204: 0x00001000,
            0x400: 0xA5A55A5A,
        }
        fpga_rx_buf = ""

        if port == SIM_PORT_AT_LOG:
            boot_lines = [
                b"\r\n[INFO] XCOM-Studio Virtual MCU Bootloader v2.4\r\n",
                b"[INFO] SoC: Cortex-M7 @ 480MHz | UART1 115200 8N1\r\n",
                b"[OK]   DMA RingBuffer initialized (4096 bytes)\r\n",
                b"[WARN] External Flash not mounted, using internal SRAM\r\n",
                b"[OK]   Ready. Type AT, AT+VER?, AT+STATUS?, HELP, or send HEX.\r\n",
            ]
            for line in boot_lines:
                if not self._running:
                    break
                self.data_received.emit(line)
                time.sleep(0.08)
        elif port == SIM_PORT_WAVEFORM:
            self.data_received.emit(
                b"[INFO] Virtual Sensor Telemetry started (20Hz). Commands: STOP, START, RATE <1-50>, PING\r\n"
            )
        elif port == SIM_PORT_LOOPBACK:
            self.data_received.emit(
                b"[INFO] Virtual Loopback ready. Any ASCII or HEX packet sent will be echoed back.\r\n"
            )

        while self._running:
            # Process outgoing packets
            while not self._tx_queue.empty():
                try:
                    chunk = self._tx_queue.get_nowait()
                except queue.Empty:
                    break
                self.data_sent.emit(chunk)

                if port == SIM_PORT_FPGA:
                    fpga_rx_buf += chunk.decode("ascii", errors="ignore")
                    while "\n" in fpga_rx_buf or "\r" in fpga_rx_buf:
                        # Split on first CR or LF
                        sep_idx = min(
                            [i for i in (fpga_rx_buf.find("\n"), fpga_rx_buf.find("\r")) if i >= 0]
                        )
                        line = fpga_rx_buf[:sep_idx].strip()
                        fpga_rx_buf = fpga_rx_buf[sep_idx + 1 :].lstrip("\r\n")
                        if line:
                            rsp = self._handle_fpga_ulbus_cmd(line, fpga_mem, t0)
                            self.data_received.emit(rsp)
                elif port == SIM_PORT_LOOPBACK:
                    time.sleep(0.008)
                    self.data_received.emit(chunk)
                elif port == SIM_PORT_AT_LOG:
                    self._handle_at_sim_tx(chunk)
                elif port == SIM_PORT_WAVEFORM:
                    cmd = chunk.decode("utf-8", errors="ignore").strip().upper()
                    if cmd == "STOP":
                        sim_streaming = False
                        self.data_received.emit(b"[OK] Telemetry paused\r\n")
                    elif cmd == "START":
                        sim_streaming = True
                        self.data_received.emit(b"[OK] Telemetry resumed\r\n")
                    elif cmd == "PING" or cmd == "AT":
                        self.data_received.emit(b"[OK] PONG\r\n")
                    elif cmd.startswith("RATE"):
                        parts = cmd.split()
                        if len(parts) == 2:
                            try:
                                val = max(1.0, min(60.0, float(parts[1])))
                                sim_rate_hz = val
                                self.data_received.emit(f"[OK] Telemetry rate set to {val:.0f} Hz\r\n".encode())
                            except ValueError:
                                self.data_received.emit(b"[ERROR] Invalid rate value\r\n")
                    else:
                        self.data_received.emit(f"[OK] Echo: {cmd}\r\n".encode())

            # Emit periodic telemetry for waveform simulator
            now = time.monotonic()
            if port == SIM_PORT_WAVEFORM and sim_streaming:
                period = 1.0 / max(sim_rate_hz, 1.0)
                if now - last_emit >= period:
                    last_emit = now
                    dt = now - t0
                    temp = 26.5 + 3.2 * math.sin(dt * 1.1) + random.uniform(-0.18, 0.18)
                    pwm = 50.0 + 28.0 * math.sin(dt * 2.4 + 0.6)
                    curr = 12.0 + 6.5 * math.cos(dt * 1.7) + 1.5 * math.sin(dt * 5.2)
                    line = f"temp:{temp:.2f}, pwm:{pwm:.2f}, current:{curr:.2f}\r\n"
                    self.data_received.emit(line.encode("utf-8"))
                    step += 1
            elif port == SIM_PORT_AT_LOG and now - last_emit >= 3.5:
                last_emit = now
                step += 1
                if step % 4 == 0:
                    self.data_received.emit(
                        f"[WARN] Heartbeat #{step}: VBUS ripple {random.uniform(35, 62):.1f} mV\r\n".encode()
                    )
                else:
                    self.data_received.emit(
                        f"[INFO] Heartbeat #{step}: temp:{28.0 + random.uniform(-0.8, 0.8):.2f}, vcc:{3.30 + random.uniform(-0.02, 0.02):.3f}\r\n".encode()
                    )

            time.sleep(0.002 if port == SIM_PORT_FPGA else 0.01)

        self.disconnected.emit(port)

    @staticmethod
    def _handle_fpga_ulbus_cmd(line: str, mem: dict[int, int], t0: float) -> bytes:
        """Emulate uart_reg_debug RTL (CS_CFG_MODE=1: CS0..CS6 populated, CS7 timeout)."""
        parts = line.split()
        if not parts:
            return b"ERR_CMD\r\n"
        op = parts[0].lower()
        if op == "rd" and len(parts) == 2:
            try:
                addr = int(parts[1], 16)
            except ValueError:
                return b"ERR_CMD\r\n"
            if addr & 0x3:
                return b"ERR_ADDR_ALIGN\r\n"
            if addr >= 0x1000:
                return b"ERR_ADDR_RANGE\r\n"
            if addr >= 0xE00:
                return b"ERR_RD_TIMEOUT\r\n"
            uptime = int(time.monotonic() - t0) & 0xFFFF
            if addr == 0x000:
                val = 0x55AA0002
            elif addr == 0x00C:
                led = mem.get(0x008, 0) & 0x3
                hb = (int((time.monotonic() - t0) * 2) & 1)
                val = (uptime << 16) | (led << 4) | hb
            elif addr == 0x010:
                val = 0x00010880  # CS_CFG_MODE=1, CS_NUM=8, REG_NUM=128
            elif addr == 0x200:
                # Dynamic live counter in CS1 to demonstrate live change highlight
                val = (mem.get(0x200, 0) + int((time.monotonic() - t0) * 5)) & 0xFFFFFFFF
            else:
                val = mem.get(addr, 0)
            return f"{val:08X}\r\n".encode("ascii")

        if op == "wr" and len(parts) == 3:
            try:
                addr = int(parts[1], 16)
                val = int(parts[2], 16) & 0xFFFFFFFF
            except ValueError:
                return b"ERR_CMD\r\n"
            if addr & 0x3:
                return b"ERR_ADDR_ALIGN\r\n"
            if addr >= 0x1000:
                return b"ERR_ADDR_RANGE\r\n"
            if addr >= 0xE00:
                return b"ERR_WR_TIMEOUT\r\n"
            # RO regs 0x000, 0x00C, 0x010 accept ack without overwriting
            if addr not in (0x000, 0x00C, 0x010):
                mem[addr] = val
            return b"OK\r\n"

        return b"ERR_CMD\r\n"

    def _handle_at_sim_tx(self, chunk: bytes) -> None:
        text = chunk.decode("utf-8", errors="ignore").strip().upper()
        time.sleep(0.015)
        if text == "AT":
            self.data_received.emit(b"OK\r\n")
        elif text == "AT+VER?":
            self.data_received.emit(b"+VER: XCOM-Studio Virtual Firmware v1.0.0\r\nOK\r\n")
        elif text == "AT+STATUS?":
            self.data_received.emit(
                f"+STATUS: RUN, CPU={random.randint(12, 28)}%, temp:{random.uniform(31.0, 35.5):.2f}, vcc:3.31\r\nOK\r\n".encode()
            )
        elif text == "AT+RST":
            self.data_received.emit(b"[WARN] Soft reset triggered...\r\n[OK] System back online!\r\n")
        elif text == "HELP":
            self.data_received.emit(
                b"[INFO] Commands: AT | AT+VER? | AT+STATUS? | AT+RST | HELP\r\n"
            )
        elif chunk.startswith(b"\x01\x03"):
            # Simulated Modbus RTU response frame
            self.data_received.emit(bytes.fromhex("01 03 04 00 1A 00 3C AB C9"))
        else:
            self.data_received.emit(
                f"[RX-ECHO] ({len(chunk)}B) HEX={format_hex_bytes(chunk)}\r\n".encode()
            )


class SerialSessionEngine(QObject):
    """High-level controller for one serial tab, managing worker lifecycle and auto-reconnect."""

    data_received = Signal(bytes)
    data_sent = Signal(bytes)
    state_changed = Signal(str, str)  # state: disconnected|connected|reconnecting, detail
    error_occurred = Signal(str)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.config = SerialConfig()
        self._worker: Optional[_SerialWorker] = None
        self._state = "disconnected"
        self._reconnect_timer = QTimer(self)
        self._reconnect_timer.setInterval(1500)
        self._reconnect_timer.timeout.connect(self._attempt_reconnect)

    @property
    def state(self) -> str:
        return self._state

    @property
    def is_connected(self) -> bool:
        return self._state == "connected"

    def connect_port(self, config: SerialConfig) -> None:
        self.disconnect_port()
        self.config = config
        self._start_worker()

    def disconnect_port(self) -> None:
        self._reconnect_timer.stop()
        if self._worker is not None:
            worker = self._worker
            self._worker = None
            worker.stop_worker()
            worker.wait(1200)
            worker.deleteLater()
        if self._state != "disconnected":
            self._state = "disconnected"
            self.state_changed.emit("disconnected", "未连接")

    def send(self, payload: bytes) -> bool:
        if not self.is_connected or self._worker is None:
            return False
        self._worker.enqueue_tx(payload)
        return True

    def set_dtr(self, value: bool) -> None:
        self.config.dtr = value
        if self._worker:
            self._worker.set_dtr(value)

    def set_rts(self, value: bool) -> None:
        self.config.rts = value
        if self._worker:
            self._worker.set_rts(value)

    def _start_worker(self) -> None:
        worker = _SerialWorker(self.config, self)
        worker.data_received.connect(self.data_received)
        worker.data_sent.connect(self.data_sent)
        worker.connected.connect(self._on_connected)
        worker.disconnected.connect(self._on_disconnected)
        worker.error_occurred.connect(self.error_occurred)
        worker.connection_lost.connect(self._on_connection_lost)
        self._worker = worker
        worker.start()

    def _on_connected(self, port: str) -> None:
        self._reconnect_timer.stop()
        self._state = "connected"
        self.state_changed.emit("connected", port)

    def _on_disconnected(self, _port: str) -> None:
        if self._state != "reconnecting":
            self._state = "disconnected"
            self.state_changed.emit("disconnected", "已断开")

    def _on_connection_lost(self, port: str) -> None:
        if self._worker:
            self._worker.deleteLater()
            self._worker = None
        if self.config.auto_reconnect and not port.startswith("SIM://"):
            self._state = "reconnecting"
            self.state_changed.emit("reconnecting", f"等待 {port} 重新插入...")
            self._reconnect_timer.start()
        else:
            self._state = "disconnected"
            self.state_changed.emit("disconnected", "连接意外断开")

    def _attempt_reconnect(self) -> None:
        if self._state != "reconnecting":
            self._reconnect_timer.stop()
            return
        available = {p.device for p in list_all_ports() if not p.is_virtual}
        if self.config.port in available:
            self._reconnect_timer.stop()
            self._start_worker()
