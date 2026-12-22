"""Complete single serial port session tab: Left Config Drawer, Center Terminal+Waveform+Composer, Right Presets."""

from typing import List, Optional

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ..config_store import ConfigStore
from ..protocol import parse_waveform_line
from ..serial_engine import PortInfo, SerialConfig, SerialSessionEngine
from ..themes import ThemePalette
from .fpga_reg_widget import FpgaRegisterWidget
from .icons import get_icon
from .preset_panel import PresetPanel
from .send_composer import SendComposer
from .terminal_widget import TerminalWidget
from .waveform_widget import WaveformWidget


COMMON_BAUDRATES = [
    "9600",
    "19200",
    "38400",
    "57600",
    "115200",
    "230400",
    "460800",
    "921600",
    "1000000",
    "1500000",
    "2000000",
]

PARITY_ITEMS = [
    ("无校验 (None)", "N"),
    ("偶校验 (Even)", "E"),
    ("奇校验 (Odd)", "O"),
    ("恒为1 (Mark)", "M"),
    ("恒为0 (Space)", "S"),
]


class SessionTab(QWidget):
    """Self-contained workspace for one serial connection."""

    tab_title_changed = Signal(str, str)  # title, state
    stats_updated = Signal()
    refresh_ports_requested = Signal()

    def __init__(
        self,
        config_store: ConfigStore,
        theme: ThemePalette,
        initial_ports: List[PortInfo],
        default_port: Optional[str] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._store = config_store
        self._theme = theme
        self._ports: List[PortInfo] = initial_ports
        self._rx_bytes = 0
        self._tx_bytes = 0
        self._rx_rate_acc = 0
        self._tx_rate_acc = 0
        self._rx_bps = 0
        self._tx_bps = 0
        self._wave_line_buf = ""
        self._view_mode = "split"  # terminal | waveform | split | fpga
        self._silent_tx_pending = 0

        self.engine = SerialSessionEngine(self)
        self.engine.data_received.connect(self._on_rx_data)
        self.engine.data_sent.connect(self._on_tx_data)
        self.engine.state_changed.connect(self._on_state_changed)
        self.engine.error_occurred.connect(self._on_error)

        self._build_ui()
        self.update_ports(initial_ports, preferred_device=default_port)

        self._rate_timer = QTimer(self)
        self._rate_timer.setInterval(1000)
        self._rate_timer.timeout.connect(self._on_rate_tick)
        self._rate_timer.start()

    @property
    def rx_bytes(self) -> int:
        return self._rx_bytes

    @property
    def tx_bytes(self) -> int:
        return self._tx_bytes

    @property
    def current_port_device(self) -> str:
        idx = self.combo_port.currentIndex()
        if idx >= 0:
            data = self.combo_port.itemData(idx)
            if data:
                return str(data)
        return self.combo_port.currentText()

    @property
    def connection_state(self) -> str:
        return self.engine.state

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(8)

        # Workspace sub-header
        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)

        self.btn_toggle_left = QPushButton("串口配置")
        self.btn_toggle_left.setObjectName("IconToolBtn")
        self.btn_toggle_left.setCheckable(True)
        self.btn_toggle_left.setChecked(True)
        self.btn_toggle_left.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle_left.toggled.connect(self._toggle_left_drawer)
        top_bar.addWidget(self.btn_toggle_left)

        # Segmented workspace view mode: Terminal | Waveform | Split
        view_seg = QFrame()
        view_seg.setObjectName("SegmentedControl")
        vs_layout = QHBoxLayout(view_seg)
        vs_layout.setContentsMargins(2, 2, 2, 2)
        vs_layout.setSpacing(2)
        self._view_btns = {}
        for vid, lbl in [
            ("terminal", "终端视图"),
            ("split", "终端 + 波形分屏"),
            ("waveform", "波形全屏"),
            ("fpga", "FPGA 寄存器"),
        ]:
            btn = QPushButton(lbl)
            btn.setProperty("segBtn", True)
            btn.setProperty("active", vid == self._view_mode)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, v=vid: self.set_view_mode(v))
            vs_layout.addWidget(btn)
            self._view_btns[vid] = btn
        top_bar.addWidget(view_seg)

        top_bar.addStretch(1)

        self.status_pill = QLabel("● 未连接")
        self.status_pill.setObjectName("StatusPillDisconnected")
        top_bar.addWidget(self.status_pill)

        self.btn_toggle_right = QPushButton("多条指令")
        self.btn_toggle_right.setObjectName("IconToolBtn")
        self.btn_toggle_right.setCheckable(True)
        self.btn_toggle_right.setChecked(True)
        self.btn_toggle_right.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_toggle_right.toggled.connect(self._toggle_right_drawer)
        top_bar.addWidget(self.btn_toggle_right)

        outer.addLayout(top_bar)

        # Main 3-column layout
        body = QHBoxLayout()
        body.setSpacing(10)

        # ---- LEFT CONFIG DRAWER ----
        self.left_drawer = self._build_left_drawer()
        body.addWidget(self.left_drawer)

        # ---- CENTER WORKSPACE ----
        center = QVBoxLayout()
        center.setSpacing(8)

        self.display_splitter = QSplitter(Qt.Orientation.Vertical)
        self.terminal = TerminalWidget(self._theme)
        self.waveform = WaveformWidget(self._theme)
        self.display_splitter.addWidget(self.terminal)
        self.display_splitter.addWidget(self.waveform)
        self.display_splitter.setStretchFactor(0, 3)
        self.display_splitter.setStretchFactor(1, 2)
        center.addWidget(self.display_splitter, 1)

        self.fpga_reg = FpgaRegisterWidget(self._theme)
        self.fpga_reg.tx_command_requested.connect(self._on_fpga_tx_command)
        self.fpga_reg.status_message.connect(self._on_fpga_status)
        self.fpga_reg.hide()
        center.addWidget(self.fpga_reg, 1)

        self.composer = SendComposer(self._theme)
        self.composer.send_requested.connect(self._send_bytes)
        self.composer.error_occurred.connect(self._on_error)
        center.addWidget(self.composer)

        body.addLayout(center, 1)

        # ---- RIGHT MULTI-SEND PRESET DRAWER ----
        self.preset_panel = PresetPanel(self._store, self._theme)
        self.preset_panel.setFixedWidth(304)
        self.preset_panel.send_requested.connect(self._send_bytes)
        self.preset_panel.error_occurred.connect(self._on_error)
        body.addWidget(self.preset_panel)

        outer.addLayout(body, 1)

        self.set_view_mode(self._view_mode)
        self.apply_theme(self._theme)

    def _build_left_drawer(self) -> QFrame:
        panel = QFrame()
        panel.setObjectName("SidePanel")
        panel.setFixedWidth(256)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        hdr = QHBoxLayout()
        title = QLabel("串口参数配置")
        title.setObjectName("SectionTitle")
        hdr.addWidget(title)
        hdr.addStretch(1)
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setObjectName("MiniBtn")
        self.btn_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_refresh.clicked.connect(self.refresh_ports_requested.emit)
        hdr.addWidget(self.btn_refresh)
        layout.addLayout(hdr)

        # Port Combo
        self.combo_port = QComboBox()
        self.combo_port.setMinimumHeight(32)
        self.combo_port.currentIndexChanged.connect(self._on_port_selection_changed)
        layout.addWidget(self.combo_port)

        # Big Connect / Disconnect CTA
        self.btn_connect = QPushButton("打开串口")
        self.btn_connect.setObjectName("PrimaryBtn")
        self.btn_connect.setMinimumHeight(38)
        self.btn_connect.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_connect.clicked.connect(self.toggle_connection)
        layout.addWidget(self.btn_connect)

        # Parameter Form Card
        param_card = QFrame()
        param_card.setObjectName("Card")
        form = QFormLayout(param_card)
        form.setContentsMargins(10, 10, 10, 10)
        form.setSpacing(8)

        self.combo_baud = QComboBox()
        self.combo_baud.setEditable(True)
        self.combo_baud.addItems(COMMON_BAUDRATES)
        self.combo_baud.setCurrentText("115200")
        form.addRow("波特率", self.combo_baud)

        self.combo_databits = QComboBox()
        self.combo_databits.addItems(["8", "7", "6", "5"])
        form.addRow("数据位", self.combo_databits)

        self.combo_stopbits = QComboBox()
        self.combo_stopbits.addItems(["1", "1.5", "2"])
        form.addRow("停止位", self.combo_stopbits)

        self.combo_parity = QComboBox()
        for lbl, code in PARITY_ITEMS:
            self.combo_parity.addItem(lbl, code)
        form.addRow("校验位", self.combo_parity)

        self.combo_flow = QComboBox()
        self.combo_flow.addItems(["None", "RTS/CTS", "XON/XOFF"])
        form.addRow("流控制", self.combo_flow)

        layout.addWidget(param_card)

        # Hardware lines & Auto-reconnect card
        ctrl_card = QFrame()
        ctrl_card.setObjectName("Card")
        cl = QVBoxLayout(ctrl_card)
        cl.setContentsMargins(10, 10, 10, 10)
        cl.setSpacing(6)

        row_lines = QHBoxLayout()
        self.chk_dtr = QCheckBox("DTR")
        self.chk_dtr.setChecked(True)
        self.chk_dtr.toggled.connect(self.engine.set_dtr)
        self.chk_rts = QCheckBox("RTS")
        self.chk_rts.setChecked(False)
        self.chk_rts.toggled.connect(self.engine.set_rts)
        row_lines.addWidget(self.chk_dtr)
        row_lines.addWidget(self.chk_rts)
        row_lines.addStretch(1)
        cl.addLayout(row_lines)

        self.chk_reconnect = QCheckBox("USB 断线自动重连")
        self.chk_reconnect.setChecked(True)
        self.chk_reconnect.toggled.connect(self._on_reconnect_toggled)
        cl.addWidget(self.chk_reconnect)

        layout.addWidget(ctrl_card)

        # Mini Live Stats Card
        stats_card = QFrame()
        stats_card.setObjectName("Card")
        sl = QVBoxLayout(stats_card)
        sl.setContentsMargins(10, 10, 10, 10)
        sl.setSpacing(4)

        sh = QHBoxLayout()
        stitle = QLabel("会话统计")
        stitle.setObjectName("SectionTitle")
        btn_reset = QPushButton("清零")
        btn_reset.setObjectName("MiniBtn")
        btn_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_reset.clicked.connect(self.reset_counters)
        sh.addWidget(stitle)
        sh.addStretch(1)
        sh.addWidget(btn_reset)
        sl.addLayout(sh)

        self.lbl_rx_stat = QLabel("RX: 0 B  (0 B/s)")
        self.lbl_rx_stat.setStyleSheet("font-family: 'Cascadia Code', Consolas, monospace; font-size: 12px;")
        self.lbl_tx_stat = QLabel("TX: 0 B  (0 B/s)")
        self.lbl_tx_stat.setStyleSheet("font-family: 'Cascadia Code', Consolas, monospace; font-size: 12px;")
        sl.addWidget(self.lbl_rx_stat)
        sl.addWidget(self.lbl_tx_stat)

        layout.addWidget(stats_card)
        layout.addStretch(1)

        tip = QLabel("提示：选择 [SIM] 虚拟串口\n即可免硬件体验实时波形与AT指令")
        tip.setObjectName("TinyMuted")
        tip.setWordWrap(True)
        layout.addWidget(tip)

        return panel

    def apply_theme(self, theme: ThemePalette) -> None:
        self._theme = theme
        self.terminal.apply_theme(theme)
        self.waveform.apply_theme(theme)
        self.fpga_reg.apply_theme(theme)
        self.composer.apply_theme(theme)
        self.preset_panel.apply_theme(theme)
        self.btn_toggle_left.setIcon(get_icon("panel_left", theme.text_secondary, 14))
        self.btn_toggle_right.setIcon(get_icon("panel_right", theme.text_secondary, 14))
        self.btn_refresh.setIcon(get_icon("refresh", theme.text_secondary, 12))
        self.btn_connect.setIcon(get_icon("plug", "#FFFFFF", 15))
        self.lbl_rx_stat.setStyleSheet(
            f"font-family: 'Cascadia Code', Consolas, monospace; font-size: 12px; color: {theme.rx_color};"
        )
        self.lbl_tx_stat.setStyleSheet(
            f"font-family: 'Cascadia Code', Consolas, monospace; font-size: 12px; color: {theme.tx_color};"
        )

    def set_view_mode(self, mode: str) -> None:
        self._view_mode = mode
        for m, btn in self._view_btns.items():
            btn.setProperty("active", m == mode)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

        if mode == "fpga":
            self.display_splitter.hide()
            self.composer.hide()
            self.fpga_reg.show()
        elif mode == "terminal":
            self.fpga_reg.hide()
            self.display_splitter.show()
            self.composer.show()
            self.terminal.show()
            self.waveform.hide()
        elif mode == "waveform":
            self.fpga_reg.hide()
            self.display_splitter.show()
            self.composer.show()
            self.terminal.hide()
            self.waveform.show()
        else:
            self.fpga_reg.hide()
            self.display_splitter.show()
            self.composer.show()
            self.terminal.show()
            self.waveform.show()
            self.display_splitter.setSizes([340, 240])

    def _toggle_left_drawer(self, checked: bool) -> None:
        self.left_drawer.setVisible(checked)

    def _toggle_right_drawer(self, checked: bool) -> None:
        self.preset_panel.setVisible(checked)

    def update_ports(self, ports: List[PortInfo], preferred_device: Optional[str] = None) -> None:
        prev_device = preferred_device or self.current_port_device
        self._ports = ports

        self.combo_port.blockSignals(True)
        self.combo_port.clear()
        selected_idx = 0
        for i, p in enumerate(ports):
            self.combo_port.addItem(p.label, p.device)
            if p.device == prev_device:
                selected_idx = i
        if self.combo_port.count() > 0:
            self.combo_port.setCurrentIndex(selected_idx)
        self.combo_port.blockSignals(False)
        self._emit_tab_title()

    def _on_port_selection_changed(self, _index: int) -> None:
        self._emit_tab_title()

    def _on_reconnect_toggled(self, checked: bool) -> None:
        self.engine.config.auto_reconnect = checked

    def _build_serial_config(self) -> SerialConfig:
        try:
            baud = int(self.combo_baud.currentText().strip())
        except ValueError:
            baud = 115200
            self.combo_baud.setCurrentText("115200")
        return SerialConfig(
            port=self.current_port_device,
            baudrate=baud,
            bytesize=int(self.combo_databits.currentText()),
            stopbits=float(self.combo_stopbits.currentText()),
            parity=str(self.combo_parity.currentData() or "N"),
            flow_control=self.combo_flow.currentText(),
            dtr=self.chk_dtr.isChecked(),
            rts=self.chk_rts.isChecked(),
            auto_reconnect=self.chk_reconnect.isChecked(),
        )

    def toggle_connection(self) -> None:
        if self.engine.state in ("connected", "reconnecting"):
            self.composer.stop_timers()
            self.preset_panel.stop_batch()
            self.engine.disconnect_port()
        else:
            cfg = self._build_serial_config()
            if not cfg.port:
                self._on_error("请先选择一个有效串口")
                return
            self.engine.connect_port(cfg)

    def _set_config_enabled(self, enabled: bool) -> None:
        for w in (
            self.combo_port,
            self.combo_baud,
            self.combo_databits,
            self.combo_stopbits,
            self.combo_parity,
            self.combo_flow,
        ):
            w.setEnabled(enabled)

    def _on_state_changed(self, state: str, detail: str) -> None:
        self.fpga_reg.set_connected(state == "connected")
        if state == "connected":
            self._set_config_enabled(False)
            self.btn_connect.setText("关闭串口")
            self.btn_connect.setObjectName("DangerBtn")
            self.status_pill.setText(f"● 已连接 {detail}")
            self.status_pill.setObjectName("StatusPillConnected")
            self.terminal.append_system(f"已连接到 {detail} ({self.engine.config.baudrate} bps)")
        elif state == "reconnecting":
            self._set_config_enabled(False)
            self.btn_connect.setText("取消重连")
            self.btn_connect.setObjectName("DangerBtn")
            self.status_pill.setText(f"● 重连中...")
            self.status_pill.setObjectName("StatusPillReconnecting")
            self.terminal.append_system(detail, is_error=True)
        else:
            self._set_config_enabled(True)
            self.btn_connect.setText("打开串口")
            self.btn_connect.setObjectName("PrimaryBtn")
            self.status_pill.setText("● 未连接")
            self.status_pill.setObjectName("StatusPillDisconnected")
            self.composer.stop_timers()
            self.preset_panel.stop_batch()

        for widget in (self.btn_connect, self.status_pill):
            widget.style().unpolish(widget)
            widget.style().polish(widget)

        self._emit_tab_title()

    def _emit_tab_title(self) -> None:
        dev = self.current_port_device
        short = dev.replace("SIM://", "SIM:") if dev else "新串口"
        self.tab_title_changed.emit(short, self.engine.state)

    def _send_bytes(self, data: bytes) -> None:
        if not self.engine.is_connected:
            self._on_error("串口未打开，请先点击左侧「打开串口」")
            self.composer.stop_timers()
            self.preset_panel.stop_batch()
            return
        self.engine.send(data)

    def _on_fpga_tx_command(self, data: bytes, silent: bool) -> None:
        if not self.engine.is_connected:
            self.fpga_reg.stop_polling()
            return
        if silent:
            self._silent_tx_pending += 1
        self.engine.send(data)

    def _on_fpga_status(self, message: str, is_error: bool) -> None:
        self.terminal.append_system(message, is_error=is_error)

    def _on_rx_data(self, data: bytes) -> None:
        n = len(data)
        self._rx_bytes += n
        self._rx_rate_acc += n
        consumed_silently = self.fpga_reg.feed_rx_bytes(data)
        if not consumed_silently:
            self.terminal.append_rx(data)
            self._feed_waveform_stream(data)
        self.stats_updated.emit()

    def _on_tx_data(self, data: bytes) -> None:
        n = len(data)
        self._tx_bytes += n
        self._tx_rate_acc += n
        if self._silent_tx_pending > 0:
            self._silent_tx_pending -= 1
        else:
            self.terminal.append_tx(data)
        self.stats_updated.emit()

    def _feed_waveform_stream(self, data: bytes) -> None:
        text = data.decode("utf-8", errors="ignore")
        if not text:
            return
        self._wave_line_buf += text
        if len(self._wave_line_buf) > 8192:
            self._wave_line_buf = self._wave_line_buf[-2048:]
        while "\n" in self._wave_line_buf:
            line, self._wave_line_buf = self._wave_line_buf.split("\n", 1)
            sample = parse_waveform_line(line)
            if sample:
                self.waveform.feed_sample(sample)

    def _on_error(self, message: str) -> None:
        self.terminal.append_system(message, is_error=True)

    def _on_rate_tick(self) -> None:
        self._rx_bps = self._rx_rate_acc
        self._tx_bps = self._tx_rate_acc
        self._rx_rate_acc = 0
        self._tx_rate_acc = 0
        self.lbl_rx_stat.setText(f"RX: {self._rx_bytes:,} B  ({self._rx_bps:,} B/s)")
        self.lbl_tx_stat.setText(f"TX: {self._tx_bytes:,} B  ({self._tx_bps:,} B/s)")

    def reset_counters(self) -> None:
        self._rx_bytes = 0
        self._tx_bytes = 0
        self._rx_rate_acc = 0
        self._tx_rate_acc = 0
        self.lbl_rx_stat.setText("RX: 0 B  (0 B/s)")
        self.lbl_tx_stat.setText("TX: 0 B  (0 B/s)")
        self.stats_updated.emit()

    def cleanup(self) -> None:
        self._rate_timer.stop()
        self.fpga_reg.cleanup()
        self.composer.stop_timers()
        self.preset_panel.stop_batch()
        self.engine.disconnect_port()
