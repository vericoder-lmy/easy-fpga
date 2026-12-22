"""Main application shell with Claude/ChatGPT/Gemini theme switcher, multi-session tabs, and USB hot-plug watcher."""

from typing import List, Optional

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QCloseEvent, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __app_name__, __version__
from ..config_store import ConfigStore
from ..serial_engine import PortInfo, PortWatcher, SIM_PORT_AT_LOG, SIM_PORT_WAVEFORM
from ..themes import THEME_IDS, ThemePalette, build_stylesheet, get_theme
from .icons import build_app_icon, get_icon
from .session_tab import SessionTab


def _status_dot_icon(color_hex: str) -> QIcon:
    pm = QPixmap(16, 16)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setBrush(QColor(color_hex))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(3, 3, 10, 10)
    p.end()
    return QIcon(pm)


class MainWindow(QMainWindow):
    """Top-level modern serial debugging suite window."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.store = ConfigStore()
        self._theme_id = self.store.theme_id
        self._theme_mode = self.store.theme_mode
        self._theme: ThemePalette = get_theme(self._theme_id, self._theme_mode)
        self._ports: List[PortInfo] = []

        self.setWindowTitle(f"{__app_name__} v{__version__} — Modern Serial Debugging Suite")
        self.resize(1380, 860)
        self.setMinimumSize(1020, 660)

        self._build_ui()

        # USB Hot-plug port watcher
        self.port_watcher = PortWatcher(interval_ms=1200, parent=self)
        self.port_watcher.ports_changed.connect(self._on_ports_changed)
        self.port_watcher.port_plugged.connect(self._on_port_plugged)
        self.port_watcher.port_unplugged.connect(self._on_port_unplugged)
        self._ports = self.port_watcher.scan_now()
        self.port_watcher.start()

        # Start with one ready-to-use tab
        default_dev = self._ports[0].device if self._ports else SIM_PORT_WAVEFORM
        self.add_session_tab(default_port=default_dev)

        # Apply initial theme
        self.apply_theme(self._theme_id, self._theme_mode)

    def _build_ui(self) -> None:
        root_widget = QWidget()
        root_widget.setObjectName("RootWindow")
        self.setCentralWidget(root_widget)

        root = QVBoxLayout(root_widget)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ================= TOP HEADER =================
        header = QFrame()
        header.setObjectName("TopHeader")
        header.setFixedHeight(56)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(16, 0, 16, 0)
        hl.setSpacing(12)

        # Brand Badge
        self.logo_label = QLabel()
        self.logo_label.setFixedSize(30, 30)
        hl.addWidget(self.logo_label)

        brand_col = QVBoxLayout()
        brand_col.setSpacing(0)
        brand_col.setContentsMargins(0, 8, 0, 8)
        title = QLabel("XCOM Studio")
        title.setObjectName("BrandTitle")
        subtitle = QLabel("Modern Serial Debugger & Live Plotter")
        subtitle.setObjectName("BrandSubtitle")
        brand_col.addWidget(title)
        brand_col.addWidget(subtitle)
        hl.addLayout(brand_col)

        hl.addStretch(1)

        # Theme Skin Switcher (Claude / ChatGPT / Gemini)
        skin_label = QLabel("配色主题:")
        skin_label.setObjectName("MutedLabel")
        hl.addWidget(skin_label)

        theme_group = QFrame()
        theme_group.setObjectName("ThemeSwitcherGroup")
        tgl = QHBoxLayout(theme_group)
        tgl.setContentsMargins(3, 3, 3, 3)
        tgl.setSpacing(3)

        self._theme_btns = {}
        theme_labels = {
            "claude": "Claude",
            "chatgpt": "ChatGPT",
            "gemini": "Gemini",
        }
        for tid in THEME_IDS:
            btn = QPushButton(theme_labels[tid])
            btn.setProperty("themeBtn", True)
            btn.setProperty("active", tid == self._theme_id)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, t=tid: self.apply_theme(t, self._theme_mode))
            tgl.addWidget(btn)
            self._theme_btns[tid] = btn
        hl.addWidget(theme_group)

        # Light / Dark Mode Toggle
        self.btn_mode = QPushButton()
        self.btn_mode.setObjectName("IconToolBtn")
        self.btn_mode.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mode.clicked.connect(self._toggle_light_dark)
        hl.addWidget(self.btn_mode)

        # New Session Tab Button
        self.btn_new_tab = QPushButton("新建串口")
        self.btn_new_tab.setObjectName("PrimaryBtn")
        self.btn_new_tab.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_new_tab.clicked.connect(self._on_new_tab_clicked)
        hl.addWidget(self.btn_new_tab)

        root.addWidget(header)

        # ================= MULTI-SESSION TABS =================
        self.tabs = QTabWidget()
        self.tabs.setObjectName("SessionTabs")
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.setDocumentMode(False)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.tabCloseRequested.connect(self._close_tab)
        self.tabs.currentChanged.connect(self._update_footer_stats)
        root.addWidget(self.tabs, 1)

        # ================= STATUS FOOTER =================
        footer = QFrame()
        footer.setObjectName("StatusFooter")
        footer.setFixedHeight(32)
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(16, 0, 16, 0)
        fl.setSpacing(14)

        self.footer_toast = QLabel("就绪 — 支持 USB 热插拔自动识别与多串口并行调试")
        self.footer_toast.setObjectName("TinyMuted")
        fl.addWidget(self.footer_toast)

        fl.addStretch(1)

        self.footer_totals = QLabel("总计 RX: 0 B  |  TX: 0 B")
        self.footer_totals.setStyleSheet("font-family: 'Cascadia Code', Consolas, monospace; font-size: 11px;")
        fl.addWidget(self.footer_totals)

        self.footer_theme_badge = QLabel()
        self.footer_theme_badge.setObjectName("TinyMuted")
        fl.addWidget(self.footer_theme_badge)

        root.addWidget(footer)

    def apply_theme(self, theme_id: str, mode: str) -> None:
        self._theme_id = theme_id
        self._theme_mode = mode
        self._theme = get_theme(theme_id, mode)
        self.store.theme_id = theme_id
        self.store.theme_mode = mode

        # Apply global stylesheet
        app = QApplication.instance()
        if app:
            app.setStyleSheet(build_stylesheet(self._theme))

        # App & Header Icons
        app_icon = build_app_icon(self._theme.accent)
        self.setWindowIcon(app_icon)
        self.logo_label.setPixmap(app_icon.pixmap(30, 30))

        # Update theme buttons
        for tid, btn in self._theme_btns.items():
            btn.setProperty("active", tid == theme_id)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

        # Update mode toggle button
        if mode == "dark":
            self.btn_mode.setText("深色")
            self.btn_mode.setIcon(get_icon("moon", self._theme.accent, 14))
        else:
            self.btn_mode.setText("浅色")
            self.btn_mode.setIcon(get_icon("sun", self._theme.accent, 14))

        self.btn_new_tab.setIcon(get_icon("plus", self._theme.text_on_accent, 14))
        self.footer_theme_badge.setText(f"皮肤: {self._theme.name} · {self._theme.badge_text}")

        # Propagate theme to all open tabs
        for i in range(self.tabs.count()):
            tab = self.tabs.widget(i)
            if isinstance(tab, SessionTab):
                tab.apply_theme(self._theme)
                self._refresh_tab_icon(i, tab.connection_state)

    def _toggle_light_dark(self) -> None:
        next_mode = "light" if self._theme_mode == "dark" else "dark"
        self.apply_theme(self._theme_id, next_mode)

    def _on_new_tab_clicked(self) -> None:
        # Cycle helpful simulator defaults when opening extra tabs
        default_dev = SIM_PORT_AT_LOG if self.tabs.count() == 1 else SIM_PORT_WAVEFORM
        self.add_session_tab(default_port=default_dev)

    def add_session_tab(self, default_port: Optional[str] = None) -> SessionTab:
        tab = SessionTab(
            config_store=self.store,
            theme=self._theme,
            initial_ports=self._ports,
            default_port=default_port,
        )
        tab.tab_title_changed.connect(lambda title, st, w=tab: self._on_tab_meta_changed(w, title, st))
        tab.stats_updated.connect(self._update_footer_stats)
        tab.refresh_ports_requested.connect(self._manual_refresh_ports)

        idx = self.tabs.addTab(tab, "新串口")
        self.tabs.setCurrentIndex(idx)
        tab._emit_tab_title()
        return tab

    def _close_tab(self, index: int) -> None:
        if self.tabs.count() <= 1:
            self._show_toast("至少保留一个串口会话标签")
            return
        widget = self.tabs.widget(index)
        if isinstance(widget, SessionTab):
            widget.cleanup()
        self.tabs.removeTab(index)
        if widget:
            widget.deleteLater()
        self._update_footer_stats()

    def _on_tab_meta_changed(self, tab: SessionTab, title: str, state: str) -> None:
        idx = self.tabs.indexOf(tab)
        if idx < 0:
            return
        self.tabs.setTabText(idx, title)
        self._refresh_tab_icon(idx, state)

    def _refresh_tab_icon(self, idx: int, state: str) -> None:
        if state == "connected":
            color = self._theme.success
        elif state == "reconnecting":
            color = self._theme.warning
        else:
            color = self._theme.text_muted
        self.tabs.setTabIcon(idx, _status_dot_icon(color))

    def _manual_refresh_ports(self) -> None:
        ports = self.port_watcher.scan_now()
        self._on_ports_changed(ports)
        physical_cnt = sum(1 for p in ports if not p.is_virtual)
        virtual_cnt = sum(1 for p in ports if p.is_virtual)
        self._show_toast(f"串口列表已刷新：发现 {physical_cnt} 个物理串口 + {virtual_cnt} 个内置模拟源")

    def _on_ports_changed(self, ports: List[PortInfo]) -> None:
        self._ports = ports
        for i in range(self.tabs.count()):
            tab = self.tabs.widget(i)
            if isinstance(tab, SessionTab):
                tab.update_ports(ports)

    def _on_port_plugged(self, dev: str) -> None:
        self._show_toast(f"🔌 检测到新串口设备接入: {dev}")

    def _on_port_unplugged(self, dev: str) -> None:
        self._show_toast(f"⚠️ 串口设备已拔出: {dev}")

    def _show_toast(self, message: str) -> None:
        self.footer_toast.setText(message)
        QTimer.singleShot(
            6000,
            lambda m=message: (
                self.footer_toast.setText("就绪 — 支持 USB 热插拔自动识别与多串口并行调试")
                if self.footer_toast.text() == m
                else None
            ),
        )

    def _update_footer_stats(self) -> None:
        total_rx = 0
        total_tx = 0
        for i in range(self.tabs.count()):
            tab = self.tabs.widget(i)
            if isinstance(tab, SessionTab):
                total_rx += tab.rx_bytes
                total_tx += tab.tx_bytes
        self.footer_totals.setText(f"总计 RX: {total_rx:,} B  |  TX: {total_tx:,} B")

    def closeEvent(self, event: QCloseEvent) -> None:
        self.port_watcher.stop()
        for i in range(self.tabs.count()):
            tab = self.tabs.widget(i)
            if isinstance(tab, SessionTab):
                tab.cleanup()
        super().closeEvent(event)
